"""The guidance researcher: asks GuideSearch the plan's questions and collects cited answers.

No agent of its own: GuideSearch already retrieves and writes a cited answer, and the
researcher runs in parallel with the analyst, so it works from the plan's questions, not
from the findings. A question the guidance does not cover is reported as not found.
"""

from __future__ import annotations

from pydantic import BaseModel

from riskcrew.analyst.agent import PRICES
from riskcrew.clients.guidesearch import GuidanceAnswer, GuideSearchClient
from riskcrew.state import Section


class GuidanceItem(BaseModel):
    ref: str  # G1, G2, ... for the writer to cite
    question: str
    found: bool
    answer: str
    sources: list[dict]


def _cost(a: GuidanceAnswer) -> float:
    i, o = PRICES.get(a.model, (0.0, 0.0))
    return (a.tokens.input * i + a.tokens.output * o) / 1e6


def format_guidance(items: list[GuidanceItem]) -> str:
    lines = []
    for it in items:
        lines.append(f"**[{it.ref}] {it.question}**")
        if it.found:
            lines.append(it.answer)
            for s in it.sources:
                lines.append(
                    f"- [{s['number']}] {s['publisher']}, {s['title']}: {s['section']} ({s['url']})"
                )
        else:
            lines.append("Not covered by the indexed guidance (HSE, UKHSA, CQC).")
        lines.append("")
    return "\n".join(lines).strip()


async def research(client: GuideSearchClient, questions: list[str]) -> Section:
    items, cost = [], 0.0
    for n, q in enumerate(questions, 1):
        a = await client.ask(q)
        cost += _cost(a)
        items.append(
            GuidanceItem(
                ref=f"G{n}",
                question=q,
                found=a.found,
                answer=a.answer,
                sources=[
                    s.model_dump(include={"number", "title", "section", "publisher", "url"})
                    for s in a.sources
                ],
            )
        )
    missing = [i.ref for i in items if not i.found]
    note = f"not covered by the guidance: {', '.join(missing)}" if missing else ""
    return Section(
        name="guidance",
        status="ok",
        note=note,
        content=format_guidance(items),
        source="GuideSearch",
        data={"items": [i.model_dump() for i in items], "cost_usd": round(cost, 5)},
    )
