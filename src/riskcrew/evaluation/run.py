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
from riskcrew.evaluation.keys import ROOT, SCENARIOS, load_key
from riskcrew.evaluation.score import Score, score
from riskcrew.graph import build_graph
from riskcrew.nodes import make_nodes

CASES = ROOT / "eval" / "cases"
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


async def run_case(case: dict, vks_dir: Path) -> dict:
    sources = load_sources()
    with simulator(vks_dir, case["scenarios"]) as base_url:
        sources.kaiterra.base_url = base_url
        graph = build_graph(make_nodes(sources), faults=Faults())
        started = time.monotonic()
        state = await graph.ainvoke({"request": "Assess the indoor air quality risk this week."})
        seconds = round(time.monotonic() - started, 1)
    indoor = state["sections"]["indoor"]
    result = (
        AnalystResult.model_validate(indoor.data)
        if indoor.data
        else AnalystResult(findings=[], rooms_checked=[])
    )
    keys = [load_key(name) for name in case["scenarios"]]
    s = score(result, keys)
    return {
        "case": case["id"],
        "scenarios": case["scenarios"],
        "seconds": seconds,
        "indoor_status": indoor.status,
        "score": s.model_dump(mode="json") | {"recall": round(s.recall, 3)},
        "findings": [f.model_dump(mode="json") for f in result.findings],
        "data_gaps": result.data_gaps,
        "report": state["report"].text,
    }


def summary(rows: list[dict]) -> str:
    columns = [
        "Case", "Issues found", "Missed", "False alarms", "Day recall (mean)",
        "Gaps declared", "Sensor findings", "Time (s)",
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
        cells = [
            r["case"], f"{len(s.found)} of {s.issues}", len(s.missed), len(s.false_alarms),
            day, gaps, ", ".join(s.sensor_findings) or "none", r["seconds"],
        ]  # fmt: skip
        lines.append("| " + " | ".join(str(c) for c in cells) + " |")
    return "\n".join(lines)


async def run_all(vks_dir: Path, analyst: str = "baseline") -> Path:
    out = RESULTS / analyst
    out.mkdir(parents=True, exist_ok=True)
    rows = []
    for path in sorted(CASES.glob("*.yaml")):
        row = await run_case(load_case(path), vks_dir)
        (out / f"{row['case']}.json").write_text(json.dumps(row, indent=2) + "\n")
        rows.append(row)
    (out / "summary.md").write_text(summary(rows) + "\n")
    return out
