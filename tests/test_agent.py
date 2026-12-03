"""The agent loop and its tools, with a scripted model in place of Claude."""

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest

from riskcrew.analyst.agent import run_agent
from riskcrew.analyst.tools import SUBMIT, TOOLS, AnalystTools, ToolError
from riskcrew.clients.kaiterra import DeviceInfo, DeviceStatus, Point, Series
from riskcrew.clients.open_meteo import AIR_QUALITY_URL, OpenMeteoClient
from riskcrew.rules import load_thresholds

T0 = datetime(2026, 11, 2, tzinfo=UTC)
END = T0 + timedelta(days=7)
FIXTURES = Path(__file__).parent / "fixtures"


class FakeKaiterra:
    """A Lounge whose CO2 passes 1,500 ppm for 40 minutes at lunch every day."""

    def __init__(self):
        self.history_calls = 0

    async def history(self, device_id, begin, end, group_by=None):
        self.history_calls += 1
        points = []
        for m in range(7 * 24 * 60):
            t = begin + timedelta(minutes=m + 1)
            lunch = 12 * 60 <= (m % 1440) < 12 * 60 + 40
            points.append(Point(ts=t, value=1700 if lunch else 600))
        return {"co2": Series(param="rco2", units="ppm", span=60, points=points)}

    async def device(self, device_id):
        return DeviceStatus.model_validate(
            {
                "id": device_id,
                "name": "Lounge",
                "model": "SE-200",
                "firmware_version": "x",
                "handshake": {"ts": T0.isoformat(), "modules": []},
            }
        )


def make_tools(outdoor=None) -> AnalystTools:
    return AnalystTools(FakeKaiterra(), [DeviceInfo(id="d1", name="Lounge (x)")], outdoor, T0, END)


def tool_use(name, args, id_):
    return SimpleNamespace(type="tool_use", id=id_, name=name, input=args)


def turn(*blocks, stop="tool_use"):
    usage = SimpleNamespace(
        input_tokens=1000,
        output_tokens=200,
        cache_creation_input_tokens=0,
        cache_read_input_tokens=0,
    )
    return SimpleNamespace(content=list(blocks), stop_reason=stop, usage=usage)


class ScriptedLLM:
    def __init__(self, *responses):
        self.responses = list(responses)
        self.requests = []
        self.messages = self

    async def create(self, **kwargs):
        self.requests.append({**kwargs, "messages": list(kwargs["messages"])})  # as sent
        return self.responses.pop(0)


def finding(claim, evidence=("ev_01",)):
    return {
        "room": "Lounge",
        "param": "co2",
        "claim": claim,
        "evidence": list(evidence),
        "cause": "air",
        "severity": "high",
        "confidence": "high",
        "days": ["2026-11-02 Mon"],
    }


def submit(findings, verdict=None, id_="s1"):
    args = {
        "answer": "Lunch is poorly ventilated.",
        "verdict": verdict,
        "findings": findings,
        "data_gaps": [],
    }
    return tool_use("submit", args, id_)


EXCEED = (
    "find_exceedances",
    {"room": "Lounge", "param": "co2", "threshold": 1500, "min_minutes": 15},
)
GOOD = "CO2 above 1500 ppm 7 times on 7 days (280 minutes in all), peaking at 1700 ppm."


async def test_tool_call_then_submit():
    llm = ScriptedLLM(turn(tool_use(*EXCEED, "t1")), turn(submit([finding(GOOD)])))
    result, stats = await run_agent(
        llm, make_tools(), "Was the Lounge ventilated at lunch?", load_thresholds()
    )

    assert [f.claim for f in result.findings] == [GOOD]
    assert result.findings[0].days == [T0.date()]
    assert result.answer == "Lunch is poorly ventilated."
    assert result.stopped_reason == "done"
    assert (stats.turns, stats.tool_calls, stats.resubmits) == (2, 1, 0)
    assert stats.cost_usd > 0
    first = llm.requests[0]
    assert first["model"] == "claude-haiku-5-5"
    assert [t["name"] for t in first["tools"]] == [t["name"] for t in [*TOOLS, SUBMIT]]
    assert "1500" in first["system"] and "Lounge" in first["system"]
    second_turn_results = llm.requests[1]["messages"][-1]["content"]
    assert json.loads(second_turn_results[0]["content"])["evidence_id"] == "ev_01"


