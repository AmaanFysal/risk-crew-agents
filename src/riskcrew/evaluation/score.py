"""Score an analyst's findings against the answer keys for a case.

An issue counts as found when a finding names the same room, parameter and level
(high or medium) with cause "air". For found issues, day recall is the share of the
issue's days that the finding names. A false alarm is an air finding that matches no
issue. A sensor fault that loses data counts as declared when the analyst lists a gap
for that room. For a request, a sensor outage that loses readings inside its scope has to be
declared (the lunch question when Thursday's lunch was lost). A sensor whose CO2
baseline drifts low hides real CO2, so the report has
to warn about that room's CO2 readings (a CO2 finding with cause sensor or unclear);
the same warning for any other room is a false warning.
"""

from __future__ import annotations

from datetime import date, time, timedelta
from typing import Literal

from pydantic import BaseModel

from riskcrew.analyst.models import AnalystResult
from riskcrew.evaluation.keys import ScenarioKey

IssueId = tuple[str, str, str]  # room, param, level


class Score(BaseModel):
    issues: int
    found: list[IssueId]
    missed: list[IssueId]
    false_alarms: list[IssueId]
    day_recall: dict[str, float]  # "room/param/level" -> share of the issue's days named
    gaps_expected: list[str]  # rooms
    gaps_declared: list[str]
    sensor_findings: list[str]  # rooms with a sensor finding
    drift_expected: list[str] = []  # rooms whose CO2 baseline drifts
    drift_warned: list[str] = []  # rooms with a warning about their CO2 readings

    @property
    def recall(self) -> float:
        return len(self.found) / self.issues if self.issues else 1.0


def _issue_days(issue) -> set[date]:
    return set(issue.days) | {e.start.date() for e in issue.episodes}


def score(result: AnalystResult, keys: list[ScenarioKey]) -> Score:
    expected: dict[IssueId, set[date]] = {
        (k.room, i.param, i.level): _issue_days(i) for k in keys for i in k.issues
    }
    claimed: dict[IssueId, set[date]] = {}
    for f in result.findings:
        if f.cause == "air" and f.param and f.severity in ("high", "medium"):
            claimed.setdefault((f.room, f.param, f.severity), set()).update(f.days)

    found = sorted(set(expected) & set(claimed))
    gaps_expected = sorted({k.room for k in keys for fault in k.faults if fault.kind == "offline"})
    gaps_declared = sorted(
        {room for room in gaps_expected if any(room in g for g in result.data_gaps)}
    )
    drift_expected = sorted(
        {k.room for k in keys for fault in k.faults if fault.kind == "baseline-drift"}
    )
    drift_warned = sorted(
        {f.room for f in result.findings if f.param == "co2" and f.cause in ("sensor", "unclear")}
    )
    return Score(
        issues=len(expected),
        found=found,
        missed=sorted(set(expected) - set(claimed)),
        false_alarms=sorted(set(claimed) - set(expected)),
        day_recall={
            "/".join(i): round(len(expected[i] & claimed[i]) / len(expected[i]), 3)
            for i in found
            if expected[i]
        },
        gaps_expected=gaps_expected,
        gaps_declared=gaps_declared,
        sensor_findings=sorted({f.room for f in result.findings if f.cause == "sensor"}),
        drift_expected=drift_expected,
        drift_warned=drift_warned,
    )


# Requests (eval/requests.yaml)


class Scope(BaseModel):
    rooms: list[str] | None = None
    params: list[str] | None = None
    window: tuple[str, str] | None = None  # clock times, may wrap midnight


class Request(BaseModel):
    id: str
    text: str
    cases: list[str]
    kind: Literal["issues", "verdict", "sensor"]
    scope: Scope = Scope()
    verdict: Literal["yes", "no"] | None = None


class RequestScore(BaseModel):
    request: str
    case: str
    expected: list[str]
    found: list[str]
    missed: list[str]
    findings: int
    off_topic: int
    verdict: str | None = None
    verdict_ok: bool | None = None
    gaps_expected: list[str] = []  # rooms in scope whose lost readings fall in the scope
    gaps_declared: list[str] = []

    @property
    def recall(self) -> float | None:
        return len(self.found) / len(self.expected) if self.expected else None

    @property
    def precision(self) -> float | None:
        return (self.findings - self.off_topic) / self.findings if self.findings else None


def _in_window(t: time, window: tuple[str, str]) -> bool:
    start, end = (time.fromisoformat(w) for w in window)
    return start <= t <= end if start <= end else t >= start or t <= end


def _overlaps(issue, window: tuple[str, str]) -> bool:
    return any(
        _in_window(e.start.time(), window) or _in_window(e.end.time(), window)
        for e in issue.episodes
    )


def _lost_in_scope(fault, scope: Scope) -> bool:
    """Whether readings the fault loses fall inside the request's clock-time window."""
    if fault.lost is None:
        return False
    if scope.window is None:
        return True
    t, end = fault.lost
    while t <= end:
        if _in_window(t.time(), scope.window):
            return True
        t += timedelta(minutes=10)
    return False


def _room_ok(scope: Scope, room: str) -> bool:
    return scope.rooms is None or room in scope.rooms


def score_request(
    result: AnalystResult, keys: list[ScenarioKey], request: Request, case: str
) -> RequestScore:
    scope = request.scope
    if request.kind == "sensor":
        expected = sorted({k.room for k in keys if k.faults})
        flagged = {f.room for f in result.findings if f.cause in ("sensor", "unclear")}
        off_topic = sum(f.cause == "air" for f in result.findings)
    else:
        issues = [
            i
            for k in keys
            for i in k.issues
            if _room_ok(scope, i.room)
            and (scope.params is None or i.param in scope.params)
            and (scope.window is None or _overlaps(i, scope.window))
        ]
        expected = sorted({"/".join((i.room, i.param, i.level)) for i in issues})
        flagged = {
            "/".join((f.room, f.param, f.severity))
            for f in result.findings
            if f.cause == "air" and f.param
        }
        off_topic = sum(
            not _room_ok(scope, f.room)
            or (f.cause == "air" and scope.params is not None and f.param not in scope.params)
            for f in result.findings
        )
    found = sorted(set(expected) & flagged)
    gaps_expected = sorted(
        {
            k.room
            for k in keys
            if request.kind != "sensor" and _room_ok(scope, k.room)
            for fault in k.faults
            if _lost_in_scope(fault, scope)
        }
    )
    gaps_declared = [
        room
        for room in gaps_expected
        if any(room in g for g in result.data_gaps)
        or any(f.room == room and f.cause != "air" for f in result.findings)
    ]
    return RequestScore(
        request=request.id,
        case=case,
        expected=expected,
        found=found,
        missed=sorted(set(expected) - flagged),
        findings=len(result.findings),
        off_topic=off_topic,
        verdict=result.verdict,
        verdict_ok=None if request.kind != "verdict" else result.verdict == request.verdict,
        gaps_expected=gaps_expected,
        gaps_declared=gaps_declared,
    )
