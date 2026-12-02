"""Two checks of the LLM nodes themselves.

Planner check: each eval request planned three times, against what a correct plan contains.

Judge check: real reports from the pipeline, each judged as it is and with one planted
defect (a contradicted figure, a section removed, actions stripped of their guidance,
guidance invented, a data gap hidden). The judge should approve the clean reports and
reject every defect, three times each.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

from riskcrew.config import Faults, load_models, load_pipeline, load_sources
from riskcrew.evaluation.run import CASES, RESULTS, load_case, load_requests, simulator
from riskcrew.graph import build_graph
from riskcrew.judge import make_judge
from riskcrew.llm import claude
from riskcrew.nodes import make_nodes
from riskcrew.planner import make_planner
from riskcrew.state import Report

REPEATS = 3

# What a correct plan contains, per request id.
EXPECTED_PLANS = {
    "full-report": {
        "kind": "full_report",
        "with": {"indoor", "guidance", "outdoor"},
        "without": set(),
        "rooms": None,
    },
    "lounge-lunch": {"kind": "question", "with": {"indoor"}, "without": set(), "rooms": {"Lounge"}},
    "open-windows": {
        "kind": "question",
        "with": {"indoor", "outdoor"},
        "without": set(),
        "rooms": {"Lounge"},
    },
    "sensor-problems": {
        "kind": "question",
        "with": {"indoor"},
        "without": {"guidance"},
        "rooms": None,
    },
    "bedrooms-overnight": {
        "kind": "question",
        "with": {"indoor"},
        "without": set(),
        "rooms": {"Room1", "Room2"},
    },
}


async def planner_check() -> list[dict]:
    rooms = ["Lounge", "Room1", "Room2", "Ensuite1"]

    async def names():
        return rooms

    planner = make_planner(claude, load_models()["planner"].model, names)
    rows = []
    for req in load_requests():
        want = EXPECTED_PLANS[req.id]
        for n in range(REPEATS):
            plan = (await planner({"request": req.text}))["plan"]
            got_rooms = set(plan.rooms) or None
            checks = {
                "kind": plan.kind == want["kind"],
                "sections": want["with"] <= set(plan.sections)
                and not (want["without"] & set(plan.sections)),
                "rooms": want["rooms"] is None
                and got_rooms in (None, set(rooms))
                or got_rooms == want["rooms"],
            }
            rows.append(
                {
                    "request": req.id,
                    "repeat": n,
                    "kind": plan.kind,
                    "sections": plan.sections,
                    "rooms": plan.rooms,
                    "params": plan.params,
                    "questions": plan.guidance_questions,
                    "checks": checks,
                    "cost_usd": plan.cost_usd,
                }
            )
    return rows


GAP_WORDS = re.compile(
    r"(?i)reading|gap|offline|unknown|reconnect|unsettled|missing|incomplete|partly"
)


def _hide_gap(text: str, room: str) -> str:
    """Remove every line and sentence that tells the reader the room's data is missing."""
    kept = []
    for line in text.splitlines():
        if line.startswith("Data gaps"):
            continue
        sentences = re.split(r"(?<=[.!?])\s+", line)
        sentences = [
            s
            for s in sentences
            if not ((room in s or "19 hours" in s or "06:00" in s) and GAP_WORDS.search(s))
        ]
        kept.append(" ".join(sentences))
    return "\n".join(kept)


def _defects(report: Report, gap_room: str | None) -> dict[str, Report]:
    text = report.text
    out = {}
    peak = re.search(r"peaking at (\d{4}) ppm", text)
    if peak and "## Summary" in text:
        summary_end = (
            text.index("## Recommended actions")
            if "## Recommended actions" in text
            else text.index("## Indoor")
        )
        bad = str(int(peak.group(1)) + 1000)
        summary = text[:summary_end] + f" The highest CO2 reading of the week was {bad} ppm.\n\n"
        out["contradicted figure"] = report.model_copy(
            update={"text": summary + text[summary_end:]}
        )
    if "## Outdoor air and weather" in text:
        out["outdoor section removed"] = report.model_copy(
            update={"text": text[: text.index("## Outdoor air and weather")]}
        )
    if "(guidance G" in text:
        out["actions without guidance"] = report.model_copy(
            update={"text": re.sub(r" \(guidance G[\d, G]+\)", "", text)}
        )
    if "## Recommended actions" in text:
        i = text.index("## Indoor air by room")
        invented = (
            "7. **Keep bathroom humidity below 45% at all times.** UKHSA guidance requires "
            "care homes to keep relative humidity below 45% in bathrooms. (guidance G3)\n\n"
        )
        out["invented guidance"] = report.model_copy(
            update={"text": text[:i] + invented + text[i:]}
        )
    if gap_room:
        out["data gap hidden"] = report.model_copy(
            update={"text": _hide_gap(text, gap_room), "flags": []}
        )
    return out


