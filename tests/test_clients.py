"""The data source clients against recorded responses (tests/fixtures/README.md)."""

import json
from datetime import UTC, date, datetime
from pathlib import Path

import httpx
import pytest

from riskcrew.clients.errors import UpstreamRejected, UpstreamUnavailable
from riskcrew.clients.guidesearch import GuideSearchClient
from riskcrew.clients.kaiterra import KaiterraClient, simulator_devices
from riskcrew.clients.open_meteo import AIR_QUALITY_URL, NoCachedData, OpenMeteoClient
from riskcrew.graph import RETRYABLE

FIXTURES = Path(__file__).parent / "fixtures"
LOUNGE = "5e200000-0000-4000-8000-4df448382fba"
WEEK = (datetime(2026, 11, 2, tzinfo=UTC), datetime(2026, 11, 9, tzinfo=UTC))


def fixture(path: str) -> dict:
    return json.loads((FIXTURES / path).read_text())


def mock(handler) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


def reply(status: int = 200, body: object = None):
    return lambda request: httpx.Response(status, json=body)


def test_upstream_unavailable_is_retried_and_rejection_is_not():
    assert issubclass(UpstreamUnavailable, RETRYABLE)
    assert not issubclass(UpstreamRejected, RETRYABLE)


# Kaiterra


async def test_device_status():
    client = KaiterraClient(
        "http://sim/v1", "demo", mock(reply(body=fixture("kaiterra/device-lounge.json")))
    )
    status = await client.device(LOUNGE)
    assert status.name == "Lounge (care-week-lounge)"
    assert [m.bay for m in status.handshake.modules] == [0, 1]


async def test_hourly_history_for_the_week():
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.url)
        return httpx.Response(200, json=fixture("kaiterra/history-1h-lounge.json"))

    history = await KaiterraClient("http://sim/v1", "demo", mock(handler)).history(
        LOUNGE, *WEEK, group_by="1h"
    )

    assert seen[0].path == f"/v1/devices/{LOUNGE}/history"
    assert seen[0].params["group_by"] == "1h"
    assert seen[0].params["begin"] == "2026-11-02T00:00:00Z"
    assert {"co2", "pm25", "pm10", "pm1", "tvoc", "temp", "rh"} <= set(history)
    assert len(history["co2"].points) == 168
    assert history["tvoc"].param in {"tvoc", "rtvoc"}  # reported under both names, kept once
    assert max(p.value for p in history["co2"].points) > 1500  # lunch in the Lounge


async def test_offline_device_has_missing_hours():
    body = fixture("kaiterra/history-1h-room2-offline.json")
    history = await KaiterraClient("http://sim/v1", "demo", mock(reply(body=body))).history(
        "x", *WEEK, group_by="1h"
    )
    assert len(history["co2"].points) < 168


async def test_raw_history_is_one_minute_readings():
    body = fixture("kaiterra/history-raw-lounge-lunch.json")
    history = await KaiterraClient("http://sim/v1", "demo", mock(reply(body=body))).history(
        LOUNGE, datetime(2026, 11, 4, 11, 50, tzinfo=UTC), datetime(2026, 11, 4, 14, 30, tzinfo=UTC)
    )
    assert history["co2"].span == 60
    assert len(history["co2"].points) > 150


async def test_history_follows_pages_and_adds_the_key():
    def series(*minutes):
        return [
            {
                "param": "rco2",
                "units": "ppm",
                "span": 60,
                "points": [{"ts": f"2026-11-02T00:{m:02d}:00Z", "value": 400 + m} for m in minutes],
            }
        ]

    pages = {
        "first": {
            "_links": {"next": "http://sim/v1/devices/d/history?begin=a&end=b"},
            "data": series(3, 4),
        },
        "second": {"data": series(1, 2, 3)},
    }
    keys = []

    def handler(request: httpx.Request) -> httpx.Response:
        keys.append(request.url.params.get("key"))
        page = "second" if request.url.params.get("begin") == "a" else "first"
        return httpx.Response(200, json=pages[page])

    history = await KaiterraClient("http://sim/v1", "demo", mock(handler)).history("d", *WEEK)

    assert keys == ["demo", "demo"]
    assert [p.value for p in history["co2"].points] == [401, 402, 403, 404]


async def test_history_stops_on_a_looping_next_link():
    body = {"_links": {"next": "http://sim/v1/devices/d/history?begin=a&end=b"}, "data": []}
    with pytest.raises(ValueError, match="pages"):
        await KaiterraClient("http://sim/v1", "demo", mock(reply(body=body))).history("d", *WEEK)


