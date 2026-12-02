"""Each fault in the plan's table, and how the pipeline recovers from it."""

import json
from collections import Counter
from datetime import UTC, date, datetime
from pathlib import Path

import httpx
import pytest
from test_agent import EXCEED, GOOD, ScriptedLLM, finding, make_tools, submit, tool_use, turn

from riskcrew import stubs
from riskcrew.analyst.agent import run_agent
from riskcrew.clients.open_meteo import AIR_QUALITY_URL, OpenMeteoClient
from riskcrew.config import Faults, load_faults, load_sources
from riskcrew.faults import InjectedCrash
from riskcrew.graph import Nodes, build_graph, sqlite_checkpointer
from riskcrew.nodes import BAD_FIGURE, BadOutputLLM, make_nodes
from riskcrew.rules import load_thresholds
from riskcrew.state import Section

REQUEST = {"request": "Assess Care Home A this week"}
FIXTURES = Path(__file__).parent / "fixtures"
TASK = {
    "section": "outdoor",
    "request": "r",
    "begin": datetime(2026, 11, 2, tzinfo=UTC),
    "end": datetime(2026, 11, 9, tzinfo=UTC),
    "feedback": "",
}


def test_each_switch_takes_only_its_own_modes():
    assert load_faults(env="sensor_api=down,agent_tool=error,writer=crash,analyst=bad_output")
    for bad in ("outdoor=bad_output", "writer=error", "sensor_api=timeout"):
        with pytest.raises(ValueError):
            load_faults(env=bad)


# Fallbacks in the graph


async def test_failed_worker_uses_its_fallback(settings):
    async def cached(task, reason):
        return Section(
            name="outdoor", status="cached", note=f"cached ({reason})", content="old data"
        )

    nodes = Nodes(fallbacks={"outdoor": cached})
    out = await build_graph(nodes, settings, Faults(outdoor="error")).ainvoke(REQUEST)

    section = out["sections"]["outdoor"]
    assert section.status == "cached"
    assert "gave up after 3 attempts" in section.note
    assert [(e.node, e.kind) for e in out["events"][:2]] == [
        ("outdoor", "failed"),
        ("outdoor", "fallback"),
    ]
    assert any(f.startswith("outdoor: cached") for f in out["report"].flags)


async def test_failed_fallback_declares_the_gap(settings):
    async def broken(task, reason):
        raise LookupError("no cached outdoor data")

    out = await build_graph(
        Nodes(fallbacks={"outdoor": broken}), settings, Faults(outdoor="error")
    ).ainvoke(REQUEST)
    section = out["sections"]["outdoor"]
    assert section.status == "missing"
    assert "fallback failed: LookupError: no cached outdoor data" in section.note


# Crash and resume


async def test_crash_then_resume_reuses_finished_work(settings, tmp_path):
    calls = Counter()

    def counted(name):
        async def run(task):
            calls[name] += 1
            return await getattr(stubs, name)(task)

        return run

    nodes = Nodes(
        analyst=counted("analyst"), researcher=counted("researcher"), outdoor=counted("outdoor")
    )
    config = {"configurable": {"thread_id": "t"}}
    async with sqlite_checkpointer(str(tmp_path / "cp.sqlite")) as saver:
        with pytest.raises(InjectedCrash):
            await build_graph(nodes, settings, Faults(writer="crash"), saver).ainvoke(
                REQUEST, config
            )
        out = await build_graph(nodes, settings, Faults(), saver).ainvoke(None, config)

    assert calls == Counter(analyst=1, researcher=1, outdoor=1)
    assert out["report"].flags == []


# Faults inside the nodes


def _sources(tmp_path):
    sources = load_sources()
    sources.outdoor.cache_dir = tmp_path / "cache"
    return sources


async def test_outdoor_fallback_uses_the_cache_and_says_when(tmp_path):
    def recorded(request):
        name = "air-quality" if str(request.url).startswith(AIR_QUALITY_URL) else "weather"
        return httpx.Response(
            200, json=json.loads((FIXTURES / f"open_meteo/{name}.json").read_text())
        )

    sources = _sources(tmp_path)
    o = sources.outdoor
    client = OpenMeteoClient(
        o.latitude,
        o.longitude,
        o.cache_dir,
        http=httpx.AsyncClient(transport=httpx.MockTransport(recorded)),
        now=lambda: datetime(2026, 12, 2, 9, 30, tzinfo=UTC),
    )
    await client.fetch(date(2026, 11, 2), date(2026, 11, 8))

    section = await make_nodes(sources).fallbacks["outdoor"](TASK, "Open-Meteo unreachable")

    assert section.status == "cached"
    assert "cached data fetched Wed 2 Dec 09:30 UTC" in section.note
    assert "Cached data, fetched Wed 2 Dec 09:30 UTC." in section.content


async def test_no_cache_means_the_outdoor_fallback_fails(tmp_path):
    with pytest.raises(LookupError):
        await make_nodes(_sources(tmp_path)).fallbacks["outdoor"](TASK, "down")


def test_only_the_agent_has_an_analyst_fallback(tmp_path):
    assert "analyst" not in make_nodes(_sources(tmp_path)).fallbacks
    assert "analyst" in make_nodes(_sources(tmp_path), analyst_kind="hybrid").fallbacks


async def test_bad_output_adds_an_unbacked_figure_that_the_check_catches():
    llm = BadOutputLLM(
        ScriptedLLM(
            turn(tool_use(*EXCEED, "t1")),
            turn(submit([finding(GOOD)], id_="s1")),
            turn(submit([finding(GOOD)], id_="s2")),
        )
    )
    result, stats = await run_agent(llm, make_tools(), "r", load_thresholds())
    assert stats.resubmits == 1
    assert any("9999" in p for p in stats.figure_problems)
    assert result.findings[0].claim == GOOD  # the corrected resubmit
    first_submit = llm.llm.requests[2]["messages"][-2]["content"][0]
    assert first_submit.input["findings"][0]["claim"].endswith(BAD_FIGURE)


async def test_failing_tool_comes_back_to_the_agent_as_unavailable():
    tools = make_tools()
    tools.failing_tools.add("device_status")
    llm = ScriptedLLM(turn(tool_use("device_status", {"room": "Lounge"}, "t1")), turn(submit([])))
    _, stats = await run_agent(llm, tools, "r", load_thresholds())
    error = llm.requests[1]["messages"][-1]["content"][0]
    assert error["is_error"] and "Data source unavailable" in error["content"]
    assert stats.tool_errors == 1


async def test_a_pass_where_every_worker_fails_still_reaches_the_writer(settings):
    """A failed node's own edge does not run, so the error handler must lead on."""
    out = await build_graph(
        Nodes(), settings, Faults(analyst="error", researcher="error", outdoor="error")
    ).ainvoke(REQUEST)
    assert {n: s.status for n, s in out["sections"].items()} == {
        "indoor": "missing",
        "guidance": "missing",
        "outdoor": "missing",
    }
    assert out["events"][-1].kind == "released"


async def test_a_rerun_that_fails_again_is_released_with_its_issue(settings):
    from riskcrew.state import Verdict

    async def judge(state):
        return {
            "verdict": Verdict(approved=False, failed=["outdoor"], feedback={"outdoor": "missing"})
        }

    out = await build_graph(Nodes(judge=judge), settings, Faults(outdoor="error")).ainvoke(REQUEST)
    kinds = [f"{e.node}: {e.kind}" for e in out["events"]]
    assert kinds.count("gate: replan") == 1 and kinds[-1] == "gate: released"
    assert out["open_issues"] == ["outdoor: missing"]
