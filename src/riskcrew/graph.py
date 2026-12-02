"""The RiskCrew graph.

planner -> [analyst | researcher | outdoor] -> writer -> judge -> gate
                ^                                              |
                +---- rejected: re-run failed sections only ---+

Workers run in parallel through Send. Their results merge in the `sections`
reducer, which is the merge step. Each worker has a per-attempt timeout, retries
with exponential backoff, and an error handler that records the section as
missing so the report still comes out.
"""

from __future__ import annotations

import contextlib
from dataclasses import dataclass, field
from typing import Any

import aiosqlite
from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer
from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver
from langgraph.errors import NodeError, NodeTimeoutError
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, RetryPolicy, Send

from riskcrew import stubs
from riskcrew.config import Faults, PipelineSettings, load_faults, load_pipeline
from riskcrew.faults import crash, inject
from riskcrew.state import Event, Section, State, WorkerTask

# Which worker node builds which section.
SECTION_NODES = {"indoor": "analyst", "guidance": "researcher", "outdoor": "outdoor"}
WORKERS = tuple(SECTION_NODES.values())

# Failures worth another attempt. Bad input or a bug will not fix itself.
RETRYABLE = (ConnectionError, NodeTimeoutError)


@dataclass
class Nodes:
    """The node implementations. Tests and later phases swap in their own."""

    planner: Any = stubs.planner
    analyst: Any = stubs.analyst
    researcher: Any = stubs.researcher
    outdoor: Any = stubs.outdoor
    writer: Any = stubs.writer
    judge: Any = stubs.judge
    # Per worker: async (task, reason) -> Section, run once retries are used up.
    fallbacks: dict[str, Any] = field(default_factory=dict)


def dispatch(state: State) -> list[Send] | str:
    plan = state["plan"]
    sends = [
        Send(
            SECTION_NODES[name],
            WorkerTask(
                section=name,
                request=plan.request,
                begin=plan.begin,
                end=plan.end,
                feedback=plan.feedback.get(name, ""),
                kind=plan.kind,
                guidance_questions=plan.guidance_questions,
            ),
        )
        for name in plan.run
    ]
    return sends or "writer"


def _describe(error: BaseException) -> str:
    if isinstance(error, NodeTimeoutError):
        return f"timed out after {error.elapsed:.1f}s"
    return f"{type(error).__name__}: {error}"


def make_error_handler(node: str, max_attempts: int, fallback: Any = None):
    """Runs once retries are used up. Tries the worker's fallback if it has one;
    otherwise, or if that fails too, records the section as missing. The run goes on."""

    async def handle(task: WorkerTask, error: NodeError) -> Command:
        reason = _describe(error.error)
        if isinstance(error.error, RETRYABLE):
            reason += f"; gave up after {max_attempts} attempts"
        events = [Event(node=node, kind="failed", detail=reason)]
        if fallback is not None:
            try:
                section = await fallback(task, reason)
                events.append(Event(node=node, kind="fallback", detail=section.note))
                return Command(
                    goto="writer", update={"sections": {task["section"]: section}, "events": events}
                )
            except Exception as e:  # the fallback failed too: declare the gap
                reason += f"; fallback failed: {_describe(e)}"
                events.append(Event(node=node, kind="failed", detail=f"fallback: {_describe(e)}"))
        section = Section(name=task["section"], status="missing", note=reason)
        # Go on to the writer explicitly: a failed node's own edge does not run, so
        # when every worker in a pass fails, nothing else would start the writer.
        return Command(
            goto="writer", update={"sections": {task["section"]: section}, "events": events}
        )

    handle.__name__ = f"{node}_error_handler"
    return handle


def make_gate(settings: PipelineSettings):
    async def gate(state: State) -> Command:
        verdict = state["verdict"]
        if verdict.approved:
            return Command(goto=END, update={"events": [Event(node="gate", kind="released")]})
        rejections = state.get("rejections", 0) + 1
        if rejections >= settings.judge.max_rejections:
            issues = [
                f"{name}: {verdict.feedback.get(name, 'below threshold')}"
                for name in verdict.failed
            ]
            return Command(
                goto=END,
                update={
                    "rejections": rejections,
                    "open_issues": issues,
                    "events": [
                        Event(
                            node="gate",
                            kind="released",
                            detail=f"{rejections} rejections, issues listed",
                        )
                    ],
                },
            )
        return Command(
            goto="planner",
            update={
                "rejections": rejections,
                "events": [Event(node="gate", kind="replan", detail=", ".join(verdict.failed))],
            },
        )

    return gate


def build_graph(
    nodes: Nodes | None = None,
    settings: PipelineSettings | None = None,
    faults: Faults | None = None,
    checkpointer: Any = None,
):
    nodes = nodes or Nodes()
    settings = settings or load_pipeline()
    faults = faults if faults is not None else load_faults()
    w = settings.workers
    retry = RetryPolicy(
        initial_interval=w.initial_interval,
        backoff_factor=2.0,
        max_interval=w.max_interval,
        max_attempts=w.max_attempts,
        jitter=True,
        retry_on=RETRYABLE,
    )

    g = StateGraph(State)
    g.add_node("planner", nodes.planner)
    for node in WORKERS:
        g.add_node(
            node,
            inject(node, faults.for_node(node), getattr(nodes, node)),
            input_schema=WorkerTask,
            retry_policy=retry,
            timeout=w.timeouts.get(node, w.timeout),
            error_handler=make_error_handler(node, w.max_attempts, nodes.fallbacks.get(node)),
        )
        g.add_edge(node, "writer")
    g.add_node("writer", crash(nodes.writer) if faults.writer == "crash" else nodes.writer)
    g.add_node("judge", nodes.judge)
    g.add_node("gate", make_gate(settings), destinations=("planner", END))

    g.add_edge(START, "planner")
    g.add_conditional_edges("planner", dispatch, [*WORKERS, "writer"])
    g.add_edge("writer", "judge")
    g.add_edge("judge", "gate")
    return g.compile(checkpointer=checkpointer)


# State types the checkpointer may load back. LangGraph warns about (and will later
# refuse) unregistered types in checkpoints.
STATE_TYPES = ("Plan", "Section", "Report", "Verdict", "Event")


@contextlib.asynccontextmanager
async def sqlite_checkpointer(path: str):
    serde = JsonPlusSerializer(allowed_msgpack_modules=[("riskcrew.state", t) for t in STATE_TYPES])
    async with aiosqlite.connect(path) as conn:
        yield AsyncSqliteSaver(conn, serde=serde)
