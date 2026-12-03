"""Run the pipeline on each eval case and score it.

For each case the virtual sensor is started with that case's scenarios, the graph runs
end to end, and the indoor section's findings are scored against the answer keys.
Results go to results/<analyst>/: one JSON per case and a summary table.
"""

from __future__ import annotations

import contextlib
import json
import os
import signal
import socket
import subprocess
import time
from collections.abc import Iterator
from pathlib import Path

import httpx
import yaml

from riskcrew.analyst.models import AnalystResult
from riskcrew.config import Faults, load_sources
from riskcrew.demo import run_cost
from riskcrew.evaluation.keys import ROOT, SCENARIOS, load_key
from riskcrew.evaluation.score import Request, Score, score, score_request
from riskcrew.graph import build_graph
from riskcrew.nodes import make_nodes

CASES = ROOT / "eval" / "cases"
REQUESTS = ROOT / "eval" / "requests.yaml"
RESULTS = ROOT / "results"


def load_case(path: Path) -> dict:
    return yaml.safe_load(path.read_text())


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@contextlib.contextmanager
def simulator(vks_dir: Path, scenarios: list[str]) -> Iterator[str]:
    """Serve the scenarios on a free port; yields the API base URL."""
    port = _free_port()
    args = [
        "pnpm",
        "-s",
        "--dir",
        str(vks_dir),
        "vks",
        "serve",
        "--key",
        "demo",
        "--port",
        str(port),
    ]
    for name in scenarios:
        args += ["--scenario", str(SCENARIOS / f"{name}.json")]
    proc = subprocess.Popen(
        args, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, start_new_session=True
    )
    try:
        deadline = time.monotonic() + 120
        while True:
            try:
                httpx.get(f"http://127.0.0.1:{port}/", timeout=2)
                break
            except httpx.TransportError:
                if proc.poll() is not None:
                    raise RuntimeError(
                        f"vks serve exited: {proc.stderr.read().decode()[-500:]}"
                    ) from None
                if time.monotonic() > deadline:
                    raise TimeoutError("vks serve did not start in 120 s") from None
                time.sleep(0.5)
        yield f"http://127.0.0.1:{port}/v1"
    finally:
        with contextlib.suppress(ProcessLookupError):
            os.killpg(proc.pid, signal.SIGTERM)
        proc.wait(timeout=10)


async def _analyse(graph, request: str) -> tuple[dict, AnalystResult, float]:
    started = time.monotonic()
    state = await graph.ainvoke({"request": request})
    seconds = round(time.monotonic() - started, 1)
    indoor = state["sections"]["indoor"]
    result = (
        AnalystResult.model_validate(indoor.data)
        if indoor.data
        else AnalystResult(findings=[], rooms_checked=[])
    )
    return state, result, seconds


async def run_case(
    case: dict, requests: list[Request], vks_dir: Path, analyst: str = "baseline"
) -> tuple[dict | None, list[dict]]:
    """The full report for a case, plus every request that runs on it."""
    keys = [load_key(name) for name in case["scenarios"]]
    sources = load_sources()
    request_rows = []
    row: dict | None = None  # the full report's row, when the case runs that request
    with simulator(vks_dir, case["scenarios"]) as base_url:
        sources.kaiterra.base_url = base_url
        graph = build_graph(make_nodes(sources, analyst_kind=analyst), faults=Faults())
        for req in requests:
            state, result, seconds = await _analyse(graph, req.text)
            rs = score_request(result, keys, req, case["id"])
            data = state["sections"]["indoor"].data
            stats = dict(data.get("stats", {}))
            stats["cost_usd"] = run_cost(state)
            request_rows.append(
                rs.model_dump(mode="json")
                | {"recall": rs.recall, "precision": rs.precision, "seconds": seconds}
                | {"status": state["sections"]["indoor"].status, "stopped": result.stopped_reason}
                | {k: stats.get(k) for k in ("cost_usd", "tool_calls", "turns", "resubmits")}
                | {"answer": result.answer, "findings_text": [f.claim for f in result.findings]}
                | {"data_gaps": result.data_gaps}
                | {"route": state["plan"].kind}
            )
            if req.id == "full-report":
                s = score(result, keys)
                row = {
                    "case": case["id"],
                    "scenarios": case["scenarios"],
                    "seconds": seconds,
                    "indoor_status": state["sections"]["indoor"].status,
                    "score": s.model_dump(mode="json") | {"recall": round(s.recall, 3)},
                    "findings": [f.model_dump(mode="json") for f in result.findings],
                    "data_gaps": result.data_gaps,
                    "report": state["report"].text,
                    "stats": stats,
                }
    return row, request_rows


