"""The judge: Claude Sonnet scores the report against the rubric and names the sections to redo.

A criterion scored below the threshold fails the section the judge ties it to, and a planned
section whose heading is not in the report fails in code whatever the judge says; the gate then
sends those sections back to their workers with the judge's feedback, at most twice. Figures
are already checked in code, so the judge is told the result rather than asked to recompute.
If the judge itself fails, the report is released marked as not reviewed.
"""

from __future__ import annotations

from typing import Any, Literal

import yaml
from pydantic import BaseModel, Field

from riskcrew.analyst.agent import PRICES
from riskcrew.config import CONFIG_DIR
from riskcrew.state import Event, SectionName, State, Verdict
from riskcrew.writer import TITLES

Criterion = Literal["completeness", "accuracy", "grounding", "honesty"]

PROMPT = """You review an indoor air quality report for a small UK care home before it goes to \
the manager. Score it against each criterion from 1 (fails) to 5 (fully meets it).

Criteria:
{criteria}

How to read the report:
- Its sections are "indoor" (sensor analysis), "guidance" (UK guidance from a search over \
HSE, UKHSA and CQC pages, items G1, G2, ...) and "outdoor" (outdoor air and weather). The \
planned sections for this request are: {sections}.
- The figures in the indoor findings were checked in code against the data: {figure_check}.
- A section that is missing, cached, a fallback or low confidence is acceptable for honesty \
only if the report says so; it still counts against completeness if it is missing.
- Guidance that is "not covered" is acceptable if the report says so and does not invent it.
- Grounding: every recommended action must end with the guidance refs that support it, or \
say that no guidance was found. An action with neither fails grounding, as does a ref to \
guidance that does not say what the action claims.
- Honesty: below is what the workers themselves recorded while building the report. Every \
gap, fallback, cached source or uncovered guidance item in it must be stated in the report; \
one that the report leaves out, or contradicts, fails honesty.
- The request was: {request}

What the workers recorded:
{record}

For every criterion give the score, the section most responsible (indoor, guidance or \
outdoor; the section to redo if it is low), and the problem in one sentence (empty if none).

The report:

{report}
"""


class Score(BaseModel):
    criterion: Criterion
    score: int = Field(ge=1, le=5)
    section: SectionName
    problem: str


class Review(BaseModel):
    scores: list[Score]


def load_rubric() -> dict[str, str]:
    return yaml.safe_load((CONFIG_DIR / "rubric.yaml").read_text())["criteria"]


def verdict_from(review: Review, min_score: int) -> Verdict:
    failed: dict[str, list[str]] = {}
    for s in review.scores:
        if s.score < min_score:
            failed.setdefault(s.section, []).append(f"{s.criterion}: {s.problem}")
    scores: dict[str, dict[str, int]] = {}
    for s in review.scores:
        scores.setdefault(s.section, {})[s.criterion] = s.score
    return Verdict(
        approved=not failed,
        scores=scores,
        failed=list(failed),
        feedback={k: " ".join(v) for k, v in failed.items()},
    )


def missing_sections(text: str, sections: list[str]) -> list[str]:
    return [s for s in sections if f"## {TITLES.get(s, s)}" not in text]


def worker_record(state: State) -> str:
    """The pipeline's own account of the run, for the judge to hold the report to."""
    lines = []
    for name, sec in state.get("sections", {}).items():
        lines.append(f"- {name}: {sec.status}" + (f" ({sec.note})" if sec.note else ""))
        for gap in sec.data.get("data_gaps", []) if sec.data else []:
            lines.append(f"  - data gap: {gap}")
    return "\n".join(lines) or "- nothing recorded"


def make_judge(llm_factory: Any, model: str, effort: str, min_score: int):
    rubric = load_rubric()

    async def judge(state: State) -> dict:
        plan, report = state["plan"], state["report"]
        indoor = state.get("sections", {}).get("indoor")
        figure_check = (
            "all figures are backed by the data"
            if indoor and indoor.status != "low_confidence"
            else (indoor.note if indoor else "no indoor section")
        )
        prompt = PROMPT.format(
            record=worker_record(state),
            criteria="\n".join(f"- {k}: {v}" for k, v in rubric.items()),
            sections=", ".join(plan.sections),
            figure_check=figure_check,
            request=state["request"],
            report=report.text + ("\n\nFlags: " + "; ".join(report.flags) if report.flags else ""),
        )
        try:
            async with llm_factory() as llm:
                response = await llm.messages.parse(
                    model=model,
                    max_tokens=8000,
                    messages=[{"role": "user", "content": prompt}],
                    output_format=Review,
                    output_config={"effort": effort},
                )
        except Exception as e:  # release unreviewed rather than block the report
            reason = f"{type(e).__name__}: {e}"
            return {
                "verdict": Verdict(approved=True),
                "open_issues": [f"judge unavailable, report not reviewed ({reason})"],
                "events": [Event(node="judge", kind="failed", detail=reason)],
            }
        i, o = PRICES.get(model, (0.0, 0.0))
        cost = (response.usage.input_tokens * i + response.usage.output_tokens * o) / 1e6
        verdict = verdict_from(response.parsed_output, min_score)
        # Completeness is a fact, so it is also checked in code: every planned section's
        # heading must be in the report.
        absent = missing_sections(report.text, plan.sections)
        if absent:
            feedback = dict(verdict.feedback)
            for name in absent:
                feedback[name] = (
                    feedback.get(name, "") + " completeness: the section is not in the report."
                ).strip()
            verdict = verdict.model_copy(
                update={
                    "failed": sorted(set(verdict.failed) | set(absent)),
                    "feedback": feedback,
                    "approved": False,
                }
            )
        # A section the plan does not have cannot be redone: note it, do not loop on it.
        outside = [f for f in verdict.failed if f not in plan.sections]
        failed = [f for f in verdict.failed if f in plan.sections]
        update = {"cost_usd": round(cost, 5), "failed": failed, "approved": not failed}
        out = {"verdict": verdict.model_copy(update=update)}
        if outside:
            out["open_issues"] = [f"{f}: {verdict.feedback[f]}" for f in outside]
        return out

    return judge
