"""The agent analyst: Claude with tools, in a loop this module controls.

A manual loop rather than the SDK's tool runner, because the rules live here in code:
a tool-call budget, the evidence store, and the figure check on `submit`, which can
send the answer back once with the problems before failing findings are dropped.
"""

from __future__ import annotations

import json
import re
from datetime import datetime
from pathlib import Path
from typing import Any, Protocol

from pydantic import BaseModel, ValidationError

from riskcrew.analyst.models import AnalystResult, Finding
from riskcrew.analyst.tools import SUBMIT, TOOLS, AnalystTools, ToolError
from riskcrew.clients.errors import UpstreamRejected, UpstreamUnavailable
from riskcrew.figure_check import check_findings, check_text
from riskcrew.rules import Thresholds, known_figures

# Per million tokens: input, output. Haiku 5.5's rate for prompts up to 100K tokens;
# the loop keeps prompts well under that. Cache writes cost 1.25x input, reads 0.1x.
PRICES = {
    "claude-haiku-5-5": (0.10, 0.50),
    "claude-sonnet-5-5": (2.0, 10.0),
    "claude-opus-5-5": (4.0, 20.0),
}


class LLM(Protocol):
    """The part of AsyncAnthropic the loop uses; tests pass a scripted fake."""

    messages: Any


class AgentStats(BaseModel):
    model: str
    turns: int = 0
    tool_calls: int = 0
    tool_errors: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    cache_write_tokens: int = 0
    cache_read_tokens: int = 0
    resubmits: int = 0
    figure_problems: list[str] = []
    dropped_findings: int = 0

    @property
    def cost_usd(self) -> float:
        i, o = PRICES.get(self.model, (0.0, 0.0))
        tokens = self.input_tokens + 1.25 * self.cache_write_tokens + 0.1 * self.cache_read_tokens
        return round((tokens * i + self.output_tokens * o) / 1e6, 5)

    def add(self, usage: Any) -> None:
        self.input_tokens += usage.input_tokens or 0
        self.output_tokens += usage.output_tokens or 0
        self.cache_write_tokens += getattr(usage, "cache_creation_input_tokens", 0) or 0
        self.cache_read_tokens += getattr(usage, "cache_read_input_tokens", 0) or 0


PROMPT = Path(__file__).with_name("system_prompt.md")


def system_prompt(rooms: str, begin: datetime, end: datetime, t: Thresholds, budget: int) -> str:
    return PROMPT.read_text().format(
        rooms=rooms,
        begin=f"{begin:%a %-d %b %Y}",
        end=f"{end:%a %-d %b %Y}",
        co2_poor=f"{t.co2_poor.value:g}",
        co2_poor_source=t.co2_poor.source,
        co2_ok=f"{t.co2_well_ventilated.value:g}",
        co2_ok_source=t.co2_well_ventilated.source,
        pm25=f"{t.pm25_daily.value:g}",
        pm25_source=t.pm25_daily.source,
        rh=f"{t.rh_high.value:g}",
        budget=budget,
    )


def _answer_and_verdict(answer: str, verdict: str | None) -> tuple[str, str | None]:
    """The model sometimes writes the next tool argument into the answer's text, as in
    '... cannot be judged.</answer>\n<parameter name="verdict">no'. Keep the answer, and
    the verdict if the field itself was left empty."""
    text, sep, rest = answer.partition("</answer>")
    if not sep:
        return answer, verdict
    leaked = re.search(r'name="verdict">\s*(yes|no|unknown)', rest)
    return text.strip(), verdict or (leaked.group(1) if leaked else None)


def _finding(raw: dict) -> Finding:
    # Tools label days "2026-11-05 Thu"; keep the date. Models sometimes describe the
    # evidence ("ev_04: find_exceedances ..."); keep the ids.
    evidence = [m for e in raw.get("evidence", []) for m in re.findall(r"ev_\d+", e)]
    days = [d[:10] for d in raw.get("days", [])]
    return Finding.model_validate({**raw, "days": days, "evidence": evidence})