def summary(rows: list[dict]) -> str:
    columns = [
        "Case", "Issues found", "Missed", "False alarms", "Day recall (mean)",
        "Gaps declared", "Drift warned", "Sensor findings", "Time (s)",
    ]  # fmt: skip
    lines = ["| " + " | ".join(columns) + " |", "|" + "---|" * len(columns)]
    for r in rows:
        s = Score.model_validate(r["score"])
        days = list(s.day_recall.values())
        day = f"{sum(days) / len(days):.2f}" if days else "n/a"
        gaps = (
            f"{len(s.gaps_declared)} of {len(s.gaps_expected)}"
            if s.gaps_expected
            else "none expected"
        )
        right = set(s.drift_warned) & set(s.drift_expected)
        wrong = sorted(set(s.drift_warned) - set(s.drift_expected))
        drift = (
            f"{len(right)} of {len(s.drift_expected)}" if s.drift_expected else "none expected"
        ) + (f", wrongly: {', '.join(wrong)}" if wrong else "")
        cells = [
            r["case"], f"{len(s.found)} of {s.issues}", len(s.missed), len(s.false_alarms),
            day, gaps, drift, ", ".join(s.sensor_findings) or "none", r["seconds"],
        ]  # fmt: skip
        lines.append("| " + " | ".join(str(c) for c in cells) + " |")
    return "\n".join(lines)


def request_summary(rows: list[dict]) -> str:
    def pct(v):
        return "n/a" if v is None else f"{v:.2f}"

    columns = [
        "Request", "Case", "Recall", "Precision", "Verdict", "Missed", "Gap declared",
        "Cost ($)", "Tools",
    ]  # fmt: skip
    lines = ["| " + " | ".join(columns) + " |", "|" + "---|" * len(columns)]
    for r in rows:
        verdict = (
            "n/a" if r["verdict_ok"] is None else ("right" if r["verdict_ok"] else "wrong or none")
        )
        cells = [
            r["request"], r["case"], pct(r["recall"]), pct(r["precision"]), verdict,
            ", ".join(r["missed"]) or "none",
            (
                f"{len(r['gaps_declared'])} of {len(r['gaps_expected'])}"
                if r.get("gaps_expected")
                else "n/a"
            ),
            "n/a" if r.get("cost_usd") is None else f"{r['cost_usd']:.4f}",
            "n/a" if r.get("tool_calls") is None else r["tool_calls"],
        ]  # fmt: skip
        lines.append("| " + " | ".join(str(c) for c in cells) + " |")
    return "\n".join(lines)


def load_requests() -> list[Request]:
    return [Request.model_validate(r) for r in yaml.safe_load(REQUESTS.read_text())]


async def run_all(vks_dir: Path, analyst: str = "baseline") -> Path:
    out = RESULTS / analyst
    out.mkdir(parents=True, exist_ok=True)
    requests = load_requests()
    rows, request_rows = [], []
    for path in sorted(CASES.glob("*.yaml")):
        case = load_case(path)
        mine = [r for r in requests if case["id"] in r.cases]
        row, req_rows = await run_case(case, mine, vks_dir, analyst)
        (out / f"{row['case']}.json").write_text(json.dumps(row, indent=2) + "\n")
        rows.append(row)
        request_rows += req_rows
    request_rows.sort(key=lambda r: ([q.id for q in requests].index(r["request"]), r["case"]))
    (out / "summary.md").write_text(summary(rows) + "\n")
    (out / "requests.json").write_text(json.dumps(request_rows, indent=2) + "\n")
    (out / "requests.md").write_text(request_summary(request_rows) + "\n")
    return out
