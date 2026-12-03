"""The LLM writer: a summary that answers the request and recommended actions citing the
guidance, put above the sections the workers wrote.

It may only use figures that are already in the sections; a code check enforces that. If
the call fails or the check fails, the simple writer's report goes out instead and the
report says so. Either way the sections themselves are unchanged.
"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field

from riskcrew.analyst.agent import PRICES
from riskcrew.figure_check import _matches, figures
from riskcrew.state import Event, Report, State
from riskcrew.writer import TITLES
from riskcrew.writer import writer as simple_writer

PROMPT = """You write the top of an indoor air quality report for the manager of a small UK \
care home. The sections below were produced by other workers; they will appear in full under \
what you write.

Request: {request}
Kind: {kind}

{sections}

Problems the pipeline declared: {flags}
{review}
Write:
- summary: two to five plain sentences that answer the request directly. For a question, \
answer it (yes, no, or what was found) first. Say plainly if a section is missing, cached, a \
fallback or low confidence, and what that leaves unknown.
- actions: for a full report, the three to six most useful actions in priority order; for a \
question, zero to three, only if they help. Each has the action, the reason (the finding it \
addresses), and the guidance refs (G1, G2, ...) that support it. Use a ref only if that \
guidance item says something that supports the action; if none does, give an empty list.

Rules: use only figures that appear in the sections above, copied exactly; do not round, \
add, or work out new numbers. Dates and clock times are fine. Do not invent guidance.
"""


class Action(BaseModel):
    action: str
    reason: str
    guidance: list[str] = Field(default_factory=list, description="Refs such as G1")


class Draft(BaseModel):
    summary: str
    actions: list[Action]


def _sections_text(state: State) -> str:
    parts = []
    for name in state["plan"].sections:
        s = state.get("sections", {}).get(name)
        body = (
            s.content
            if s and s.status != "missing"
            else f"(missing: {s.note if s else 'not produced'})"
        )
        parts.append(f"## {TITLES.get(name, name)}\n{body}")
    return "\n\n".join(parts)


def _review(state: State) -> str:
    verdict = state.get("verdict")
    if verdict is None or verdict.approved or not verdict.feedback:
        return ""
    points = "; ".join(f"{k}: {v}" for k, v in verdict.feedback.items())
    return f"\nA reviewer sent the last version back. Fix these in what you write: {points}\n"


def unbacked_figures(text: str, sources: str, known: list[float]) -> list[str]:
    values = [*known] + [float(f.replace(",", "")) for f in figures(sources)]
    return [f for f in figures(text) if not _matches(f, values)]


def render(draft: Draft) -> str:
    lines = ["## Summary", "", draft.summary]
    if draft.actions:
        lines += ["", "## Recommended actions", ""]
        for n, a in enumerate(draft.actions, 1):
            refs = f" (guidance {', '.join(a.guidance)})" if a.guidance else " (no guidance found)"
            lines.append(f"{n}. **{a.action}** {a.reason}{refs}")
    return "\n".join(lines)


def make_writer(llm_factory: Any, model: str, effort: str, known: list[float]):
    async def writer(state: State) -> dict:
        base = (await simple_writer(state))["report"]
        sections = _sections_text(state)
        try:
            async with llm_factory() as llm:
                response = await llm.messages.parse(
                    model=model,
                    max_tokens=8000,
                    messages=[
                        {
                            "role": "user",
                            "content": PROMPT.format(
                                request=state["request"],
                                kind=state["plan"].kind,
                                sections=sections,
                                flags="; ".join(base.flags) or "none",
                                review=_review(state),
                            ),
                        }
                    ],
                    output_format=Draft,
                    output_config={"effort": effort},
                )
            draft: Draft = response.parsed_output
            i, o = PRICES.get(model, (0.0, 0.0))
            cost = (response.usage.input_tokens * i + response.usage.output_tokens * o) / 1e6
            text = render(draft)
            # Check what the model wrote, not the list numbers render() adds.
            written = " ".join([draft.summary, *(f"{a.action} {a.reason}" for a in draft.actions)])
            bad = unbacked_figures(written, sections + " " + " ".join(base.flags), known)
            if bad:
                raise ValueError(f"figures not in the sections: {', '.join(bad)}")
        except Exception as e:
            reason = f"{type(e).__name__}: {e}"
            flag = f"writer: fallback (summary and actions left out: {reason})"
            report = base.model_copy(update={"flags": [*base.flags, flag]})
            return {
                "report": report,
                "events": [Event(node="writer", kind="fallback", detail=reason)],
            }
        title, _, body = base.text.partition("\n\n")
        report = Report(
            text=f"{title}\n\n{text}\n\n{body}",
            sections=base.sections,
            flags=base.flags,
            cost_usd=round(cost, 5),
        )
        return {"report": report}

    return writer
