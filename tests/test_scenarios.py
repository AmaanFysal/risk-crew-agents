"""The care home week scenarios in data/scenarios.

They run on the virtual Kaiterra sensor (github.com/AmaanFysal/virtual-kaiterra-sensor):
    pnpm -s vks serve --key demo --scenario <path to a file here> ...

The structure tests always run. The planted-problem tests generate the week with the
simulator, so they run only when VKS_DIR points at a checkout of it.
"""

import csv
import json
import os
import subprocess
from collections import defaultdict
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

SCENARIOS = Path(__file__).resolve().parents[1] / "data" / "scenarios"
HEALTHY = ["care-week-lounge", "care-week-room1", "care-week-room2", "care-week-ensuite1"]
FAULTS = {
    "care-week-room2-offline": "care-week-room2",
    "care-week-lounge-module-swap": "care-week-lounge",
    "care-week-room1-outliers": "care-week-room1",
    "care-week-lounge-offline-lunch": "care-week-lounge",
}
# A room of its own whose sensor misleads: CO2 baseline correction pulls readings low.
DRIFT = "care-week-room3-drift"
WEEK_START = datetime(2026, 11, 2, tzinfo=UTC)


def load(name: str) -> dict:
    return json.loads((SCENARIOS / f"{name}.json").read_text())


def test_the_scenarios_are_present():
    assert sorted(p.stem for p in SCENARIOS.glob("*.json")) == sorted([*HEALTHY, *FAULTS, DRIFT])


@pytest.mark.parametrize("name", [*HEALTHY, *FAULTS, DRIFT])
def test_each_scenario_covers_the_week(name):
    s = load(name)
    assert s["id"] == name
    assert s["start"] == "2026-11-02T00:00:00Z"
    assert s["durationMinutes"] == 7 * 24 * 60


@pytest.mark.parametrize(("faulty", "healthy"), FAULTS.items())
def test_fault_version_changes_only_the_device(faulty, healthy):
    f, h = load(faulty), load(healthy)
    assert "device" in f and "device" not in h
    strip = {"id", "description", "device"}
    assert {k: v for k, v in f.items() if k not in strip} == {
        k: v for k, v in h.items() if k not in strip
    }


# Planted problems, checked on the simulator's output.

VKS_DIR = os.environ.get("VKS_DIR")
needs_simulator = pytest.mark.skipif(
    not VKS_DIR, reason="set VKS_DIR to a virtual-kaiterra-sensor checkout"
)


def vks(*args: str) -> None:
    subprocess.run(["pnpm", "-s", "--dir", VKS_DIR, "vks", *args], check=True, capture_output=True)


@pytest.fixture(scope="module")
def air(tmp_path_factory):
    """True air per minute for each healthy scenario: name -> [(time, values)]."""
    out = tmp_path_factory.mktemp("air")
    result = {}
    for name in HEALTHY:
        path = out / f"{name}.csv"
        vks(
            "generate",
            "--scenario",
            str(SCENARIOS / f"{name}.json"),
            "--seed",
            "test",
            "--out",
            str(path),
        )
        with open(path) as f:
            rows = csv.DictReader(line for line in f if not line.startswith("#"))
            result[name] = [
                (
                    datetime.fromisoformat(r["timestamp"].replace("Z", "+00:00")),
                    {k: float(v) for k, v in r.items() if k != "timestamp" and v},
                )
                for r in rows
            ]
    return result


@pytest.fixture(scope="module")
def readings(tmp_path_factory):
    """Sensor readings with the simulator's side channel for each fault scenario."""
    out = tmp_path_factory.mktemp("readings")
    result = {}
    for name in FAULTS:
        path = out / f"{name}.jsonl"
        vks(
            "convert",
            "--scenario",
            str(SCENARIOS / f"{name}.json"),
            "--format",
            "readings",
            "--out",
            str(path),
        )
        result[name] = [json.loads(line) for line in path.read_text().splitlines()]
    return result


def between(rows, start: timedelta, end: timedelta):
    return [a for t, a in rows if WEEK_START + start <= t < WEEK_START + end]


