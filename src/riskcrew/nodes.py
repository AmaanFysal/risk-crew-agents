"""The real worker nodes, built around the data source clients.

`make_nodes()` returns a Nodes set for the graph: the fixed analyst and the outdoor
fetcher are real; the planner, researcher and judge are still stubs until phase 5.
Each node opens its clients per call, so nothing is shared across event loops.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import timedelta

from riskcrew import stubs
from riskcrew.analyst.baseline import run_baseline
from riskcrew.analyst.models import AnalystResult
from riskcrew.clients.kaiterra import KaiterraClient, simulator_devices
from riskcrew.clients.open_meteo import ATTRIBUTION, OpenMeteoClient, OutdoorData
from riskcrew.config import Sources, load_sources
from riskcrew.figure_check import check_findings
from riskcrew.graph import Nodes
from riskcrew.rules import Thresholds, load_thresholds
from riskcrew.state import Section, WorkerTask
from riskcrew.writer import writer

SEVERITY_ORDER = {"high": 0, "medium": 1, "low": 2, "info": 3}


def format_indoor(result: AnalystResult) -> str:
    by_room = defaultdict(list)
    for f in result.findings:
        by_room[f.room].append(f)
    lines = []
    for room in result.rooms_checked:
        lines.append(f"### {room}")
        found = sorted(by_room.get(room, []), key=lambda f: SEVERITY_ORDER[f.severity])
        if not found:
            lines.append("- No problems found.")
        for f in found:
            label = f.severity if f.cause == "air" else "sensor"
            lines.append(f"- [{label}] {f.claim}")
        lines.append("")
    if result.data_gaps:
        lines.append("Data gaps: " + " ".join(result.data_gaps))
    return "\n".join(lines).strip()


def format_outdoor(data: OutdoorData) -> str:
    def mean(values):
        vals = [v for v in values if v is not None]
        return sum(vals) / len(vals) if vals else None

    pm = mean(data.air["pm2_5"])
    pm_max = max(v for v in data.air["pm2_5"] if v is not None)
    temp = mean(data.weather["temperature_2m"])
    rain = sum(v for v in data.weather["precipitation"] if v is not None)
    text = (
        f"Outdoor PM2.5 averaged {pm:.1f} µg/m³ (highest hour {pm_max:g} µg/m³); "
        f"mean temperature {temp:.1f} °C; {rain:.1f} mm of rain over the week."
    )
    if data.source == "cache":
        text += f" Cached data, fetched {data.fetched_at:%a %-d %b %H:%M} UTC."
    return f"{text}\n\n{ATTRIBUTION}"


def make_nodes(sources: Sources | None = None, thresholds: Thresholds | None = None) -> Nodes:
    sources = sources or load_sources()
    thresholds = thresholds or load_thresholds()

    async def analyst(task: WorkerTask) -> dict:
        client = KaiterraClient(sources.kaiterra.base_url, sources.kaiterra.key)
        try:
            devices = await simulator_devices(sources.kaiterra.base_url)
            result = await run_baseline(client, devices, task["begin"], task["end"], thresholds)
        finally:
            await client.aclose()
        problems = check_findings(result.findings, result.evidence)
        status, note = "ok", ""
        if problems:
            status = "low_confidence"
            note = f"{len(problems)} findings have figures not in their evidence"
        section = Section(
            name="indoor",
            status=status,
            note=note,
            content=format_indoor(result),
            source="Kaiterra API (fixed analyst)",
            data=result.model_dump(mode="json"),
        )
        return {"sections": {"indoor": section}}

    async def outdoor(task: WorkerTask) -> dict:
        client = OpenMeteoClient(
            sources.outdoor.latitude, sources.outdoor.longitude, sources.outdoor.cache_dir
        )
        try:
            data = await client.fetch(
                task["begin"].date(), (task["end"] - timedelta(days=1)).date()
            )
        finally:
            await client.aclose()
        section = Section(
            name="outdoor",
            status="ok",
            content=format_outdoor(data),
            source="Open-Meteo",
            data=data.model_dump(mode="json"),
        )
        return {"sections": {"outdoor": section}}

    return Nodes(
        planner=stubs.planner,
        analyst=analyst,
        researcher=stubs.researcher,
        outdoor=outdoor,
        writer=writer,
        judge=stubs.judge,
    )
