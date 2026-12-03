"""Rules, the fixed analyst, the figure check and scoring, on small built series."""

from datetime import UTC, date, datetime, timedelta

from riskcrew.analyst.baseline import run_baseline
from riskcrew.analyst.models import AnalystResult, Evidence, Finding
from riskcrew.clients.kaiterra import DeviceInfo, DeviceStatus, Point, Series
from riskcrew.evaluation.keys import ScenarioKey, SensorFault, sensor_faults
from riskcrew.evaluation.score import Request, Scope, score, score_request
from riskcrew.figure_check import check_finding, figures
from riskcrew.rules import (
    Episode,
    Issue,
    coverage_gaps,
    daily_means,
    episodes_above,
    find_issues,
    high_floor_days,
    load_thresholds,
)

T0 = datetime(2026, 11, 2, tzinfo=UTC)
THRESHOLDS = load_thresholds()


def minutes(values: list[float], start: datetime = T0) -> list[tuple[datetime, float]]:
    return [(start + timedelta(minutes=i), v) for i, v in enumerate(values)]


# Rules


def test_episode_needs_the_minimum_length_and_joins_short_dips():
    series = minutes([500] * 5 + [1600] * 10 + [1400] * 3 + [1600] * 10 + [500] * 5)
    [ep] = episodes_above(series, 1500, 15)
    assert ep.minutes == 23  # the 3-minute dip is within the join gap
    assert ep.peak == 1600
    assert episodes_above(minutes([1600] * 14), 1500, 15) == []


def test_a_single_spike_is_not_an_episode():
    assert episodes_above(minutes([500] * 30 + [5000] + [500] * 30), 1500, 15) == []


def test_daily_means_and_coverage_gaps():
    series = minutes([10.0] * 1440 + [20.0] * 1440)
    assert daily_means(series) == {date(2026, 11, 2): 10.0, date(2026, 11, 3): 20.0}
    gappy = minutes([1.0] * 60) + minutes([1.0] * 60, T0 + timedelta(hours=5))
    [(a, b)] = coverage_gaps(gappy, T0, T0 + timedelta(hours=6), timedelta(minutes=1))
    assert (a, b) == (T0 + timedelta(minutes=60), T0 + timedelta(hours=5) - timedelta(minutes=1))


def test_find_issues_levels():
    co2 = minutes([1600] * 20 + [500] * 60 + [900] * 90)
    issues = {i.rule: i for i in find_issues("Lounge", {"co2": co2}, THRESHOLDS)}
    assert issues["co2_high"].level == "high"
    assert issues["co2_elevated"].level == "medium"
    assert len(issues["co2_elevated"].episodes) == 1  # the 900 stretch, not the 1600 one


# Figure check


def test_figures_skip_dates_times_and_parameter_names():
    text = "CO2 above 1500 ppm on Thu 5 Nov at 12:30 for 45 minutes; PM2.5 at 31.1 µg/m³."
    assert figures(text) == ["1500", "45", "31.1"]


def test_figure_check():
    ev = {
        "ev_01": Evidence(
            id="ev_01", tool="t", args={"threshold": 1500}, result={"peak": 1942.4, "n": [3]}
        )
    }
    ok = Finding(
        room="L",
        param="co2",
        claim="Above 1500 ppm 3 times, peak 1942 ppm.",
        evidence=["ev_01"],
        cause="air",
        severity="high",
    )
    assert check_finding(ok, ev) == []
    bad = ok.model_copy(update={"claim": "Above 1500 ppm 4 times, peak 2100 ppm."})
    assert check_finding(bad, ev) == [
        "figure 4 is not in the cited evidence",
        "figure 2100 is not in the cited evidence",
    ]
    unknown = ok.model_copy(update={"evidence": ["ev_09"]})
    assert "cites unknown evidence ev_09" in check_finding(unknown, ev)


# Fixed analyst


class FakeKaiterra:
    def __init__(
        self, rooms: dict[str, dict[str, list[tuple[datetime, float]]]], handshake: datetime
    ):
        self.rooms = rooms
        self.handshake = handshake

    async def history(self, device_id, begin, end, group_by=None):
        return {
            name: Series(param=name, units="", span=60, points=[Point(ts=t, value=v) for t, v in s])
            for name, s in self.rooms[device_id].items()
        }

    async def device(self, device_id):
        return DeviceStatus.model_validate(
            {
                "id": device_id,
                "name": device_id,
                "model": "SE-200",
                "firmware_version": "x",
                "handshake": {"ts": self.handshake.isoformat(), "modules": []},
            }
        )


