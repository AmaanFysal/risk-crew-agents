"""What any analyst returns: findings that cite the evidence they rest on."""

from __future__ import annotations

from datetime import date
from typing import Any, Literal

from pydantic import BaseModel, Field

Param = Literal["co2", "pm25", "pm10", "pm1", "tvoc", "temp", "rh"]


class Evidence(BaseModel):
    """One computed result (a tool call, for the agent). Figures in findings must come from here."""

    id: str
    tool: str
    args: dict[str, Any] = Field(default_factory=dict)
    result: dict[str, Any] = Field(default_factory=dict)


class Finding(BaseModel):
    room: str
    param: Param | None = Field(description="None for findings about the sensor as a whole")
    claim: str = Field(description="One sentence; any figure must appear in the cited evidence")
    evidence: list[str] = Field(description="Evidence ids the claim rests on")
    cause: Literal["air", "sensor", "unclear"]
    severity: Literal["high", "medium", "low", "info"]
    confidence: Literal["high", "medium", "low"] = "high"
    days: list[date] = Field(default_factory=list, description="Days the finding applies to")


class AnalystResult(BaseModel):
    findings: list[Finding]
    rooms_checked: list[str]
    data_gaps: list[str] = Field(default_factory=list, description="Declared, not hidden")
    evidence: list[Evidence] = Field(default_factory=list)
    answer: str = Field(default="", description="A short direct answer to the request")
    verdict: Literal["yes", "no", "unknown"] | None = Field(
        default=None, description="For yes-or-no requests; None when the analyst gives none"
    )
    stopped_reason: Literal["done", "budget", "error"] = "done"
