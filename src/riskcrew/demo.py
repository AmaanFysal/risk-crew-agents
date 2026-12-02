"""One pipeline run with its outcome, for the Streamlit view and the HTTP API.

A run with the crash fault dies after its workers; it is then resumed from its
checkpoint without the fault, as the CLI's --resume would, and the result says so.
"""

from __future__ import annotations

import time
import uuid
from pathlib import Path

from pydantic import BaseModel

from riskcrew.config import Faults, load_sources
from riskcrew.faults import InjectedCrash
from riskcrew.graph import build_graph, sqlite_checkpointer
from riskcrew.nodes import make_nodes

CHECKPOINTS = Path(".checkpoints/riskcrew.sqlite")


def trace_config(thread_id: str, request: str, analyst: str, faults: Faults) -> dict:
    """Run config with what a LangSmith trace should be found by: fault, analyst, thread."""
    on = {k: v for k, v in faults.model_dump().items() if v != "none"}
    tags = [f"analyst:{analyst}"] + ([f"fault:{k}={v}" for k, v in on.items()] or ["fault:none"])
    return {
        "configurable": {"thread_id": thread_id},
        "run_name": "riskcrew " + (", ".join(f"{k}={v}" for k, v in on.items()) or "normal run"),
        "tags": tags,
        "metadata": {"thread_id": thread_id, "request": request, "faults": on, "analyst": analyst},
    }


def run_cost(state: dict) -> float:
    """What the run spent on Claude, across the nodes (US dollars). For a run the judge
    sent back, the judge's earlier passes are not included."""
    sections = state.get("sections", {})
    indoor = sections.get("indoor")
    guidance = sections.get("guidance")
    parts = [
        state["plan"].cost_usd if state.get("plan") else 0,
        ((indoor.data.get("stats") or {}).get("cost_usd") or 0) if indoor else 0,
        (guidance.data.get("cost_usd") or 0) if guidance else 0,
        state["report"].cost_usd if state.get("report") else 0,
        state["verdict"].cost_usd if state.get("verdict") else 0,
    ]
    return round(sum(parts), 5)


class SectionOutcome(BaseModel):
    name: str
    status: str
    source: str
    note: str


class RunOutcome(BaseModel):
    thread_id: str
    request: str
    analyst: str
    faults: dict[str, str]
    report: str
    flags: list[str]
    sections: list[SectionOutcome]
    events: list[str]
    seconds: float
    cost_usd: float
    crashed_and_resumed: bool = False


def outcome(
    state: dict,
    thread_id: str,
    request: str,
    analyst: str,
    faults: Faults,
    seconds: float,
    crashed: bool,
) -> RunOutcome:
    sections = state.get("sections", {})
    cost = run_cost(state)
    return RunOutcome(
        thread_id=thread_id,
        request=request,
        analyst=analyst,
        faults={k: v for k, v in faults.model_dump().items() if v != "none"},
        report=state["report"].text,
        flags=state["report"].flags + state.get("open_issues", []),
        sections=[
            SectionOutcome(name=n, status=s.status, source=s.source, note=s.note)
            for n, s in sections.items()
        ],
        events=[
            f"{e.node}: {e.kind}" + (f" ({e.detail})" if e.detail else "")
            for e in state.get("events", [])
        ],
        seconds=round(seconds, 1),
        cost_usd=round(cost, 5),
        crashed_and_resumed=crashed,
    )


async def run_pipeline(
    request: str,
    analyst: str = "hybrid",
    faults: Faults | None = None,
    kaiterra_url: str | None = None,
    checkpoints: Path = CHECKPOINTS,
    thread_id: str | None = None,
) -> RunOutcome:
    faults = faults or Faults()
    thread_id = thread_id or uuid.uuid4().hex[:12]
    sources = load_sources()
    if kaiterra_url:
        sources.kaiterra.base_url = kaiterra_url
    checkpoints.parent.mkdir(parents=True, exist_ok=True)
    config = trace_config(thread_id, request, analyst, faults)
    started = time.monotonic()
    crashed = False
    async with sqlite_checkpointer(str(checkpoints)) as saver:
        graph = build_graph(
            make_nodes(sources, analyst_kind=analyst, faults=faults),
            faults=faults,
            checkpointer=saver,
        )
        try:
            state = await graph.ainvoke({"request": request}, config)
        except InjectedCrash:
            crashed = True
            healthy = build_graph(
                make_nodes(sources, analyst_kind=analyst), faults=Faults(), checkpointer=saver
            )
            state = await healthy.ainvoke(None, config)
    return outcome(state, thread_id, request, analyst, faults, time.monotonic() - started, crashed)


async def load_run(thread_id: str, checkpoints: Path = CHECKPOINTS) -> dict | None:
    """The saved state of a run, or None if there is no such run."""
    if not checkpoints.exists():
        return None
    async with sqlite_checkpointer(str(checkpoints)) as saver:
        snapshot = await build_graph(faults=Faults(), checkpointer=saver).aget_state(
            {"configurable": {"thread_id": thread_id}}
        )
    return snapshot.values or None
