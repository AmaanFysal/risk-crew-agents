"""Planner, guidance researcher, LLM writer and judge, with fake models and services."""

import contextlib
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from riskcrew.clients.guidesearch import GuidanceAnswer
from riskcrew.judge import Review, Score, make_judge, verdict_from
from riskcrew.planner import DEFAULT_QUESTIONS, PlanDraft, make_planner
from riskcrew.report_writer import Action, Draft, make_writer
from riskcrew.researcher import research
from riskcrew.state import Plan, Report, Section, Verdict

FIXTURES = Path(__file__).parent / "fixtures"
USAGE = SimpleNamespace(input_tokens=1000, output_tokens=100)


class FakeParser:
    """Returns the given parsed outputs in turn, or raises if given an exception."""

    def __init__(self, *outputs):
        self.outputs = list(outputs)
        self.messages = self
        self.prompts = []

    async def parse(self, **kwargs):
        self.prompts.append(kwargs["messages"][0]["content"])
        out = self.outputs.pop(0)
        if isinstance(out, Exception):
            raise out
        return SimpleNamespace(parsed_output=out, usage=USAGE)


def factory(llm):
    @contextlib.asynccontextmanager
    async def make():
        yield llm

    return make


async def rooms():
    return ["Lounge", "Room1"]


# Planner


async def test_question_plan_keeps_to_its_sections_and_focus():
    draft = PlanDraft(
        kind="question",
        sections=["outdoor"],
        rooms=["Lounge"],
        params=["pm25", "co2"],
        guidance_questions=[],
        reason="windows",
    )
    planner = make_planner(factory(FakeParser(draft)), "claude-haiku-5-5", rooms)
    plan = (await planner({"request": "Open the Lounge windows?"}))["plan"]
    assert plan.kind == "question"
    assert plan.sections == plan.run == ["indoor", "outdoor"]  # indoor is always needed
    assert plan.rooms == ["Lounge"] and plan.guidance_questions == []
    assert plan.cost_usd > 0


async def test_full_report_plan_has_every_section_and_questions():
    draft = PlanDraft(kind="full_report", sections=["indoor"], reason="weekly")
    llm = FakeParser(draft)
    plan = (await make_planner(factory(llm), "m", rooms)({"request": "The weekly report"}))["plan"]
    assert plan.sections == ["indoor", "guidance", "outdoor"]
    assert plan.guidance_questions == DEFAULT_QUESTIONS
    assert "Lounge, Room1" in llm.prompts[0]


async def test_planner_failure_falls_back_to_the_full_report():
    out = await make_planner(factory(FakeParser(RuntimeError("API down"))), "m", rooms)(
        {"request": "r"}
    )
    assert out["plan"].kind == "full_report" and out["plan"].sections == [
        "indoor",
        "guidance",
        "outdoor",
    ]
    assert out["events"][0].kind == "fallback" and "API down" in out["events"][0].detail


async def test_replan_runs_only_the_failed_sections_without_a_model_call():
    plan = Plan(
        request="r",
        sections=["indoor", "guidance", "outdoor"],
        run=["indoor", "guidance", "outdoor"],
    )
    verdict = Verdict(approved=False, failed=["guidance"], feedback={"guidance": "cite the source"})
    llm = FakeParser()
    out = await make_planner(factory(llm), "m", rooms)(
        {"request": "r", "plan": plan, "verdict": verdict}
    )
    assert out["plan"].run == ["guidance"] and out["plan"].feedback == {
        "guidance": "cite the source"
    }
    assert llm.prompts == []


# Researcher


class FakeGuideSearch:
    async def ask(self, question):
        name = "ask-not-found" if "PM2.5" in question else "ask-found"
        return GuidanceAnswer.model_validate(
            json.loads((FIXTURES / f"guidesearch/{name}.json").read_text())
        )


async def test_research_numbers_items_and_declares_what_is_not_covered():
    section = await research(
        FakeGuideSearch(), ["What CO2 level is poor?", "What is a safe PM2.5 level?"]
    )
    items = section.data["items"]
    assert [i["ref"] for i in items] == ["G1", "G2"]
    assert items[0]["found"] and items[0]["sources"]
    assert not items[1]["found"]
    assert section.note == "not covered by the guidance: G2"
    assert "Not covered by the indexed guidance" in section.content
    assert section.data["cost_usd"] > 0


# Writer


def _state():
    plan = Plan(
        request="Weekly report", sections=["indoor", "guidance"], run=["indoor", "guidance"]
    )
    sections = {
        "indoor": Section(
            name="indoor", status="ok", content="- [high] CO2 above 1500 ppm, peaking at 1942 ppm."
        ),
        "guidance": Section(
            name="guidance", status="ok", content="**[G1] CO2?** Above 1500ppm act.[1]"
        ),
    }
    return {"request": "Weekly report", "plan": plan, "sections": sections}


async def test_writer_adds_a_summary_and_cited_actions():
    draft = Draft(
        summary="The Lounge peaked at 1942 ppm.",
        actions=[
            Action(action="Ventilate at lunch.", reason="CO2 above 1500 ppm.", guidance=["G1"])
        ],
    )
    out = await make_writer(factory(FakeParser(draft)), "m", "low", [1500])(_state())
    text = out["report"].text
    assert (
        "## Summary" in text
        and "1. **Ventilate at lunch.** CO2 above 1500 ppm. (guidance G1)" in text
    )
    assert text.index("## Summary") < text.index("## Indoor air by room")
    assert "events" not in out