async def test_wrong_figure_is_sent_back_once():
    bad = "CO2 above 1500 ppm on 9 days, peaking at 2100 ppm."
    llm = ScriptedLLM(
        turn(tool_use(*EXCEED, "t1")),
        turn(submit([finding(bad)], id_="s1")),
        turn(submit([finding(GOOD)], id_="s2")),
    )
    result, stats = await run_agent(llm, make_tools(), "r", load_thresholds())

    feedback = llm.requests[2]["messages"][-1]["content"][0]
    assert feedback["is_error"] and "2100" in feedback["content"]
    assert stats.resubmits == 1
    assert [f.claim for f in result.findings] == [GOOD]


async def test_finding_still_wrong_after_resubmit_is_dropped():
    bad = "CO2 peaked at 2100 ppm."
    llm = ScriptedLLM(
        turn(tool_use(*EXCEED, "t1")),
        turn(submit([finding(bad), finding(GOOD)], id_="s1")),
        turn(submit([finding(bad), finding(GOOD)], id_="s2")),
    )
    result, stats = await run_agent(llm, make_tools(), "r", load_thresholds())
    assert [f.claim for f in result.findings] == [GOOD]
    assert stats.dropped_findings == 1


async def test_budget_is_enforced_in_code():
    llm = ScriptedLLM(
        turn(tool_use(*EXCEED, "t1"), tool_use("list_rooms", {}, "t2")),
        turn(submit([finding(GOOD)])),
    )
    result, stats = await run_agent(llm, make_tools(), "r", load_thresholds(), budget=1)

    refused = llm.requests[1]["messages"][-1]["content"][1]
    assert refused["is_error"] and "budget" in refused["content"]
    assert stats.tool_calls == 1
    assert result.stopped_reason == "budget"
    assert result.findings  # still submitted what it had


async def test_bad_tool_call_comes_back_as_an_error():
    llm = ScriptedLLM(
        turn(
            tool_use(
                "summarise", {"room": "Kitchen", "param": "co2", "start": None, "end": None}, "t1"
            )
        ),
        turn(submit([])),
    )
    _, stats = await run_agent(llm, make_tools(), "r", load_thresholds())
    error = llm.requests[1]["messages"][-1]["content"][0]
    assert error["is_error"] and "unknown room" in error["content"]
    assert stats.tool_errors == 1


async def test_no_submit_after_a_nudge_is_an_error():
    text = SimpleNamespace(type="text", text="I think the air is fine.")
    llm = ScriptedLLM(turn(text, stop="end_turn"), turn(text, stop="end_turn"))
    result, _ = await run_agent(llm, make_tools(), "r", load_thresholds())
    assert llm.requests[1]["messages"][-1]["content"].startswith("Call submit")
    assert result.stopped_reason == "error"
    assert result.findings == []


async def test_refusal_stops_the_run():
    llm = ScriptedLLM(turn(stop="refusal"))
    result, _ = await run_agent(llm, make_tools(), "r", load_thresholds())
    assert result.stopped_reason == "error"


# Tools


async def test_room_data_is_fetched_once():
    tools = make_tools()
    await tools.call("summarise", {"room": "Lounge", "param": "co2", "start": None, "end": None})
    await tools.call("daily_summary", {"room": "Lounge", "param": "co2"})
    assert tools.kaiterra.history_calls == 1
    assert [e.id for e in tools.evidence] == ["ev_01", "ev_02"]


async def test_exceedances_and_profile():
    tools = make_tools()
    out = await tools.call("find_exceedances", EXCEED[1])
    assert (out["count"], out["total_minutes"], out["peak"]) == (7, 280, 1700)
    profile = await tools.call("daily_profile", {"room": "Lounge", "param": "co2"})
    assert profile["hours"]["12:00"] > profile["hours"]["09:00"]


