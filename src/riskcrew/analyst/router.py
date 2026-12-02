"""Decide who answers a request: the fixed analyst writes the full weekly report, the
agent answers questions (phase 4 result: the agent wins on focused questions and runs
out of tool calls on the full report).

One cheap structured call. In phase 5 the planner makes this decision and this call
goes away.
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel

from riskcrew.analyst.agent import PRICES

PROMPT = """A care home manager sent this request about the home's indoor air quality sensors.

Request: {request}

Is it asking for the full weekly report on every room ("full_report"), or a narrower \
question about particular rooms, times, parameters, the sensors, or a decision \
("question")? A request for an overall assessment of the home with recommended actions \
is a full report."""


class Route(BaseModel):
    kind: Literal["full_report", "question"]
    reason: str


async def route_request(
    llm: Any, request: str, model: str = "claude-haiku-5-5"
) -> tuple[Route, float]:
    """The route and its cost in US dollars."""
    response = await llm.messages.parse(
        model=model,
        max_tokens=2000,
        messages=[{"role": "user", "content": PROMPT.format(request=request)}],
        output_format=Route,
        output_config={"effort": "low"},
    )
    i, o = PRICES.get(model, (0.0, 0.0))
    cost = (response.usage.input_tokens * i + response.usage.output_tokens * o) / 1e6
    return response.parsed_output, round(cost, 6)
