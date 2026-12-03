"""The fixed analyst: no LLM. Same steps for every room, every week.

For each room it reads a week of 1-minute readings and the device status, applies the
rules in riskcrew.rules, and turns each issue into a finding. Gaps in the data and a
sensor restart or reconnection are reported as sensor findings. This is the score the
agent must beat.
"""

from __future__ import annotations

from datetime import datetime, timedelta

from riskcrew.analyst.models import AnalystResult, Evidence, Finding
from riskcrew.clients.kaiterra import DeviceInfo, KaiterraClient
from riskcrew.rules import (
    MIN_MINUTES,
    STUCK_FLOOR_DAYS,
    Issue,
    Thresholds,
    coverage_gaps,
    find_issues,
    high_floor_days,
)

UNITS = {"co2": "ppm", "pm25": "µg/m³", "rh": "%"}
NAMES = {"co2": "CO2", "pm25": "PM2.5", "rh": "Humidity"}


def room_of(device: DeviceInfo) -> str:
    """The virtual sensor names devices "<room> (<scenario>)"."""
    return device.name.split(" (")[0]


def when(t: datetime) -> str:
    return t.strftime("%a %-d %b %H:%M")


class _Evidence:
    def __init__(self) -> None:
        self.items: list[Evidence] = []

    def add(self, tool: str, args: dict, result: dict) -> str:
        eid = f"ev_{len(self.items) + 1:02d}"
        self.items.append(Evidence(id=eid, tool=tool, args=args, result=result))
        return eid


def _issue_finding(issue: Issue, ev: _Evidence) -> Finding:
    name, unit = NAMES[issue.param], UNITS[issue.param]
    args = {"room": issue.room, "param": issue.param, "threshold": issue.threshold}
    if issue.rule == "pm25_daily":
        eid = ev.add(
            "daily_means_above",
            args,
            {"days": [d.isoformat() for d in issue.days], "means": issue.values},
        )
        means = ", ".join(f"{v:g}" for v in issue.values)
        claim = (
            f"{name} daily mean above {issue.threshold:g} {unit} on "
            f"{', '.join(d.strftime('%a %-d %b') for d in issue.days)} ({means} {unit})."
        )
        return Finding(
            room=issue.room, param=issue.param, claim=claim, evidence=[eid], cause="air",
            severity=issue.level, days=issue.days,
        )  # fmt: skip
    episodes = issue.episodes
    days = sorted({e.start.date() for e in episodes})
    minutes = sum(e.minutes for e in episodes)
    peak = max(e.peak for e in episodes)
    min_minutes = MIN_MINUTES[issue.rule]
    eid = ev.add(
        "find_exceedances",
        {**args, "min_minutes": min_minutes},
        {
            "episodes": [
                {
                    "start": e.start.isoformat(),
                    "end": e.end.isoformat(),
                    "minutes": e.minutes,
                    "peak": e.peak,
                }
                for e in episodes
            ],
            "count": len(episodes),
            "days": len(days),
            "total_minutes": minutes,
            "peak": peak,
        },
    )
    claim = (
        f"{name} above {issue.threshold:g} {unit} for {min_minutes} minutes or more "
        f"{len(episodes)} times on {len(days)} days ({minutes} minutes in all), "
        f"peaking at {peak:g} {unit}."
    )
    return Finding(
        room=issue.room, param=issue.param, claim=claim, evidence=[eid], cause="air",
        severity=issue.level, days=days,
    )  # fmt: skip


async def run_baseline(
    client: KaiterraClient,
    devices: list[DeviceInfo],
    begin: datetime,
    end: datetime,
    thresholds: Thresholds,
) -> AnalystResult:
    ev = _Evidence()
    findings: list[Finding] = []
    gaps: list[str] = []
    rooms: list[str] = []
    for device in devices:
        room = room_of(device)
        rooms.append(room)
        history = await client.history(device.id, begin, end)
        series = {name: [(p.ts, p.value) for p in s.points] for name, s in history.items()}

        co2 = series.get("co2", [])
        missing = coverage_gaps(co2, begin + timedelta(minutes=1), end, timedelta(minutes=1))
        hours = [round((b - a).total_seconds() / 3600, 1) for a, b in missing]
        eid = ev.add(
            "coverage",
            {"room": room, "param": "co2"},
            {
                "readings": len(co2),
                "expected": int((end - begin).total_seconds() // 60),
                "gaps": [
                    {"start": a.isoformat(), "end": b.isoformat(), "hours": h}
                    for (a, b), h in zip(missing, hours, strict=True)
                ],
            },
        )
        for (a, b), h in zip(missing, hours, strict=True):
            text = f"No readings from {room} between {when(a)} and {when(b)} ({h:g} hours)."
            gaps.append(text)
            findings.append(
                Finding(
                    room=room,
                    param=None,
                    claim=text,
                    evidence=[eid],
                    cause="sensor",
                    severity="info",
                    days=[a.date()],
                )
            )

        status = await client.device(device.id)
        restarted = status.handshake.ts
        sid = ev.add(
            "device_status",
            {"room": room},
            {
                "handshake": restarted.isoformat(),
                "modules": [m.model_dump() for m in status.handshake.modules],
            },
        )
        if begin < restarted < end:
            findings.append(
                Finding(
                    room=room,
                    param=None,
                    claim=(
                        f"The {room} sensor last connected at {when(restarted)} "
                        "(a restart or reconnection); readings just after it may be unsettled."
                    ),
                    evidence=[sid],
                    cause="sensor",
                    severity="info",
                    days=[restarted.date()],
                )
            )

        for issue in find_issues(room, series, thresholds):
            findings.append(_issue_finding(issue, ev))

        floor = thresholds.co2_well_ventilated.value
        high = high_floor_days(co2, floor, begin, end)
        if len(high) >= STUCK_FLOOR_DAYS:
            days = int((end - begin).total_seconds() // 86400)
            lowest = min(high.values())
            fid = ev.add(
                "daily_minimum",
                {"room": room, "param": "co2", "floor": floor},
                {
                    "days_checked": days,
                    "days_above": len(high),
                    "minimums": {d.isoformat(): round(v) for d, v in high.items()},
                },
            )
            findings.append(
                Finding(
                    room=room,
                    param="co2",
                    claim=(
                        f"CO2 readings may be biased low: CO2 stayed above {floor:g} ppm all day "
                        f"on {len(high)} of {days} days (lowest daily minimum {lowest:.0f} ppm), "
                        "so the room never reached the fresh air the sensor's automatic baseline "
                        "correction relies on. Real CO2 may be higher than reported."
                    ),
                    evidence=[fid],
                    cause="sensor",
                    severity="medium",
                    confidence="medium",
                    days=list(high),
                )
            )

    return AnalystResult(findings=findings, rooms_checked=rooms, data_gaps=gaps, evidence=ev.items)
