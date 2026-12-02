"""Score an analyst's findings against the answer keys for a case.

An issue counts as found when a finding names the same room, parameter and level
(high or medium) with cause "air". For found issues, day recall is the share of the
issue's days that the finding names. A false alarm is an air finding that matches no
issue. A sensor fault that loses data counts as declared when the analyst lists a gap
for that room.
"""

from __future__ import annotations

from datetime import date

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
    )
