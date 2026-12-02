"""The agent analyst's tools: plain Python over the sensor API and Open-Meteo.

Each tool returns a small summary, never raw minute readings (a week is about 10,000
readings per parameter per room). Every result is stored as Evidence with an id that
the agent cites in its findings, and the figure check later confirms the figures.
"""

from __future__ import annotations

import statistics
from collections import defaultdict
from datetime import UTC, datetime, timedelta
from typing import Any

from langsmith import trace

from riskcrew.analyst.models import Evidence
from riskcrew.clients.errors import UpstreamUnavailable
from riskcrew.clients.kaiterra import DeviceInfo, KaiterraClient
from riskcrew.clients.open_meteo import OpenMeteoClient, OutdoorData
from riskcrew.rules import coverage_gaps, episodes_above

PARAMS = ("co2", "pm25", "pm10", "tvoc", "temp", "rh")
MAX_POINTS = 200
MAX_EPISODES = 40
STEPS = {"1m": 1, "15m": 15, "1h": 60}


def _r(v: float, digits: int = 1) -> float:
    return round(v, digits)


def _iso(t: datetime) -> str:
    return t.strftime("%Y-%m-%dT%H:%MZ")


def _parse(value: str | None, default: datetime) -> datetime:
    if not value:
        return default
    t = datetime.fromisoformat(value.replace("Z", "+00:00"))
    return t if t.tzinfo else t.replace(tzinfo=UTC)


class ToolError(ValueError):
    """A bad tool call (unknown room, bad time). Returned to the agent as an error result."""


