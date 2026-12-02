"""Graph state and the models that pass between nodes.

Each report section is stored under its own key so the planner can re-run one
section without touching the others.
"""

from __future__ import annotations

import operator
from datetime import UTC, datetime
from typing import Annotated, Any, Literal, NotRequired, TypedDict

from pydantic import BaseModel, Field

SectionName = Literal["indoor", "guidance", "outdoor"]
SECTIONS: tuple[SectionName, ...] = ("indoor", "guidance", "outdoor")

SectionStatus = Literal["ok", "retried", "fallback", "cached", "low_confidence", "missing"]


class Section(BaseModel):
    name: SectionName
    status: SectionStatus
    content: str = ""
    source: str = Field(default="", description="Where the content came from")
    note: str = Field(default="", description="Why the section is not plain ok, if it is not")
    data: dict[str, Any] = Field(
        default_factory=dict, description="Structured result behind the text"
    )


# The care home week the scenarios cover; the default period for a report.
DEFAULT_BEGIN = datetime(2026, 11, 2, tzinfo=UTC)
DEFAULT_END = datetime(2026, 11, 9, tzinfo=UTC)


class Plan(BaseModel):
    request: str
    begin: datetime = DEFAULT_BEGIN
    end: datetime = DEFAULT_END
    sections: list[SectionName] = Field(description="Sections the report needs")
    run: list[SectionName] = Field(description="Sections to (re)build on this pass")
    feedback: dict[str, str] = Field(
        default_factory=dict, description="Judge feedback per section, on a re-plan"
    )
    kind: Literal["full_report", "question"] = "full_report"
    rooms: list[str] = Field(default_factory=list, description="Rooms in focus; empty for all")
    params: list[str] = Field(
        default_factory=list, description="Parameters in focus; empty for all"
    )
    guidance_questions: list[str] = Field(default_factory=list)
    cost_usd: float = 0.0


class Verdict(BaseModel):
    approved: bool
    scores: dict[str, dict[str, int]] = Field(
        default_factory=dict, description="Section -> criterion -> score 1 to 5"
    )
    failed: list[SectionName] = Field(default_factory=list)
    feedback: dict[str, str] = Field(default_factory=dict)
    cost_usd: float = 0.0


class Report(BaseModel):
    text: str
    sections: list[SectionName]
    flags: list[str] = Field(default_factory=list, description="Declared gaps and fallbacks")
    cost_usd: float = 0.0


class Event(BaseModel):
    """One line of the run log: what happened at which node."""

    node: str
    kind: Literal["start", "done", "retry", "failed", "fallback", "replan", "released"]
    detail: str = ""


class WorkerTask(TypedDict):
    """What the planner sends to one worker."""

    section: SectionName
    request: str
    begin: datetime
    end: datetime
    feedback: str
    kind: NotRequired[str]
    guidance_questions: NotRequired[list[str]]


def merge_sections(old: dict[str, Section], new: dict[str, Section]) -> dict[str, Section]:
    return {**old, **new}


class State(TypedDict, total=False):
    request: str
    begin: datetime
    end: datetime
    plan: Plan
    sections: Annotated[dict[str, Section], merge_sections]
    report: Report
    verdict: Verdict
    rejections: int
    open_issues: list[str]
    events: Annotated[list[Event], operator.add]
