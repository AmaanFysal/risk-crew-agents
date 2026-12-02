"""Recovery eval: each fault switched on alone, on the simulator, end to end.

For each run: was a report produced, what happened to each section, what the report
flags, how the analyst scores against the answer keys, and the time and cost. A
reference run with no fault comes first; it also fills the outdoor cache, as a
normal earlier run would.
"""

from __future__ import annotations

import json
import tempfile
import time
from pathlib import Path

from riskcrew.analyst.models import AnalystResult
from riskcrew.config import Faults, load_pipeline, load_sources
from riskcrew.evaluation.keys import load_key
from riskcrew.evaluation.run import CASES, RESULTS, load_case, load_requests, simulator
from riskcrew.evaluation.score import score_request
from riskcrew.faults import InjectedCrash
from riskcrew.graph import build_graph, sqlite_checkpointer
from riskcrew.nodes import make_nodes

# id, what is switched on, request, case, per-worker timeout overrides
RUNS = [
    ("reference", {}, "full-report", "clean", {}),
    ("outdoor API error", {"outdoor": "error"}, "full-report", "clean", {}),
    ("outdoor API timeout", {"outdoor": "timeout"}, "full-report", "clean", {"outdoor": 5}),
    ("sensor API down", {"sensor_api": "down"}, "full-report", "clean", {}),
    ("sensor API down, question", {"sensor_api": "down"}, "lounge-lunch", "clean", {}),
    ("analyst error, question", {"analyst": "error"}, "lounge-lunch", "clean", {}),
    ("analyst timeout, question", {}, "lounge-lunch", "clean", {"analyst": 5}),
    ("analyst bad output, question", {"analyst": "bad_output"}, "lounge-lunch", "clean", {}),
    ("analyst bad output, report", {"analyst": "bad_output"}, "full-report", "clean", {}),
    ("agent tool error", {"agent_tool": "error"}, "sensor-problems", "room2-offline", {}),
    ("researcher error", {"researcher": "error"}, "full-report", "clean", {}),
    ("crash, then resume", {"writer": "crash"}, "full-report", "clean", {}),
]


async def _run_one(name, faults, request, case, timeouts, base_url, checkpoint):
    sources = load_sources()
    sources.kaiterra.base_url = base_url
    settings = load_pipeline()
    settings.workers.timeouts |= timeouts
    f = Faults(**faults)
    nodes = make_nodes(sources, analyst_kind="hybrid", faults=f)
    config = {"configurable": {"thread_id": name}}
    started = time.monotonic()
    crashed = False
    async with sqlite_checkpointer(checkpoint) as saver:
        try:
            state = await build_graph(nodes, settings, f, saver).ainvoke(
                {"request": request.text}, config
            )
        except InjectedCrash:
            crashed = True
            resumed = time.monotonic()
            healthy = make_nodes(sources, analyst_kind="hybrid")
            state = await build_graph(healthy, settings, Faults(), saver).ainvoke(None, config)
            resume_seconds = round(time.monotonic() - resumed, 1)
    seconds = round(time.monotonic() - started, 1)

    indoor = state["sections"]["indoor"]
    result = AnalystResult.model_validate(indoor.data) if indoor.data else None
    keys = [load_key(n) for n in case["scenarios"]]
    score = score_request(result, keys, request, case["id"]) if result else None
    cost = sum((indoor.data.get(k) or {}).get("cost_usd") or 0 for k in ("stats", "route"))
    return {
        "run": name,
        "faults": faults,
        "request": request.id,
        "case": case["id"],
        "report_produced": bool(state.get("report")),
        "sections": {n: s.status for n, s in state["sections"].items()},
        "notes": {n: s.note for n, s in state["sections"].items() if s.note},
        "flags": state["report"].flags,
        "events": [f"{e.node}: {e.kind}" for e in state["events"]],
        "recall": score.recall if score else None,
        "precision": score.precision if score else None,
        "indoor_content": indoor.content,
        "seconds": seconds,
        "cost_usd": round(cost, 5),
        "crashed_and_resumed": crashed,
        "resume_seconds": resume_seconds if crashed else None,
    }


def summary(rows: list[dict]) -> str:
    def f(v):
        return "n/a" if v is None else f"{v:.2f}"

    columns = [
        "Fault",
        "Request",
        "Report",
        "Indoor",
        "Outdoor",
        "Guidance",
        "Recall",
        "Precision",
        "Time (s)",
        "Cost ($)",
    ]
    lines = ["| " + " | ".join(columns) + " |", "|" + "---|" * len(columns)]
    for r in rows:
        s = r["sections"]
        cells = [
            r["run"],
            r["request"],
            "yes" if r["report_produced"] else "no",
            s.get("indoor", "none"),
            s.get("outdoor", "none"),
            s.get("guidance", "none"),
            f(r["recall"]),
            f(r["precision"]),
            r["seconds"],
            f"{r['cost_usd']:.4f}",
        ]
        lines.append("| " + " | ".join(str(c) for c in cells) + " |")
    return "\n".join(lines)


async def run_faults(vks_dir: Path) -> Path:
    out = RESULTS / "faults"
    out.mkdir(parents=True, exist_ok=True)
    requests = {r.id: r for r in load_requests()}
    cases = {c["id"]: c for c in (load_case(p) for p in CASES.glob("*.yaml"))}
    rows = []
    with tempfile.TemporaryDirectory() as tmp:
        for case_id in dict.fromkeys(case for *_, case, _ in RUNS):
            with simulator(vks_dir, cases[case_id]["scenarios"]) as base_url:
                for name, faults, request, case, timeouts in RUNS:
                    if case != case_id:
                        continue
                    rows.append(
                        await _run_one(
                            name,
                            faults,
                            requests[request],
                            cases[case],
                            timeouts,
                            base_url,
                            str(Path(tmp) / "cp.sqlite"),
                        )
                    )
    order = [r[0] for r in RUNS]
    rows.sort(key=lambda r: order.index(r["run"]))
    (out / "runs.json").write_text(json.dumps(rows, indent=2) + "\n")
    (out / "summary.md").write_text(summary(rows) + "\n")
    return out