class AnalystTools:
    def __init__(
        self,
        kaiterra: KaiterraClient,
        devices: list[DeviceInfo],
        outdoor: OpenMeteoClient | None,
        begin: datetime,
        end: datetime,
    ) -> None:
        self.kaiterra = kaiterra
        self.devices = {d.name.split(" (")[0]: d for d in devices}
        self.outdoor_client = outdoor
        self.begin, self.end = begin, end
        self.evidence: list[Evidence] = []
        self._series: dict[str, dict[str, list[tuple[datetime, float]]]] = {}
        self._outdoor: OutdoorData | None = None
        self.failing_tools: set[str] = set()  # fault injection: these tools fail

    # Plumbing

    def record(self, tool: str, args: dict[str, Any], result: dict[str, Any]) -> dict[str, Any]:
        eid = f"ev_{len(self.evidence) + 1:02d}"
        self.evidence.append(Evidence(id=eid, tool=tool, args=args, result=result))
        return {"evidence_id": eid, **result}

    async def call(self, name: str, args: dict[str, Any]) -> dict[str, Any]:
        # Each tool call is its own run in a LangSmith trace (a no-op when tracing is off).
        with trace(name, run_type="tool", inputs=args) as run:
            method = getattr(self, f"tool_{name}", None)
            if method is None:
                raise ToolError(f"unknown tool {name}")
            if name in self.failing_tools:
                raise UpstreamUnavailable(f"{name} failed (injected fault)")
            out = self.record(name, args, await method(**args))
            run.end(outputs=out)
            return out

    def _room(self, room: str) -> DeviceInfo:
        if room not in self.devices:
            raise ToolError(f"unknown room {room!r}; rooms are {sorted(self.devices)}")
        return self.devices[room]

    async def _load(self, room: str) -> dict[str, list[tuple[datetime, float]]]:
        if room not in self._series:
            history = await self.kaiterra.history(self._room(room).id, self.begin, self.end)
            self._series[room] = {
                k: [(p.ts, p.value) for p in s.points] for k, s in history.items()
            }
        return self._series[room]

    async def _param(self, room: str, param: str, start: str | None, end: str | None):
        if param not in PARAMS:
            raise ToolError(f"unknown param {param!r}; params are {list(PARAMS)}")
        a, b = _parse(start, self.begin), _parse(end, self.end)
        series = (await self._load(room)).get(param, [])
        return [(t, v) for t, v in series if a <= t <= b], a, b

    # Tools

    async def tool_list_rooms(self) -> dict:
        return {
            "rooms": sorted(self.devices),
            "period": {"begin": _iso(self.begin), "end": _iso(self.end)},
            "params": list(PARAMS),
        }

    async def tool_summarise(
        self, room: str, param: str, start: str | None = None, end: str | None = None
    ) -> dict:
        rows, a, b = await self._param(room, param, start, end)
        expected = int((b - a).total_seconds() // 60)
        if not rows:
            return {"room": room, "param": param, "readings": 0, "expected_readings": expected}
        values = [v for _, v in rows]
        hi = max(rows, key=lambda r: r[1])
        lo = min(rows, key=lambda r: r[1])
        return {
            "room": room,
            "param": param,
            "readings": len(values),
            "expected_readings": expected,
            "coverage_pct": _r(100 * len(values) / expected) if expected else None,
            "mean": _r(statistics.fmean(values)),
            "median": _r(statistics.median(values)),
            "p95": _r(sorted(values)[int(0.95 * (len(values) - 1))]),
            "max": hi[1],
            "max_at": _iso(hi[0]),
            "min": lo[1],
            "min_at": _iso(lo[0]),
        }

    async def tool_daily_summary(self, room: str, param: str) -> dict:
        rows, _, _ = await self._param(room, param, None, None)
        by_day: dict[str, list[float]] = defaultdict(list)
        for t, v in rows:
            by_day[t.strftime("%Y-%m-%d %a")].append(v)
        return {
            "room": room,
            "param": param,
            "days": [
                {
                    "day": d,
                    "readings": len(v),
                    "mean": _r(statistics.fmean(v)),
                    "min": min(v),
                    "max": max(v),
                }
                for d, v in sorted(by_day.items())
            ],
        }

    async def tool_daily_profile(self, room: str, param: str) -> dict:
        rows, _, _ = await self._param(room, param, None, None)
        by_hour: dict[int, list[float]] = defaultdict(list)
        for t, v in rows:
            by_hour[t.hour].append(v)
        return {
            "room": room,
            "param": param,
            "note": "mean for each hour of the day across the period (UTC, UK time in November)",
            "hours": {f"{h:02d}:00": _r(statistics.fmean(by_hour[h])) for h in sorted(by_hour)},
        }

    async def tool_find_exceedances(
        self, room: str, param: str, threshold: float, min_minutes: int = 15
    ) -> dict:
        rows, _, _ = await self._param(room, param, None, None)
        episodes = episodes_above(rows, threshold, min_minutes)
        days = sorted({e.start.strftime("%Y-%m-%d %a") for e in episodes})
        return {
            "room": room,
            "param": param,
            "threshold": threshold,
            "min_minutes": min_minutes,
            "count": len(episodes),
            "days": days,
            "total_minutes": sum(e.minutes for e in episodes),
            "peak": max((e.peak for e in episodes), default=None),
            "episodes": [
                {"start": _iso(e.start), "end": _iso(e.end), "minutes": e.minutes, "peak": e.peak}
                for e in episodes[:MAX_EPISODES]
            ],
            "episodes_listed": min(len(episodes), MAX_EPISODES),
        }

    async def tool_get_window(
        self, room: str, param: str, start: str, end: str, step: str = "15m"
    ) -> dict:
        if step not in STEPS:
            raise ToolError(f"step must be one of {list(STEPS)}")
        rows, a, b = await self._param(room, param, start, end)
        buckets: dict[datetime, list[float]] = defaultdict(list)
        size = timedelta(minutes=STEPS[step])
        for t, v in rows:
            buckets[a + ((t - a) // size) * size].append(v)
        points = [
            {"t": _iso(t), "mean": _r(statistics.fmean(v))} for t, v in sorted(buckets.items())
        ]
        if len(points) > MAX_POINTS:
            raise ToolError(
                f"{len(points)} points; narrow the window or use a larger step (max {MAX_POINTS})"
            )
        return {"room": room, "param": param, "step": step, "points": points}

    async def tool_compare_rooms(
        self, param: str, start: str | None = None, end: str | None = None
    ) -> dict:
        return {
            "param": param,
            "rooms": [
                await self.tool_summarise(room, param, start, end) for room in sorted(self.devices)
            ],
        }

    async def tool_device_status(self, room: str) -> dict:
        status = await self.kaiterra.device(self._room(room).id)
        co2 = (await self._load(room)).get("co2", [])
        gaps = coverage_gaps(co2, self.begin + timedelta(minutes=1), self.end, timedelta(minutes=1))
        return {
            "room": room,
            "last_connected": _iso(status.handshake.ts),
            "note": "last_connected changes on a power-on or a network reconnect",
            "modules": [
                {"bay": m.bay, "type": m.type, "lifetime_pct": m.lifetime_pct}
                for m in status.handshake.modules
            ],
            "gaps_over_1h": [
                {"start": _iso(a), "end": _iso(b), "hours": _r((b - a).total_seconds() / 3600)}
                for a, b in gaps
            ],
        }

    async def tool_outdoor(self, start: str | None = None, end: str | None = None) -> dict:
        if self.outdoor_client is None:
            raise ToolError("outdoor data is not available")
        if self._outdoor is None:
            last = (self.end - timedelta(days=1)).date()
            self._outdoor = await self.outdoor_client.fetch(self.begin.date(), last)
        a, b = _parse(start, self.begin), _parse(end, self.end)
        data = self._outdoor
        idx = [i for i, t in enumerate(data.times) if a <= t <= b]
        if not idx:
            raise ToolError("no outdoor data in that window")
        fields = {
            "pm25": data.air["pm2_5"],
            "co2": data.air["carbon_dioxide"],
            "temp": data.weather["temperature_2m"],
            "rh": data.weather["relative_humidity_2m"],
            "rain_mm": data.weather["precipitation"],
            "wind_kmh": data.weather["wind_speed_10m"],
        }
        if len(idx) <= 24:
            hours = [
                {"t": _iso(data.times[i]), **{k: v[i] for k, v in fields.items()}} for i in idx
            ]
            return {"source": data.source, "hourly": hours}
        by_day: dict[str, list[int]] = defaultdict(list)
        for i in idx:
            by_day[data.times[i].strftime("%Y-%m-%d %a")].append(i)
        days = []
        for d, ix in sorted(by_day.items()):
            row = {"day": d}
            for k, v in fields.items():
                vals = [v[i] for i in ix if v[i] is not None]
                row[k] = (
                    _r(sum(vals) if k == "rain_mm" else statistics.fmean(vals)) if vals else None
                )
            days.append(row)
        return {
            "source": data.source,
            "note": "daily means (rain is the daily total)",
            "daily": days,
        }


# Tool definitions for the Messages API. `submit` ends the run; the rest call AnalystTools.

_ROOM = {"type": "string", "description": "Room name from list_rooms"}
_PARAM = {"type": "string", "enum": list(PARAMS)}
_TIME = {
    "type": ["string", "null"],
    "description": "UTC time like 2026-11-05T12:00Z; null for the report period",
}


def _tool(name: str, description: str, properties: dict, required: list[str]) -> dict:
    return {
        "name": name,
        "description": description,
        "input_schema": {
            "type": "object",
            "properties": properties,
            "required": required,
            "additionalProperties": False,
        },
    }


TOOLS = [
    _tool("list_rooms", "The rooms with a sensor, the report period and the parameters.", {}, []),
    _tool(
        "summarise",
        "Mean, median, 95th percentile, max and min (with times) and data coverage "
        "for one room and parameter.",
        {"room": _ROOM, "param": _PARAM, "start": _TIME, "end": _TIME},
        ["room", "param", "start", "end"],
    ),
    _tool(
        "daily_summary",
        "Mean, min and max for each day of the period.",
        {"room": _ROOM, "param": _PARAM},
        ["room", "param"],
    ),
    _tool(
        "daily_profile",
        "Mean for each hour of the day across the period: shows lunchtime or overnight patterns.",
        {"room": _ROOM, "param": _PARAM},
        ["room", "param"],
    ),
    _tool(
        "find_exceedances",
        "Episodes above a threshold lasting at least min_minutes: count, days, total minutes, "
        "peak, and each episode.",
        {
            "room": _ROOM,
            "param": _PARAM,
            "threshold": {"type": "number"},
            "min_minutes": {"type": "integer"},
        },
        ["room", "param", "threshold", "min_minutes"],
    ),
    _tool(
        "get_window",
        "Readings for a short window, averaged per step (1m, 15m or 1h); at most 200 points.",
        {
            "room": _ROOM,
            "param": _PARAM,
            "start": {"type": "string"},
            "end": {"type": "string"},
            "step": {"type": "string", "enum": list(STEPS)},
        },
        ["room", "param", "start", "end", "step"],
    ),
    _tool(
        "compare_rooms",
        "The summarise figures for every room side by side.",
        {"param": _PARAM, "start": _TIME, "end": _TIME},
        ["param", "start", "end"],
    ),
    _tool(
        "device_status",
        "The sensor's last connection time (a power-on or reconnect), its modules, "
        "and gaps over an hour in its data.",
        {"room": _ROOM},
        ["room"],
    ),
    _tool(
        "outdoor",
        "Outdoor PM2.5, CO2, temperature, humidity, rain and wind: hourly for windows "
        "up to 24 hours, else daily.",
        {"start": _TIME, "end": _TIME},
        ["start", "end"],
    ),
]

_FINDING = {
    "type": "object",
    "properties": {
        "room": {"type": "string"},
        "param": {"anyOf": [{"type": "string", "enum": list(PARAMS)}, {"type": "null"}]},
        "claim": {"type": "string"},
        "evidence": {"type": "array", "items": {"type": "string"}},
        "cause": {"type": "string", "enum": ["air", "sensor", "unclear"]},
        "severity": {"type": "string", "enum": ["high", "medium", "low", "info"]},
        "confidence": {"type": "string", "enum": ["high", "medium", "low"]},
        "days": {"type": "array", "items": {"type": "string", "description": "YYYY-MM-DD"}},
    },
    "required": ["room", "param", "claim", "evidence", "cause", "severity", "confidence", "days"],
    "additionalProperties": False,
}

SUBMIT = {
    **_tool(
        "submit",
        "Submit the answer. Call it once, at the end. Every figure in a claim must "
        "appear in the evidence it cites.",
        {
            "answer": {
                "type": "string",
                "description": "A short direct answer to the request, in plain words",
            },
            "verdict": {
                "anyOf": [{"type": "string", "enum": ["yes", "no", "unknown"]}, {"type": "null"}],
                "description": "For a yes-or-no request; otherwise null",
            },
            "findings": {"type": "array", "items": _FINDING},
            "data_gaps": {"type": "array", "items": {"type": "string"}},
        },
        ["answer", "verdict", "findings", "data_gaps"],
    ),
    "strict": True,
}
