"""The simple writer: no LLM. It puts the sections together and declares every gap.

Each worker already writes its own section text, with figures from its evidence, so the
writer adds no figures of its own. An LLM writer replaces this in phase 5.
"""

from __future__ import annotations

from datetime import timedelta

from riskcrew.state import Report, State

TITLES = {
    "indoor": "Indoor air by room",
    "guidance": "Guidance",
    "outdoor": "Outdoor air and weather",
}


async def writer(state: State) -> dict:
    plan = state["plan"]
    last_day = plan.end - timedelta(days=1)
    parts = [f"# Indoor air quality report, {plan.begin:%a %-d %b} to {last_day:%a %-d %b %Y}"]
    flags = []
    for name in plan.sections:
        title = TITLES.get(name, name)
        section = state.get("sections", {}).get(name)
        if section is None or section.status == "missing":
            note = section.note if section else "not produced"
            flags.append(f"{name}: missing ({note})")
            parts.append(f"## {title}\n\nThis section could not be produced: {note}.")
        else:
            if section.status != "ok":
                flags.append(f"{name}: {section.status} ({section.note})")
            parts.append(f"## {title}\n\n{section.content}")
    return {"report": Report(text="\n\n".join(parts), sections=plan.sections, flags=flags)}