async def test_baseline_finds_issues_gaps_and_restarts_with_checked_figures():
    end = T0 + timedelta(days=1)
    lounge = minutes([500] * 700 + [1700] * 40 + [500] * 700)
    room2 = minutes([500] * 300) + minutes([500] * 600, T0 + timedelta(hours=12))
    client = FakeKaiterra(
        {"lounge": {"co2": lounge}, "room2": {"co2": room2}}, T0 + timedelta(hours=13)
    )
    devices = [DeviceInfo(id="lounge", name="Lounge (x)"), DeviceInfo(id="room2", name="Room2 (y)")]

    result = await run_baseline(client, devices, T0, end, THRESHOLDS)

    air = [f for f in result.findings if f.cause == "air"]
    assert [(f.room, f.param, f.severity) for f in air] == [("Lounge", "co2", "high")]
    assert "40 minutes in all" in air[0].claim and "1700" in air[0].claim
    assert any("Room2" in g for g in result.data_gaps)
    assert sum(f.cause == "sensor" for f in result.findings) >= 2  # Room 2 gap, restarts
    by_id = {e.id: e for e in result.evidence}
    assert all(check_finding(f, by_id) == [] for f in result.findings)


def _floor_week(low: float, days: int = 4) -> list[tuple[datetime, float]]:
    """`days` days of CO2 swinging from `low` to 1300 ppm, plus the next midnight."""
    day = [low] * 360 + [1300] * 1080
    return minutes(day * days + [low])


def test_high_floor_days_ignore_readings_outside_the_period():
    stuck = _floor_week(1000, days=3)
    end = T0 + timedelta(days=3)
    assert list(high_floor_days(stuck, 800, T0, end).values()) == [1000, 1000, 1000]
    assert high_floor_days(_floor_week(400, days=3), 800, T0, end) == {}


async def test_baseline_warns_when_a_room_never_airs_out():
    end = T0 + timedelta(days=4)
    client = FakeKaiterra(
        {"room3": {"co2": _floor_week(950)}, "room1": {"co2": _floor_week(400)}}, T0
    )
    devices = [DeviceInfo(id="room3", name="Room3 (x)"), DeviceInfo(id="room1", name="Room1 (y)")]

    result = await run_baseline(client, devices, T0, end, THRESHOLDS)

    warnings = [f for f in result.findings if f.param == "co2" and f.cause == "sensor"]
    assert [f.room for f in warnings] == ["Room3"]
    assert "on 4 of 4 days" in warnings[0].claim and "950 ppm" in warnings[0].claim
    by_id = {e.id: e for e in result.evidence}
    assert check_finding(warnings[0], by_id, [800]) == []


async def test_two_high_days_are_not_enough_to_warn():
    end = T0 + timedelta(days=4)
    co2 = _floor_week(950, days=2) + minutes(
        ([400] * 360 + [1300] * 1080) * 2, T0 + timedelta(days=2)
    )
    client = FakeKaiterra({"room3": {"co2": co2}}, T0)
    result = await run_baseline(
        client, [DeviceInfo(id="room3", name="Room3 (x)")], T0, end, THRESHOLDS
    )
    assert not [f for f in result.findings if f.param == "co2" and f.cause == "sensor"]


# Scoring


def test_score_drift_warnings():
    drift = ScenarioKey(
        scenario="d", room="Room3", issues=[], faults=[SensorFault(kind="baseline-drift")]
    )
    clean = ScenarioKey(scenario="c", room="Room1", issues=[], faults=[])

    def warning(room):
        return Finding(
            room=room, param="co2", claim="", evidence=[], cause="sensor", severity="medium"
        )

    s = score(
        AnalystResult(findings=[warning("Room3"), warning("Room1")], rooms_checked=[]),
        [drift, clean],
    )
    assert s.drift_expected == ["Room3"]
    assert s.drift_warned == ["Room1", "Room3"]
    assert score(AnalystResult(findings=[], rooms_checked=[]), [drift]).drift_warned == []


def test_score_counts_found_missed_false_alarms_and_gaps():
    key = ScenarioKey(
        scenario="s",
        room="Lounge",
        issues=[
            Issue(
                room="Lounge",
                param="co2",
                level="high",
                rule="co2_high",
                threshold=1500,
                days=[date(2026, 11, 2), date(2026, 11, 3)],
            ),
            Issue(
                room="Lounge",
                param="pm25",
                level="medium",
                rule="pm25_daily",
                threshold=15,
                days=[date(2026, 11, 5)],
            ),
        ],
        faults=[SensorFault(kind="offline")],
    )
    result = AnalystResult(
        findings=[
            Finding(
                room="Lounge",
                param="co2",
                claim="",
                evidence=[],
                cause="air",
                severity="high",
                days=[date(2026, 11, 2)],
            ),
            Finding(
                room="Lounge", param="rh", claim="", evidence=[], cause="air", severity="medium"
            ),
        ],
        rooms_checked=["Lounge"],
        data_gaps=["No readings from Lounge for 19 hours."],
    )
    s = score(result, [key])
    assert s.found == [("Lounge", "co2", "high")]
    assert s.missed == [("Lounge", "pm25", "medium")]
    assert s.false_alarms == [("Lounge", "rh", "medium")]
    assert s.day_recall == {"Lounge/co2/high": 0.5}
    assert s.gaps_declared == ["Lounge"]
    assert s.recall == 0.5