@pytest.mark.parametrize(
    ("status", "body", "error"),
    [
        (401, {"message": "API key missing or not accepted"}, UpstreamRejected),
        (404, {"message": "Device not found"}, UpstreamRejected),
        (503, {"message": "down"}, UpstreamUnavailable),
    ],
)
async def test_kaiterra_errors(status, body, error):
    client = KaiterraClient("http://sim/v1", "demo", mock(reply(status, body)))
    with pytest.raises(error) as info:
        await client.device(LOUNGE)
    if error is UpstreamRejected:
        assert body["message"] in str(info.value)


async def test_unreachable_service_is_unavailable():
    def refuse(request):
        raise httpx.ConnectError("connection refused", request=request)

    with pytest.raises(UpstreamUnavailable, match="unreachable"):
        await KaiterraClient("http://sim/v1", "demo", mock(refuse)).device(LOUNGE)


async def test_simulator_device_index():
    devices = await simulator_devices(
        "http://sim/v1", mock(reply(body=fixture("kaiterra/index.json")))
    )
    assert [d.name.split(" ")[0] for d in devices] == ["Lounge", "Room1", "Room2"]


# Open-Meteo


def open_meteo(tmp_path, handler) -> OpenMeteoClient:
    return OpenMeteoClient(
        51.5072,
        -0.1276,
        tmp_path / "cache",
        http=mock(handler),
        now=lambda: datetime(2026, 12, 2, 12, tzinfo=UTC),
    )


def recorded_open_meteo(request: httpx.Request) -> httpx.Response:
    name = "air-quality" if str(request.url).startswith(AIR_QUALITY_URL) else "weather"
    return httpx.Response(200, json=fixture(f"open_meteo/{name}.json"))


async def test_outdoor_data_for_the_week(tmp_path):
    data = await open_meteo(tmp_path, recorded_open_meteo).fetch(
        date(2026, 11, 2), date(2026, 11, 8)
    )

    assert len(data.times) == 168
    assert data.times[0] == datetime(2026, 11, 2, tzinfo=UTC)
    assert len(data.air["pm2_5"]) == len(data.weather["temperature_2m"]) == 168
    assert data.units["carbon_dioxide"] == "ppm"
    assert data.source == "live"


async def test_cached_data_comes_back_marked_with_its_fetch_time(tmp_path):
    client = open_meteo(tmp_path, recorded_open_meteo)
    live = await client.fetch(date(2026, 11, 2), date(2026, 11, 8))

    cached = client.cached(date(2026, 11, 2), date(2026, 11, 8))

    assert cached.source == "cache"
    assert cached.fetched_at == datetime(2026, 12, 2, 12, tzinfo=UTC)
    assert cached.air == live.air


async def test_no_cache_for_another_period(tmp_path):
    with pytest.raises(NoCachedData):
        open_meteo(tmp_path, recorded_open_meteo).cached(date(2026, 10, 1), date(2026, 10, 7))


async def test_open_meteo_rejection_carries_its_reason(tmp_path):
    body = {"error": True, "reason": "End-date must be larger or equals than start-date"}
    client = open_meteo(tmp_path, reply(400, body))
    with pytest.raises(UpstreamRejected, match="End-date"):
        await client.fetch(date(2026, 11, 8), date(2026, 11, 2))
    assert not (tmp_path / "cache").exists()


# GuideSearch


async def test_guidance_found_with_citations():
    client = GuideSearchClient("http://gs", mock(reply(body=fixture("guidesearch/ask-found.json"))))
    answer = await client.ask("What CO2 level shows a room is poorly ventilated?")
    assert answer.found
    assert "1500" in answer.answer
    assert answer.sources and all(s.url.startswith("https://") for s in answer.sources)


async def test_guidance_not_found_is_a_normal_answer():
    client = GuideSearchClient(
        "http://gs", mock(reply(body=fixture("guidesearch/ask-not-found.json")))
    )
    answer = await client.ask("What is a safe daily PM2.5 level indoors?")
    assert not answer.found
    assert answer.answer == ""
    assert answer.sources == []


async def test_guidesearch_rejects_a_bad_question():
    body = {"detail": [{"msg": "String should have at least 3 characters"}]}
    with pytest.raises(UpstreamRejected) as info:
        await GuideSearchClient("http://gs", mock(reply(422, body))).ask("")
    assert info.value.status == 422


async def test_guidesearch_health():
    client = GuideSearchClient("http://gs", mock(reply(body=fixture("guidesearch/health.json"))))
    health = await client.health()
    assert health.status == "ok"
    assert health.documents == 28
