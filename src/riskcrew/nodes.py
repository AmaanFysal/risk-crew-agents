"""The real worker nodes, built around the data source clients.

`make_nodes()` returns a Nodes set for the graph: the fixed analyst and the outdoor
fetcher are real; the planner, researcher and judge are still stubs until phase 5.
Each node opens its clients per call, so nothing is shared across event loops.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import timedelta

from riskcrew import stubs
from riskcrew.analyst.agent import run_agent
from riskcrew.analyst.baseline import run_baseline
from riskcrew.analyst.models import AnalystResult
from riskcrew.analyst.tools import AnalystTools
from riskcrew.clients.guidesearch import GuideSearchClient
from riskcrew.clients.kaiterra import KaiterraClient, simulator_devices
from riskcrew.clients.open_meteo import ATTRIBUTION, OpenMeteoClient, OutdoorData
from riskcrew.config import Faults, Sources, load_models, load_pipeline, load_sources
from riskcrew.figure_check import check_findings
from riskcrew.graph import Nodes
from riskcrew.judge import make_judge
from riskcrew.llm import claude
from riskcrew.planner import DEFAULT_QUESTIONS, make_planner
from riskcrew.report_writer import make_writer
from riskcrew.researcher import research
from riskcrew.rules import Thresholds, known_figures, load_thresholds
from riskcrew.state import Section, WorkerTask
from riskcrew.writer import writer

SEVERITY_ORDER = {"high": 0, "medium": 1, "low": 2, "info": 3}


def format_indoor(result: AnalystResult) -> str:
    by_room = defaultdict(list)
    for f in result.findings:
        by_room[f.room].append(f)
    lines = [result.answer, ""] if result.answer else []
    rooms = (
        [r for r in result.rooms_checked if r in by_room] if result.answer else result.rooms_checked
    )
    for room in rooms:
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


# Port 9 (discard) has nothing listening, so connections are refused: a real failure.
DOWN_URL = "http://127.0.0.1:9/v1"
BAD_FIGURE = " It peaked at 9999 ppm."


class BadOutputLLM:
    """Fault injection: passes calls through, but adds a figure that is in no evidence to
    the first finding of the agent's first submit, so the figure check has to catch it."""

    def __init__(self, llm):
        self.llm = llm
        self.messages = self
        self.done = False

    async def create(self, **kwargs):
        response = await self.llm.messages.create(**kwargs)
        for block in response.content:
            is_submit = block.type == "tool_use" and block.name == "submit"
            if not self.done and is_submit and block.input.get("findings"):
                block.input["findings"][0]["claim"] += BAD_FIGURE
                self.done = True
        return response

    async def parse(self, **kwargs):
        return await self.llm.messages.parse(**kwargs)


