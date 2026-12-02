"""Command line: run the pipeline once, or resume a run that stopped."""

from __future__ import annotations

import argparse
import asyncio
import uuid
from pathlib import Path

from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver

from riskcrew.graph import build_graph

DEFAULT_REQUEST = (
    "Assess the indoor air quality risk for Care Home A this week "
    "and produce a report with recommended actions."
)
CHECKPOINTS = Path(".checkpoints/riskcrew.sqlite")


def _print_result(state: dict, thread_id: str) -> None:
    print(f"thread: {thread_id}\n")
    print(state["report"].text)
    flags = state["report"].flags + state.get("open_issues", [])
    if flags:
        print("\nFlags:")
        for flag in flags:
            print(f"- {flag}")
    print("\nRun log:")
    for event in state.get("events", []):
        print(f"- {event.node}: {event.kind}" + (f" ({event.detail})" if event.detail else ""))


async def _run(request: str, thread_id: str, resume: bool) -> None:
    CHECKPOINTS.parent.mkdir(exist_ok=True)
    async with AsyncSqliteSaver.from_conn_string(str(CHECKPOINTS)) as saver:
        graph = build_graph(checkpointer=saver)
        config = {"configurable": {"thread_id": thread_id}}
        state = await graph.ainvoke(None if resume else {"request": request}, config)
        _print_result(state, thread_id)


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="riskcrew")
    sub = parser.add_subparsers(dest="command", required=True)
    run = sub.add_parser("run", help="Run the pipeline")
    run.add_argument("--request", default=DEFAULT_REQUEST)
    run.add_argument("--thread-id", help="Defaults to a new id")
    run.add_argument(
        "--resume", action="store_true", help="Continue a stopped run from its last checkpoint"
    )
    args = parser.parse_args(argv)

    if args.resume and not args.thread_id:
        parser.error("--resume needs --thread-id")
    asyncio.run(_run(args.request, args.thread_id or uuid.uuid4().hex[:12], args.resume))