async def run_agent(
    llm: LLM,
    tools: AnalystTools,
    request: str,
    thresholds: Thresholds,
    model: str = "claude-haiku-5-5",
    effort: str = "medium",
    budget: int = 20,
    max_turns: int = 40,
) -> tuple[AnalystResult, AgentStats]:
    stats = AgentStats(model=model)
    rooms = ", ".join(sorted(tools.devices))
    system = system_prompt(rooms, tools.begin, tools.end, thresholds, budget)
    messages: list[dict] = [{"role": "user", "content": request}]
    known = known_figures(thresholds)
    submitted: dict | None = None
    final_problems: dict[int, list[str]] = {}
    stopped = "done"
    nudged = False

    while stats.turns < max_turns:
        stats.turns += 1
        response = await llm.messages.create(
            model=model,
            max_tokens=16000,
            system=system,
            tools=[*TOOLS, SUBMIT],
            messages=messages,
            output_config={"effort": effort},
            cache_control={"type": "ephemeral"},
        )
        stats.add(response.usage)
        if response.stop_reason == "refusal":
            stopped = "error"
            break
        # Passed back unchanged, thinking blocks included.
        messages.append({"role": "assistant", "content": response.content})
        calls = [b for b in response.content if b.type == "tool_use"]
        if not calls:
            if nudged:
                stopped = "error"
                break
            nudged = True
            messages.append({"role": "user", "content": "Call submit now with your answer."})
            continue

        results = []
        done = False
        for call in calls:
            if call.name == "submit":
                try:
                    findings = [_finding(f) for f in call.input["findings"]]
                except ValidationError as e:
                    results.append(
                        {
                            "type": "tool_result",
                            "tool_use_id": call.id,
                            "is_error": True,
                            "content": f"Invalid findings: {e}",
                        }
                    )
                    continue
                problems = check_findings(findings, tools.evidence, known)
                answer_problems = check_text(call.input["answer"], tools.evidence, known)
                if answer_problems:
                    problems[-1] = answer_problems
                stats.figure_problems += [f"{i}: {x}" for i, ps in problems.items() for x in ps]
                if problems and stats.resubmits == 0:
                    stats.resubmits += 1
                    text = "\n".join(
                        f"{'answer' if i == -1 else f'finding {i}'}: {'; '.join(p)}"
                        for i, p in problems.items()
                    )
                    results.append(
                        {
                            "type": "tool_result",
                            "tool_use_id": call.id,
                            "is_error": True,
                            "content": "Some figures are not in the cited evidence. "
                            f"Fix or remove them and submit again.\n{text}",
                        }
                    )
                    continue
                submitted, final_problems, done = call.input, problems, True
                results.append(
                    {"type": "tool_result", "tool_use_id": call.id, "content": "Submitted."}
                )
                continue
            if stats.tool_calls >= budget:
                results.append(
                    {
                        "type": "tool_result",
                        "tool_use_id": call.id,
                        "is_error": True,
                        "content": "Tool budget used up. Call submit now with what you have.",
                    }
                )
                stopped = "budget"
                continue
            stats.tool_calls += 1
            try:
                out = await tools.call(call.name, dict(call.input))
                results.append(
                    {"type": "tool_result", "tool_use_id": call.id, "content": json.dumps(out)}
                )
            except (ToolError, TypeError, UpstreamRejected) as e:
                stats.tool_errors += 1
                results.append(
                    {
                        "type": "tool_result",
                        "tool_use_id": call.id,
                        "is_error": True,
                        "content": str(e),
                    }
                )
            except UpstreamUnavailable as e:
                stats.tool_errors += 1
                results.append(
                    {
                        "type": "tool_result",
                        "tool_use_id": call.id,
                        "is_error": True,
                        "content": (
                            f"Data source unavailable: {e}. Declare what this leaves unknown."
                        ),
                    }
                )
        messages.append({"role": "user", "content": results})
        if done:
            break
    else:
        stopped = "budget"

    if submitted is None:
        return AnalystResult(
            findings=[],
            rooms_checked=sorted(tools.devices),
            evidence=tools.evidence,
            stopped_reason="error" if stopped == "done" else stopped,
        ), stats

    findings = [_finding(f) for f in submitted["findings"]]
    stats.dropped_findings = len([i for i in final_problems if i >= 0])
    kept = [f for i, f in enumerate(findings) if i not in final_problems]
    answer, verdict = _answer_and_verdict(submitted["answer"], submitted["verdict"])
    if -1 in final_problems:  # an answer with unbacked figures is not shown
        answer = "The answer had figures that could not be checked; see the findings below."
    result = AnalystResult(
        findings=kept,
        rooms_checked=sorted(tools.devices),
        data_gaps=submitted["data_gaps"],
        evidence=tools.evidence,
        verdict=verdict,
        answer=answer,
        stopped_reason="done" if stopped != "budget" else "budget",
    )
    return result, stats