def make_nodes(
    sources: Sources | None = None,
    thresholds: Thresholds | None = None,
    analyst_kind: str = "baseline",
    faults: Faults | None = None,
) -> Nodes:
    """`analyst_kind` is "baseline" (fixed rules), "agent" (Claude with tools), or
    "hybrid": the fixed analyst for a full weekly report, the agent for questions.

    `faults` switches on the faults that act inside the nodes (sensor API down, a failing
    agent tool, bad output); error, timeout and crash faults are applied by the graph.
    """
    sources = sources or load_sources()
    thresholds = thresholds or load_thresholds()
    faults = faults or Faults()
    setting = load_models()["analyst"]
    known = known_figures(thresholds)
    kaiterra_url = DOWN_URL if faults.sensor_api == "down" else sources.kaiterra.base_url

    def outdoor_client() -> OpenMeteoClient:
        o = sources.outdoor
        return OpenMeteoClient(o.latitude, o.longitude, o.cache_dir)

    def indoor_section(result: AnalystResult, source: str, extra: dict, status="ok", note=""):
        problems = check_findings(result.findings, result.evidence, known)
        if problems:
            status = "low_confidence"
            note = (note + "; " if note else "") + (
                f"{len(problems)} findings have figures not in their evidence"
            )
        return Section(
            name="indoor",
            status=status,
            note=note,
            content=format_indoor(result),
            source=source,
            data=result.model_dump(mode="json") | extra,
        )

    async def fixed(task: WorkerTask) -> AnalystResult:
        client = KaiterraClient(kaiterra_url, sources.kaiterra.key)
        try:
            devices = await simulator_devices(kaiterra_url)
            result = await run_baseline(client, devices, task["begin"], task["end"], thresholds)
        finally:
            await client.aclose()
        if faults.analyst == "bad_output" and result.findings:
            result.findings[0].claim += BAD_FIGURE
        return result

    async def analyst(task: WorkerTask) -> dict:
        # The planner decides full report or question; hybrid sends questions to the agent.
        kind = task.get("kind", "full_report")
        use_agent = analyst_kind == "agent" or (analyst_kind == "hybrid" and kind == "question")
        extra = {}
        if not use_agent:
            result = await fixed(task)
            return {
                "sections": {
                    "indoor": indoor_section(result, "Kaiterra API (fixed analyst)", extra)
                }
            }

        client = KaiterraClient(kaiterra_url, sources.kaiterra.key)
        outdoor = outdoor_client()
        try:
            devices = await simulator_devices(kaiterra_url)
            tools = AnalystTools(client, devices, outdoor, task["begin"], task["end"])
            if faults.agent_tool == "error":
                tools.failing_tools.add("device_status")
            async with claude() as raw:
                llm = BadOutputLLM(raw) if faults.analyst == "bad_output" else raw
                request = task["request"]
                if task["feedback"]:
                    request += f"\n\nA reviewer sent your last answer back: {task['feedback']}"
                result, stats = await run_agent(
                    llm, tools, request, thresholds, setting.model, setting.effort
                )
        finally:
            await client.aclose()
            await outdoor.aclose()
        extra |= {"stats": stats.model_dump() | {"cost_usd": stats.cost_usd}}
        source = f"Kaiterra API (agent, {setting.model})"
        return {"sections": {"indoor": indoor_section(result, source, extra)}}

    async def analyst_fallback(task: WorkerTask, reason: str) -> Section:
        """The agent failed: the fixed analyst answers, with its full report."""
        result = await fixed(task)
        note = f"The analyst failed ({reason}); the fixed analyst answered instead"
        return indoor_section(result, "Kaiterra API (fixed analyst)", {}, "fallback", note)

    async def outdoor(task: WorkerTask) -> dict:
        client = outdoor_client()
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

    async def outdoor_fallback(task: WorkerTask, reason: str) -> Section:
        """Open-Meteo failed: use the last good response for the period, marked as cached."""
        data = outdoor_client().cached(
            task["begin"].date(), (task["end"] - timedelta(days=1)).date()
        )
        fetched = f"{data.fetched_at:%a %-d %b %H:%M} UTC"
        note = f"Open-Meteo unavailable ({reason}); cached data fetched {fetched}"
        return Section(
            name="outdoor",
            status="cached",
            note=note,
            content=format_outdoor(data),
            source="Open-Meteo (cached)",
            data=data.model_dump(mode="json"),
        )

    async def researcher(task: WorkerTask) -> dict:
        questions = task.get("guidance_questions") or DEFAULT_QUESTIONS
        client = GuideSearchClient(sources.guidesearch.base_url)
        try:
            section = await research(client, questions)
        finally:
            await client.aclose()
        return {"sections": {"guidance": section}}

    async def room_names() -> list[str]:
        return [d.name.split(" (")[0] for d in await simulator_devices(kaiterra_url)]

    fallbacks = {"outdoor": outdoor_fallback}
    if analyst_kind != "baseline":
        fallbacks["analyst"] = analyst_fallback
    uses_claude = analyst_kind != "baseline"
    models = load_models()
    pipeline = load_pipeline()
    return Nodes(
        planner=make_planner(claude, models["planner"].model, room_names)
        if uses_claude
        else stubs.planner,
        analyst=analyst,
        researcher=researcher,
        outdoor=outdoor,
        writer=(
            make_writer(claude, models["writer"].model, models["writer"].effort, known)
            if uses_claude
            else writer
        ),
        judge=(
            make_judge(
                claude, models["judge"].model, models["judge"].effort, pipeline.judge.min_score
            )
            if uses_claude
            else stubs.judge
        ),
        fallbacks=fallbacks,
    )