def test_sensor_faults_from_device_settings():
    scenario = {
        "start": "2026-11-02T00:00:00Z",
        "device": {
            "events": [
                {"atMinutes": 60, "kind": "network", "online": False},
                {"atMinutes": 300, "kind": "network", "online": True},
            ],
            "conditions": {"outliers": {"enabled": True}},
        },
    }
    offline, outliers = sensor_faults(scenario)
    assert offline.kind == "offline"
    assert offline.lost == (T0 + timedelta(hours=1), T0 + timedelta(hours=4))
    assert outliers.kind == "outliers"


# Request scoring


def _lounge_key():
    lunch = Episode(
        start=T0 + timedelta(hours=12), end=T0 + timedelta(hours=13), minutes=60, peak=1800
    )
    supper = Episode(
        start=T0 + timedelta(hours=18), end=T0 + timedelta(hours=19), minutes=60, peak=900
    )
    return ScenarioKey(
        scenario="s",
        room="Lounge",
        issues=[
            Issue(
                room="Lounge",
                param="co2",
                level="high",
                rule="co2_high",
                threshold=1500,
                episodes=[lunch],
            ),
            Issue(
                room="Lounge",
                param="co2",
                level="medium",
                rule="co2_elevated",
                threshold=800,
                episodes=[supper],
            ),
        ],
        faults=[SensorFault(kind="outliers")],
    )


def _finding(room, param, severity, cause="air"):
    return Finding(room=room, param=param, claim="", evidence=[], cause=cause, severity=severity)


def test_scoped_request_scores_recall_and_precision():
    request = Request(
        id="r",
        text="",
        cases=[],
        kind="issues",
        scope=Scope(rooms=["Lounge"], params=["co2"], window=("11:50", "14:30")),
    )
    result = AnalystResult(
        findings=[_finding("Lounge", "co2", "high"), _finding("Room1", "co2", "medium")],
        rooms_checked=["Lounge", "Room1"],
    )
    s = score_request(result, [_lounge_key()], request, "c")
    assert s.expected == ["Lounge/co2/high"]  # the supper issue is outside the window
    assert s.recall == 1.0
    assert s.precision == 0.5


def test_sensor_request_and_verdict():
    sensor = Request(id="s", text="", cases=[], kind="sensor")
    result = AnalystResult(
        findings=[_finding("Lounge", None, "info", cause="sensor")], rooms_checked=["Lounge"]
    )
    s = score_request(result, [_lounge_key()], sensor, "c")
    assert (s.recall, s.precision) == (1.0, 1.0)
    verdict = Request(id="v", text="", cases=[], kind="verdict", verdict="yes")
    assert score_request(result, [_lounge_key()], verdict, "c").verdict_ok is False
    assert score_request(
        result.model_copy(update={"verdict": "yes"}), [_lounge_key()], verdict, "c"
    ).verdict_ok


def test_years_and_known_figures():
    assert figures("On Thu 5 Nov 2026, and in Nov 2026, CO2 hit 1942 ppm.") == ["1942"]
    ev = {"ev_01": Evidence(id="ev_01", tool="t", result={"peak": 1942})}
    f = Finding(
        room="L",
        param="co2",
        claim="Above 800 ppm, peak 1942 ppm.",
        evidence=["ev_01"],
        cause="air",
        severity="medium",
    )
    assert check_finding(f, ev) == ["figure 800 is not in the cited evidence"]
    assert check_finding(f, ev, known=[800]) == []


def test_a_request_must_declare_readings_lost_in_its_scope():
    def lounge(lost_from: int, lost_to: int) -> ScenarioKey:
        day = datetime(2026, 11, 5, tzinfo=UTC)
        lost = (day + timedelta(hours=lost_from), day + timedelta(hours=lost_to))
        return ScenarioKey(
            scenario="l", room="Lounge", issues=[], faults=[SensorFault(kind="offline", lost=lost)]
        )

    lunch = Request(
        id="lunch",
        text="Lunch?",
        cases=["c"],
        kind="issues",
        scope=Scope(rooms=["Lounge"], params=["co2"], window=("11:50", "14:30")),
    )
    silent = AnalystResult(findings=[], rooms_checked=["Lounge"])
    said = AnalystResult(
        findings=[], rooms_checked=["Lounge"], data_gaps=["Lounge: no readings Thu 11:00 to 14:30"]
    )
    over_lunch = lounge(11, 14)
    assert score_request(silent, [over_lunch], lunch, "c").gaps_expected == ["Lounge"]
    assert score_request(silent, [over_lunch], lunch, "c").gaps_declared == []
    assert score_request(said, [over_lunch], lunch, "c").gaps_declared == ["Lounge"]
    assert score_request(silent, [lounge(2, 4)], lunch, "c").gaps_expected == []
