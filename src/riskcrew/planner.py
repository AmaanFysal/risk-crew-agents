"""The planner: reads the request and decides what the run does.

One structured Claude Haiku call: is this the full weekly report or a question, which
sections it needs, which rooms and parameters it is about, and what to ask GuideSearch.
If the call fails the run still goes ahead with the default plan (the full report), and
the run log says so. A re-plan after the judge rejects is decided in code, not by the
model: re-run the failed sections with the judge's feedback.
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field

from riskcrew.analyst.agent import PRICES
from riskcrew.state import SECTIONS, Event, Plan, SectionName, State

# Asked when the planner falls back, and offered to it as examples.
DEFAULT_QUESTIONS = [
    "What CO2 level shows a room is poorly ventilated, and what should staff do about it?",
    "How can ventilation be improved in a care home lounge or dining room?",
    "What should be done about high humidity in a care home bathroom?",
    "What is a safe level of PM2.5 indoors?",
]

PROMPT = """You plan the work for one request from the manager of a small UK care home about \
its indoor air quality sensors. The data covers one week, {begin} to {end}, for these rooms: \
{rooms}. The Lounge is also the dining room.

Request: {request}

Decide:
- kind: "full_report" if it asks for the overall weekly assessment of the home (with \
recommended actions); otherwise "question".
- sections: which report sections to produce. "indoor" (the sensor analysis) is always \
needed. Add "outdoor" (outdoor air quality and weather) if outdoor conditions matter to the \
answer, such as opening windows or comparing indoor with outdoor air; a full report always \
has it. Add "guidance" (UK guidance on ventilation and air quality) if the answer should say \
what to do or cite a standard; a full report always has it; a question only about the \
sensors themselves does not.
- rooms and params: the rooms and parameters (co2, pm25, pm10, tvoc, temp, rh) the request \
is about; empty lists mean all.
- guidance_questions: if guidance is needed, one to four short questions for a guidance \
search over UK care home infection control and ventilation guidance (HSE, UKHSA, CQC), \
each about one topic. Examples: {examples}. Otherwise an empty list.
"""


class PlanDraft(BaseModel):
    kind: Literal["full_report", "question"]
    sections: list[SectionName]
    rooms: list[str] = Field(default_factory=list)
    params: list[str] = Field(default_factory=list)
    guidance_questions: list[str] = Field(default_factory=list)
    reason: str


def default_plan(request: str, **period) -> Plan:
    return Plan(
        request=request,
        sections=list(SECTIONS),
        run=list(SECTIONS),
        kind="full_report",
        guidance_questions=DEFAULT_QUESTIONS,
        **period,
    )


def plan_from(draft: PlanDraft, request: str, **period) -> Plan:
    sections = [s for s in SECTIONS if s in draft.sections or s == "indoor"]
    if draft.kind == "full_report":
        sections = list(SECTIONS)
    questions = draft.guidance_questions[:4] if "guidance" in sections else []
    if "guidance" in sections and not questions:
        questions = DEFAULT_QUESTIONS
    return Plan(
        request=request,
        sections=sections,
        run=sections,
        kind=draft.kind,
        rooms=draft.rooms,
        params=draft.params,
        guidance_questions=questions,
        **period,
    )


async def draft_plan(
    llm: Any, request: str, plan: Plan, rooms: list[str], model: str
) -> tuple[PlanDraft, float]:
    response = await llm.messages.parse(
        model=model,
        max_tokens=4000,
        messages=[
            {
                "role": "user",
                "content": PROMPT.format(
                    request=request,
                    rooms=", ".join(rooms),
                    begin=f"{plan.begin:%a %-d %b}",
                    end=f"{plan.end:%a %-d %b %Y}",
                    examples="; ".join(DEFAULT_QUESTIONS),
                ),
            }
        ],
        output_format=PlanDraft,
        output_config={"effort": "low"},
    )
    i, o = PRICES.get(model, (0.0, 0.0))
    return response.parsed_output, (
        response.usage.input_tokens * i + response.usage.output_tokens * o
    ) / 1e6


def make_planner(llm_factory: Any, model: str, rooms: Any):
    """A planner node. `llm_factory` returns an async Claude client (a context manager);
    `rooms` is an async function returning the room names."""

    async def planner(state: State) -> dict:
        verdict = state.get("verdict")
        if verdict is not None:  # a re-plan: only the sections the judge failed
            plan = state["plan"].model_copy(
                update={"run": verdict.failed, "feedback": verdict.feedback}
            )
            return {"plan": plan}
        period = {k: state[k] for k in ("begin", "end") if k in state}
        base = default_plan(state["request"], **period)
        try:
            names = await rooms()
            async with llm_factory() as llm:
                draft, cost = await draft_plan(llm, state["request"], base, names, model)
        except Exception as e:  # the run goes ahead with the full report
            event = Event(
                node="planner", kind="fallback", detail=f"default plan: {type(e).__name__}: {e}"
            )
            return {"plan": base, "events": [event]}
        plan = plan_from(draft, state["request"], **period).model_copy(update={"cost_usd": cost})
        return {"plan": plan}

    return planner