async def test_writer_with_an_unbacked_figure_falls_back():
    draft = Draft(summary="The Lounge peaked at 2500 ppm.", actions=[])
    out = await make_writer(factory(FakeParser(draft)), "m", "low", [1500])(_state())
    assert "## Summary" not in out["report"].text
    assert "figures not in the sections: 2500" in out["report"].flags[-1]
    assert out["events"][0].kind == "fallback"


async def test_writer_numbering_its_own_actions_is_not_a_figure():
    draft = Draft(
        summary="The Lounge peaked at 1942 ppm.",
        actions=[
            Action(action="Ventilate at lunch.", reason="CO2 above 1500 ppm.", guidance=["G1"]),
            Action(action="Check the fan.", reason="Peaks of 1942 ppm.", guidance=[]),
            Action(action="Open the door.", reason="CO2 above 1500 ppm.", guidance=["G1"]),
        ],
    )
    out = await make_writer(factory(FakeParser(draft)), "m", "low", [1500])(_state())
    assert "3. **Open the door.**" in out["report"].text
    assert "events" not in out


async def test_writer_failure_falls_back():
    out = await make_writer(factory(FakeParser(RuntimeError("timeout"))), "m", "low", [])(_state())
    assert out["report"].flags[-1].startswith("writer: fallback")


# Judge

REPORT = "# r\n\n## Indoor air by room\n\nx\n\n## Guidance\n\ny"


def _review(*scores):
    return Review(
        scores=[Score(criterion=c, score=s, section=sec, problem=p) for c, s, sec, p in scores]
    )


def test_verdict_from_scores():
    review = _review(
        ("completeness", 5, "indoor", ""), ("grounding", 2, "guidance", "actions cite nothing")
    )
    v = verdict_from(review, 3)
    assert not v.approved and v.failed == ["guidance"]
    assert v.feedback == {"guidance": "grounding: actions cite nothing"}
    assert v.scores["guidance"]["grounding"] == 2


async def test_judge_cannot_send_back_a_section_the_plan_lacks():
    state = _state() | {"report": Report(text=REPORT, sections=["indoor", "guidance"])}
    review = _review(
        ("completeness", 2, "outdoor", "no outdoor section"), ("accuracy", 5, "indoor", "")
    )
    out = await make_judge(factory(FakeParser(review)), "m", "medium", 3)(state)
    assert out["verdict"].approved
    assert out["open_issues"] == ["outdoor: completeness: no outdoor section"]


async def test_judge_failure_releases_the_report_unreviewed():
    state = _state() | {"report": Report(text="# r", sections=["indoor"])}
    out = await make_judge(factory(FakeParser(RuntimeError("overloaded"))), "m", "medium", 3)(state)
    assert out["verdict"].approved
    assert out["open_issues"][0].startswith("judge unavailable, report not reviewed")


@pytest.mark.parametrize("score", [3, 5])
async def test_judge_passes_at_or_above_the_threshold(score):
    state = _state() | {"report": Report(text=REPORT, sections=["indoor"])}
    review = _review(("honesty", score, "indoor", ""))
    out = await make_judge(factory(FakeParser(review)), "claude-sonnet-5-5", "medium", 3)(state)
    assert out["verdict"].approved and out["verdict"].cost_usd > 0


def test_worker_record_lists_statuses_notes_and_gaps():
    from riskcrew.judge import worker_record

    state = {
        "sections": {
            "indoor": Section(
                name="indoor",
                status="ok",
                data={"data_gaps": ["No readings from Room2 for 19 hours."]},
            ),
            "outdoor": Section(name="outdoor", status="cached", note="Open-Meteo unavailable"),
        }
    }
    record = worker_record(state)
    assert "- indoor: ok" in record and "data gap: No readings from Room2" in record
    assert "- outdoor: cached (Open-Meteo unavailable)" in record


def test_hidden_gap_leaves_no_mention_of_the_gap():
    from riskcrew.evaluation.checks import _hide_gap

    text = (
        "Room2 has a data gap from Thu 5 Nov 06:00 (19 hours). The Lounge is fine.\n"
        "4. **Check Room2.** No Room2 readings were recorded from Thu 5 Nov 06:00.\n"
        "- [sensor] The Room2 sensor last connected at Fri 6 Nov 02:00 (a reconnection).\n"
        "Data gaps: No readings from Room2."
    )
    hidden = _hide_gap(text, "Room2")
    assert "The Lounge is fine." in hidden
    assert "06:00" not in hidden and "reconnect" not in hidden and "Data gaps" not in hidden


async def test_a_missing_section_fails_in_code_even_if_the_judge_passes_it():
    state = _state() | {
        "report": Report(text="# r\n\n## Indoor air by room\n\nx", sections=["indoor", "guidance"])
    }
    review = _review(("completeness", 5, "indoor", ""))
    out = await make_judge(factory(FakeParser(review)), "m", "medium", 3)(state)
    assert not out["verdict"].approved
    assert out["verdict"].failed == ["guidance"]
    assert "not in the report" in out["verdict"].feedback["guidance"]