async def test_window_is_capped():
    tools = make_tools()
    with pytest.raises(ToolError, match="narrow the window"):
        await tools.call(
            "get_window",
            {
                "room": "Lounge",
                "param": "co2",
                "start": "2026-11-02T00:00Z",
                "end": "2026-11-03T00:00Z",
                "step": "1m",
            },
        )


async def test_outdoor_hourly_for_a_short_window_daily_otherwise(tmp_path):
    def recorded(request):
        name = "air-quality" if str(request.url).startswith(AIR_QUALITY_URL) else "weather"
        return httpx.Response(
            200, json=json.loads((FIXTURES / f"open_meteo/{name}.json").read_text())
        )

    client = OpenMeteoClient(
        51.5, -0.1, tmp_path, http=httpx.AsyncClient(transport=httpx.MockTransport(recorded))
    )
    tools = make_tools(client)
    hour = await tools.call("outdoor", {"start": "2026-11-05T14:00Z", "end": "2026-11-05T14:00Z"})
    assert hour["hourly"][0]["pm25"] == 11.1
    week = await tools.call("outdoor", {"start": None, "end": None})
    assert len(week["daily"]) == 7


async def test_answer_figures_are_checked_too():
    bad = submit([finding(GOOD)], id_="s1")
    bad.input["answer"] = "CO2 passed 1500 ppm for 999 minutes."
    llm = ScriptedLLM(
        turn(tool_use(*EXCEED, "t1")), turn(bad), turn(submit([finding(GOOD)], id_="s2"))
    )
    result, stats = await run_agent(llm, make_tools(), "r", load_thresholds())
    feedback = llm.requests[2]["messages"][-1]["content"][0]["content"]
    assert "answer: figure 999" in feedback
    assert stats.resubmits == 1 and result.answer == "Lunch is poorly ventilated."


async def test_described_evidence_ids_are_reduced_to_ids():
    described = finding(GOOD, evidence=["ev_01: find_exceedances Lounge co2 >1500"])
    llm = ScriptedLLM(turn(tool_use(*EXCEED, "t1")), turn(submit([described])))
    result, stats = await run_agent(llm, make_tools(), "r", load_thresholds())
    assert result.findings[0].evidence == ["ev_01"]
    assert stats.resubmits == 0


async def test_a_failing_tool_call_is_traced_as_an_error(monkeypatch):
    # The agent catches tool errors and hands them back to the model, so the agent's
    # own run ends fine; the tool's run must still end with the error.
    from unittest.mock import MagicMock

    import langsmith
    from langsmith import run_trees

    ended = []
    original = run_trees.RunTree.end

    def spy(self, *args, **kwargs):
        original(self, *args, **kwargs)
        ended.append((self.name, self.error))

    monkeypatch.setattr(run_trees.RunTree, "end", spy)
    t = make_tools()
    t.failing_tools = {"device_status"}
    with langsmith.tracing_context(enabled=True, client=MagicMock(spec=langsmith.Client)):
        with pytest.raises(Exception, match="injected fault"):
            await t.call("device_status", {"room": "Lounge"})
        await t.call("list_rooms", {})
    errors = dict(ended)
    assert "injected fault" in errors["device_status"]
    assert errors["list_rooms"] is None


def test_tool_markup_leaked_into_the_answer_is_cut_off():
    from riskcrew.analyst.agent import _answer_and_verdict

    leaked = 'Thursday cannot be judged.</answer>\n<parameter name="verdict">no'
    assert _answer_and_verdict(leaked, None) == ("Thursday cannot be judged.", "no")
    assert _answer_and_verdict(leaked, "yes") == ("Thursday cannot be judged.", "yes")
    null = 'Every check was clean.</answer>\n<parameter name="verdict">null'
    assert _answer_and_verdict(null, None) == ("Every check was clean.", None)
    assert _answer_and_verdict("Plain answer.", None) == ("Plain answer.", None)
