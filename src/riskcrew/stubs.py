"""Stand-in nodes with fixed output and no LLM or network calls.

They let the graph, its recovery paths and checkpointing be built and tested
before any real worker exists. Each one is replaced in a later phase.
"""

from __future__ import annotations

from riskcrew.state import SECTIONS, Plan, Report, Section, State, Verdict, WorkerTask


async def planner(state: State) -> dict:
    """First pass: every section. Re-plan: only the sections the judge failed."""
    verdict = state.get("verdict")
    if verdict is None:
        plan = Plan(request=state["request"], sections=list(SECTIONS), run=list(SECTIONS))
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


async def writer(state: State) -> dict:
    plan = state["plan"]
    parts, flags = [], []
    for name in plan.sections:
        section = state.get("sections", {}).get(name)
        if section is None or section.status == "missing":
            note = section.note if section else "not produced"
            flags.append(f"{name}: missing ({note})")
            parts.append(f"## {name}\n\nThis section could not be produced: {note}.")
        else:
            if section.status != "ok":
                flags.append(f"{name}: {section.status} ({section.note})")
            parts.append(f"## {name}\n\n{section.content}")
    return {"report": Report(text="\n\n".join(parts), sections=plan.sections, flags=flags)}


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
