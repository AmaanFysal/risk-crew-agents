"""Command line: run the pipeline once, or resume a run that stopped."""

from __future__ import annotations

import argparse
import asyncio
import os
import uuid
from pathlib import Path

from dotenv import load_dotenv

from riskcrew.config import load_faults
from riskcrew.demo import trace_config
from riskcrew.faults import InjectedCrash
from riskcrew.graph import build_graph, sqlite_checkpointer
from riskcrew.nodes import make_nodes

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


async def _run(request: str, thread_id: str, resume: bool, stub: bool, analyst: str) -> None:
    CHECKPOINTS.parent.mkdir(exist_ok=True)
    faults = load_faults()
    async with sqlite_checkpointer(str(CHECKPOINTS)) as saver:
        nodes = None if stub else make_nodes(analyst_kind=analyst, faults=faults)
        graph = build_graph(nodes, faults=faults, checkpointer=saver)
        config = trace_config(thread_id, request, "stub" if stub else analyst, faults)
        try:
            state = await graph.ainvoke(None if resume else {"request": request}, config)
        except InjectedCrash as e:
            print(f"thread: {thread_id}\n\nThe run crashed: {e}.")
            print("Its finished work is checkpointed. Continue it with:")
            flags = " --stub" if stub else f" --analyst {analyst}"
            print(f"  uv run riskcrew run --resume --thread-id {thread_id}{flags}")
            raise SystemExit(1) from None
        _print_result(state, thread_id)


def _eval(action: str, vks_dir: Path, analyst: str) -> None:
    from riskcrew.evaluation import keys, run

    if action == "checks":
        from riskcrew.evaluation import checks

        out = asyncio.run(checks.run_checks(vks_dir))
        print((out / "summary.md").read_text())
        return
    if action == "faults":
        from riskcrew.evaluation import faults

        out = asyncio.run(faults.run_faults(vks_dir))
        print((out / "summary.md").read_text())
        return
    if action == "keys":
        for path in keys.write_keys(vks_dir):
            print(f"wrote {path.relative_to(keys.ROOT)}")
    else:
        out = asyncio.run(run.run_all(vks_dir, analyst))
        print((out / "summary.md").read_text())
        print((out / "requests.md").read_text())


def main(argv: list[str] | None = None) -> None:
    load_dotenv(Path(__file__).resolve().parents[2] / ".env")
    parser = argparse.ArgumentParser(prog="riskcrew")
    sub = parser.add_subparsers(dest="command", required=True)
    run = sub.add_parser("run", help="Run the pipeline")
    run.add_argument("--request", default=DEFAULT_REQUEST)
    run.add_argument("--thread-id", help="Defaults to a new id")
    run.add_argument(
        "--resume", action="store_true", help="Continue a stopped run from its last checkpoint"
    )
    run.add_argument("--analyst", choices=["baseline", "agent", "hybrid"], default="baseline")
    run.add_argument(
        "--stub", action="store_true", help="Use the stub nodes: no simulator or network needed"
    )
    ev = sub.add_parser("eval", help="Answer keys and evaluation runs (need the simulator)")
    ev.add_argument("action", choices=["keys", "run", "faults", "checks"])
    ev.add_argument("--analyst", choices=["baseline", "agent", "hybrid"], default="baseline")
    ev.add_argument(
        "--vks-dir",
        default=os.environ.get("VKS_DIR"),
        help="virtual-kaiterra-sensor checkout (default: $VKS_DIR)",
    )
    args = parser.parse_args(argv)

    if args.command == "eval":
        if not args.vks_dir:
            parser.error("eval needs --vks-dir or VKS_DIR")
        _eval(args.action, Path(args.vks_dir).expanduser(), args.analyst)
        return

    if args.resume and not args.thread_id:
        parser.error("--resume needs --thread-id")
    asyncio.run(
        _run(
            args.request,
            args.thread_id or uuid.uuid4().hex[:12],
            args.resume,
            args.stub,
            args.analyst,
        )
    )
