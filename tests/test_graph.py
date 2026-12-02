import asyncio
from collections import Counter

import pytest
from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver

from riskcrew import stubs
from riskcrew.config import Faults
from riskcrew.graph import Nodes, build_graph
from riskcrew.state import Section, Verdict

REQUEST = {"request": "Assess Care Home A this week"}


def counted(fn, calls: Counter, name: str):
    async def wrapper(arg):
        calls[name] += 1
        return await fn(arg)

    return wrapper


def counting_nodes(calls: Counter, **overrides) -> Nodes:
    base = {name: getattr(stubs, name) for name in ("analyst", "researcher", "outdoor", "judge")}
    base.update(overrides)
    return Nodes(**{name: counted(fn, calls, name) for name, fn in base.items()})


async def test_normal_run_produces_every_section(settings, no_faults):
    out = await build_graph(settings=settings, faults=no_faults).ainvoke(REQUEST)

    assert {name: s.status for name, s in out["sections"].items()} == {
        "indoor": "ok",
        "guidance": "ok",
        "outdoor": "ok",
    }
    assert out["report"].flags == []
    assert [e.kind for e in out["events"]] == ["released"]


@pytest.mark.parametrize("mode", ["error", "timeout"])
async def test_injected_fault_retries_then_declares_the_gap(settings, mode):
    calls = Counter()
    graph = build_graph(counting_nodes(calls), settings, Faults(outdoor=mode))

    out = await graph.ainvoke(REQUEST)

    assert calls["outdoor"] == 0  # the fault wraps the node, so the real body never runs
    outdoor = out["sections"]["outdoor"]
    assert outdoor.status == "missing"
    assert "gave up after 3 attempts" in outdoor.note
    assert any(flag.startswith("outdoor: missing") for flag in out["report"].flags)
    assert out["sections"]["indoor"].status == "ok"
    assert out["sections"]["guidance"].status == "ok"


async def test_retryable_failure_is_attempted_max_attempts_times(settings, no_faults):
    calls = Counter()

    async def flaky(task):
        raise ConnectionError("sensor API unreachable")

    out = await build_graph(counting_nodes(calls, analyst=flaky), settings, no_faults).ainvoke(
        REQUEST
    )

    assert calls["analyst"] == settings.workers.max_attempts
    assert out["sections"]["indoor"].status == "missing"


async def test_timeout_is_retried(settings, no_faults):
    calls = Counter()

    async def slow(task):
        await asyncio.sleep(10)

    out = await build_graph(counting_nodes(calls, researcher=slow), settings, no_faults).ainvoke(
        REQUEST
    )

    assert calls["researcher"] == settings.workers.max_attempts
    assert out["sections"]["guidance"].note.startswith("timed out")


async def test_bug_is_not_retried(settings, no_faults):
    calls = Counter()

    async def broken(task):
        raise ValueError("bad column name")

    out = await build_graph(counting_nodes(calls, analyst=broken), settings, no_faults).ainvoke(
        REQUEST
    )

    assert calls["analyst"] == 1
    assert out["sections"]["indoor"].note == "ValueError: bad column name"


async def test_rejection_reruns_only_the_failed_section(settings, no_faults):
    calls = Counter()
    verdicts = iter(
        [
            Verdict(approved=False, failed=["guidance"], feedback={"guidance": "cite HSE"}),
            Verdict(approved=True),
        ]
    )

    async def judge(state):
        return {"verdict": next(verdicts)}

    out = await build_graph(counting_nodes(calls, judge=judge), settings, no_faults).ainvoke(
        REQUEST
    )

    assert calls == Counter(analyst=1, researcher=2, outdoor=1, judge=2)
    assert "revised after: cite HSE" in out["sections"]["guidance"].content
    assert [e.kind for e in out["events"]] == ["replan", "released"]


async def test_rejection_cap_releases_with_open_issues(settings, no_faults):
    calls = Counter()

    async def judge(state):
        return {
            "verdict": Verdict(approved=False, failed=["indoor"], feedback={"indoor": "no figures"})
        }

    out = await build_graph(counting_nodes(calls, judge=judge), settings, no_faults).ainvoke(
        REQUEST
    )

    assert calls["judge"] == settings.judge.max_rejections
    assert out["rejections"] == settings.judge.max_rejections
    assert out["open_issues"] == ["indoor: no figures"]
    assert out["events"][-1].kind == "released"


async def test_resume_after_crash_does_not_repeat_finished_work(settings, no_faults, tmp_path):
    calls = Counter()
    crashed = False

    async def writer(state):
        nonlocal crashed
        if not crashed:
            crashed = True
            raise RuntimeError("process killed")
        return await stubs.writer(state)

    nodes = counting_nodes(calls)
    nodes.writer = writer
    config = {"configurable": {"thread_id": "t1"}}

    async with AsyncSqliteSaver.from_conn_string(str(tmp_path / "cp.sqlite")) as saver:
        graph = build_graph(nodes, settings, no_faults, checkpointer=saver)
        with pytest.raises(RuntimeError, match="process killed"):
            await graph.ainvoke(REQUEST, config)

        out = await graph.ainvoke(None, config)

    assert calls == Counter(analyst=1, researcher=1, outdoor=1, judge=1)
    assert isinstance(out["sections"]["indoor"], Section)
    assert out["report"].flags == []
