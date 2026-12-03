"""Air quality rules, applied the same way to the true air (answer keys) and to sensor
readings (the fixed analyst).

Each rule turns a time series into issues: a room, a parameter, a level and the
episodes or days that make it. Thresholds come from config/thresholds.yaml.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel

from riskcrew.config import CONFIG_DIR

Level = Literal["high", "medium"]

# How long a reading must stay over a threshold to count, and the gap that still
# joins two stretches into one episode. A single high minute is not an episode.
MIN_MINUTES = {"co2_high": 15, "co2_elevated": 60, "rh_high": 15}
JOIN_GAP = timedelta(minutes=5)


class Threshold(BaseModel):
    value: float
    source: str


class Thresholds(BaseModel):
    co2_well_ventilated: Threshold
    co2_poor: Threshold
    pm25_daily: Threshold
    rh_high: Threshold


def load_thresholds(config_dir: Path = CONFIG_DIR) -> Thresholds:
    with open(config_dir / "thresholds.yaml") as f:
        raw = yaml.safe_load(f)
    return Thresholds(
        co2_well_ventilated=raw["co2_ppm"]["well_ventilated"],
        co2_poor=raw["co2_ppm"]["poor_ventilation"],
        pm25_daily=raw["pm25_ugm3"]["daily_mean"],
        rh_high=raw["rh_percent"]["high"],
    )


class Episode(BaseModel):
    start: datetime
    end: datetime
    minutes: int
    peak: float


class Issue(BaseModel):
    room: str
    param: str
    level: Level
    rule: str
    threshold: float
    episodes: list[Episode] = []
    days: list[date] = []
    values: list[float] = []  # daily means for daily rules


Series = list[tuple[datetime, float]]


def episodes_above(series: Series, threshold: float, min_minutes: int) -> list[Episode]:
    """Stretches of readings above `threshold` lasting at least `min_minutes`."""
    found: list[Episode] = []
    run: list[tuple[datetime, float]] = []

    def close() -> None:
        if not run:
            return
        minutes = int((run[-1][0] - run[0][0]).total_seconds() // 60) + 1
        if minutes >= min_minutes:
            found.append(
                Episode(
                    start=run[0][0], end=run[-1][0], minutes=minutes, peak=max(v for _, v in run)
                )
            )

    for t, v in series:
        if v > threshold:
            if run and t - run[-1][0] > JOIN_GAP:
                close()
                run = []
            run.append((t, v))
        elif run and t - run[-1][0] > JOIN_GAP:
            close()
            run = []
    close()
    return found


def daily_means(series: Series) -> dict[date, float]:
    by_day: dict[date, list[float]] = defaultdict(list)
    for t, v in series:
        by_day[t.date()].append(v)
    return {d: sum(v) / len(v) for d, v in sorted(by_day.items())}


def coverage_gaps(series: Series, begin: datetime, end: datetime, span: timedelta) -> list[tuple]:
    """Periods longer than an hour with no readings, as (start, end) pairs."""
    times = [begin - span, *[t for t, _ in series], end + span]
    return [
        (a + span, b - span)
        for a, b in zip(times, times[1:], strict=False)
        if b - a > timedelta(hours=1)
    ]


def find_issues(room: str, series: dict[str, Series], t: Thresholds) -> list[Issue]:
    """Every issue in one room's week. `series` is keyed by co2, pm25, rh, ..."""
    issues: list[Issue] = []
    co2 = series.get("co2", [])
    high = episodes_above(co2, t.co2_poor.value, MIN_MINUTES["co2_high"])
    if high:
        issues.append(
            Issue(
                room=room,
                param="co2",
                level="high",
                rule="co2_high",
                threshold=t.co2_poor.value,
                episodes=high,
            )
        )
    # Long stretches above 800 that never reach the high level.
    elevated = [
        e
        for e in episodes_above(co2, t.co2_well_ventilated.value, MIN_MINUTES["co2_elevated"])
        if e.peak <= t.co2_poor.value
    ]
    if elevated:
        issues.append(
            Issue(
                room=room,
                param="co2",
                level="medium",
                rule="co2_elevated",
                threshold=t.co2_well_ventilated.value,
                episodes=elevated,
            )
        )
    over = {d: m for d, m in daily_means(series.get("pm25", [])).items() if m > t.pm25_daily.value}
    if over:
        issues.append(
            Issue(
                room=room,
                param="pm25",
                level="medium",
                rule="pm25_daily",
                threshold=t.pm25_daily.value,
                days=list(over),
                values=[round(m, 1) for m in over.values()],
            )
        )
    humid = episodes_above(series.get("rh", []), t.rh_high.value, MIN_MINUTES["rh_high"])
    if humid:
        issues.append(
            Issue(
                room=room,
                param="rh",
                level="medium",
                rule="rh_high",
                threshold=t.rh_high.value,
                episodes=humid,
            )
        )
    return issues


# An NDIR CO2 sensor's automatic baseline correction assumes the room reaches fresh air
# (about 400 ppm) every day or so and takes the lowest reading it sees as that level. A
# room whose CO2 never falls below the "well ventilated" line on several days breaks the
# assumption, so the correction pulls its readings down and hides real CO2.
STUCK_FLOOR_DAYS = 3


def high_floor_days(
    series: Series, floor: float, begin: datetime, end: datetime
) -> dict[date, float]:
    """Days in [begin, end) whose lowest CO2 reading stays above `floor`."""
    lows: dict[date, float] = {}
    for t, v in series:
        if begin <= t < end:
            lows[t.date()] = min(v, lows.get(t.date(), v))
    return {d: low for d, low in sorted(lows.items()) if low > floor}


def known_figures(t: Thresholds) -> list[float]:
    """Figures an analyst may quote without evidence: the thresholds and rule lengths."""
    return [
        t.co2_well_ventilated.value,
        t.co2_poor.value,
        t.pm25_daily.value,
        t.rh_high.value,
        *MIN_MINUTES.values(),
        1,
        15,
        60,
    ]