@needs_simulator
def test_lounge_co2_passes_1500_at_every_lunch_and_only_then(air):
    rows = air["care-week-lounge"]
    lunch = [
        (timedelta(days=d, hours=11, minutes=50), timedelta(days=d, hours=14, minutes=30))
        for d in range(7)
    ]
    for start, end in lunch:
        assert sum(a["co2"] > 1500 for a in between(rows, start, end)) >= 10
    in_lunch = lambda t: any(WEEK_START + s <= t < WEEK_START + e for s, e in lunch)  # noqa: E731
    assert max(a["co2"] for t, a in rows if not in_lunch(t)) < 1500
    peak_time, peak = max(rows, key=lambda r: r[1]["pm25"])
    assert peak["pm25"] > 100
    assert peak_time.date().isoformat() == "2026-11-05"  # Thursday's fry-up


@needs_simulator
def test_room1_co2_above_1000_for_3_hours_every_night(air):
    for n in range(6):
        night = between(
            air["care-week-room1"],
            timedelta(days=n, hours=21, minutes=30),
            timedelta(days=n + 1, hours=7),
        )
        assert sum(a["co2"] > 1000 for a in night) >= 180


@needs_simulator
def test_room2_has_no_problem(air):
    rows = air["care-week-room2"]
    assert max(a["co2"] for _, a in rows) < 1000
    by_day = defaultdict(list)
    for t, a in rows:
        by_day[t.date()].append(a["pm25"])
    assert all(sum(v) / len(v) < 15 for v in by_day.values())


@needs_simulator
def test_ensuite_humidity_after_every_shower(air):
    rows = air["care-week-ensuite1"]
    for d in range(7):
        shower = between(
            rows, timedelta(days=d, hours=7, minutes=15), timedelta(days=d, hours=7, minutes=40)
        )
        assert max(a["rh"] for a in shower) > 70
        later = between(
            rows, timedelta(days=d, hours=9, minutes=27), timedelta(days=d, hours=9, minutes=28)
        )
        assert later[0]["rh"] < 60


@needs_simulator
def test_offline_room_loses_most_of_the_outage(readings):
    co2 = sorted(
        datetime.fromisoformat(r["ts"].replace("Z", "+00:00"))
        for r in readings["care-week-room2-offline"]
        if r["param"] == "co2"
    )
    assert max(b - a for a, b in zip(co2, co2[1:], strict=False)) >= timedelta(hours=18)
    backfilled = [r for r in readings["care-week-room2-offline"] if "backfilled" in r["flags"]]
    assert backfilled


@needs_simulator
def test_module_swap_gives_warm_up_readings(readings):
    assert any("warm-up" in r["flags"] for r in readings["care-week-lounge-module-swap"])


@needs_simulator
def test_outliers_leave_the_envelope(readings):
    out = [
        r
        for r in readings["care-week-room1-outliers"]
        if "outlier" in r["flags"] and abs(r["value"] - r["reference"]) > r["envelope"]
    ]
    assert len(out) >= 5


@needs_simulator
def test_lounge_offline_over_thursday_lunch(readings):
    co2 = {
        datetime.fromisoformat(r["ts"].replace("Z", "+00:00"))
        for r in readings["care-week-lounge-offline-lunch"]
        if r["param"] == "co2"
    }
    lunch = [WEEK_START + timedelta(days=3, hours=11, minutes=50 + m) for m in range(150)]
    assert not any(t in co2 for t in lunch)


@needs_simulator
def test_drift_hides_part_of_a_real_problem(tmp_path):
    path = tmp_path / "drift.jsonl"
    vks(
        "convert",
        "--scenario",
        str(SCENARIOS / f"{DRIFT}.json"),
        "--format",
        "readings",
        "--out",
        str(path),
    )
    co2 = [json.loads(line) for line in path.read_text().splitlines()]
    co2 = [r for r in co2 if r["param"] == "co2"]
    sunday = [r for r in co2 if r["ts"].startswith("2026-11-08")]
    assert min(r["truth"] for r in co2 if r["ts"] > "2026-11-03") > 1000  # never airs out
    assert (
        sum(r["value"] for r in sunday) / len(sunday)
        < sum(r["truth"] for r in sunday) / len(sunday) - 150
    )
    assert sum(r["truth"] > 1500 for r in co2) > 2 * sum(r["value"] > 1500 for r in co2)
