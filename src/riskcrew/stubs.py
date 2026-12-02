"""Stand-in nodes with fixed output and no LLM or network calls.

They let the graph, its recovery paths and checkpointing be built and tested
before any real worker exists. Each one is replaced in a later phase.
"""

from __future__ import annotations

from riskcrew.state import SECTIONS, Plan, Section, State, Verdict, WorkerTask
from riskcrew.writer import writer  # noqa: F401  (the default writer)


async def planner(state: State) -> dict:
    """First pass: every section. Re-plan: only the sections the judge failed."""
    verdict = state.get("verdict")
    if verdict is None:
        period = {k: state[k] for k in ("begin", "end") if k in state}
        plan = Plan(request=state["request"], sections=list(SECTIONS), run=list(SECTIONS), **period)
    else:
        plan = state["plan"].model_copy(
            update={"run": verdict.failed, "feedback": verdict.feedback}
        )
    return {"plan": plan}


def _worker(section: str, source: str):
    async def run(task: WorkerTask) -> dict:
        content = f"[stub {section} section for: {task['request']}]"
        if task["feedback"]:
            content += f" (revised after: {task['feedback']})"
        return {
            "sections": {
                section: Section(name=section, status="ok", content=content, source=source)
            }
        }

    run.__name__ = f"stub_{section}"
    return run


analyst = _worker("indoor", "stub sensor data")
researcher = _worker("guidance", "stub guidance")
outdoor = _worker("outdoor", "stub outdoor data")


async def judge(state: State) -> dict:
    """Approves when every planned section is present.

    A missing section is already declared in the report, and re-running it would
    only repeat the failure, so the stub does not reject for it.
    """
    scores = {}
    for name in state["plan"].sections:
        section = state.get("sections", {}).get(name)
        present = section is not None and section.status != "missing"
        scores[name] = {"completeness": 5 if present else 1}
    return {"verdict": Verdict(approved=True, scores=scores)}