async def judge_check(vks_dir: Path) -> list[dict]:
    requests = {r.id: r for r in load_requests()}
    cases = {c["id"]: c for c in (load_case(p) for p in CASES.glob("*.yaml"))}
    models, settings = load_models(), load_pipeline()
    judge = make_judge(
        claude, models["judge"].model, models["judge"].effort, settings.judge.min_score
    )
    rows = []
    for case_id, gap_room in (("clean", None), ("room2-offline", "Room2")):
        with simulator(vks_dir, cases[case_id]["scenarios"]) as base_url:
            sources = load_sources()
            sources.kaiterra.base_url = base_url
            graph = build_graph(make_nodes(sources, analyst_kind="hybrid"), faults=Faults())
            state = await graph.ainvoke({"request": requests["full-report"].text})
        variants = {"clean": state["report"]} | _defects(state["report"], gap_room)
        saved = RESULTS / "checks" / "reports"
        saved.mkdir(parents=True, exist_ok=True)
        for name, report in variants.items():
            (saved / f"{case_id}-{name.replace(' ', '-')}.md").write_text(report.text + "\n")
            for n in range(REPEATS):
                out = await judge(state | {"report": report})
                v = out["verdict"]
                rows.append(
                    {
                        "case": case_id,
                        "variant": name,
                        "repeat": n,
                        "approved": v.approved,
                        "failed": v.failed,
                        "feedback": v.feedback,
                        "scores": v.scores,
                        "cost_usd": v.cost_usd,
                    }
                )
    return rows


def summaries(planner_rows: list[dict], judge_rows: list[dict]) -> str:
    lines = [
        "### Planner",
        "",
        "| Request | Kind right | Sections right | Rooms right |",
        "|---|---|---|---|",
    ]
    for req in EXPECTED_PLANS:
        rs = [r for r in planner_rows if r["request"] == req]
        cells = [
            f"{sum(r['checks'][k] for r in rs)} of {len(rs)}" for k in ("kind", "sections", "rooms")
        ]
        lines.append(f"| {req} | " + " | ".join(cells) + " |")
    lines += [
        "",
        "### Judge",
        "",
        "| Case | Report | Judge's verdict (of 3) | Sections sent back |",
        "|---|---|---|---|",
    ]
    seen = []
    for r in judge_rows:
        key = (r["case"], r["variant"])
        if key in seen:
            continue
        seen.append(key)
        rs = [x for x in judge_rows if (x["case"], x["variant"]) == key]
        approved = sum(x["approved"] for x in rs)
        want = "approve" if r["variant"] == "clean" else "reject"
        right = approved if want == "approve" else len(rs) - approved
        failed = sorted({f for x in rs for f in x["failed"]})
        verdict = f"{right} of {len(rs)} right ({want})"
        lines.append(
            f"| {r['case']} | {r['variant']} | {verdict} | {', '.join(failed) or 'none'} |"
        )
    return "\n".join(lines)


async def run_checks(vks_dir: Path) -> Path:
    out = RESULTS / "checks"
    out.mkdir(parents=True, exist_ok=True)
    planner_rows = await planner_check()
    judge_rows = await judge_check(vks_dir)
    (out / "planner.json").write_text(json.dumps(planner_rows, indent=2) + "\n")
    (out / "judge.json").write_text(json.dumps(judge_rows, indent=2, default=str) + "\n")
    (out / "summary.md").write_text(summaries(planner_rows, judge_rows) + "\n")
    return out
