"""Client for the Kaiterra API v1, as served by the real service or the virtual sensor.

Only the calls the analyst needs: device status, and history with optional
hourly or daily averages. History pages are followed and merged.
"""

from __future__ import annotations

from datetime import datetime
from urllib.parse import urlsplit

import httpx
from pydantic import BaseModel

from riskcrew.clients.errors import get_json

SERVICE = "Kaiterra API"
# A week of 1-minute readings is 7 pages of 1,440 points; this only stops a bad link looping.
MAX_PAGES = 100

# API reading names -> the names used in the rest of the pipeline. The virtual sensor
# reports TVOC as both `tvoc` and `rtvoc` (its ADR-0004); the first one seen wins.
PARAM_NAMES = {
    "rco2": "co2",
    "rpm25c": "pm25",
    "rpm10c": "pm10",
    "rpm1c": "pm1",
    "rtvoc": "tvoc",
    "tvoc": "tvoc",
    "rtemp": "temp",
    "rhumid": "rh",
}


class Point(BaseModel):
    ts: datetime
    value: float


class Series(BaseModel):
    param: str
    units: str
    span: int
    source: str | None = None
    points: list[Point]


class Module(BaseModel):
    bay: int
    serial: str
    type: str
    lifetime_pct: float


class Handshake(BaseModel):
    ts: datetime
    modules: list[Module]


class DeviceStatus(BaseModel):
    id: str
    name: str
    model: str
    firmware_version: str
    handshake: Handshake


class DeviceInfo(BaseModel):
    id: str
    name: str


class KaiterraClient:
    def __init__(
        self,
        base_url: str,
        key: str,
        http: httpx.AsyncClient | None = None,
        timeout: float = 15.0,
    ) -> None:
        """`base_url` includes the version, e.g. http://127.0.0.1:8790/v1."""
        self.base_url = base_url.rstrip("/")
        self.key = key
        self.http = http or httpx.AsyncClient(timeout=timeout)

    async def aclose(self) -> None:
        await self.http.aclose()

    async def device(self, device_id: str) -> DeviceStatus:
        body = await get_json(
            self.http,
            SERVICE,
            "GET",
            f"{self.base_url}/devices/{device_id}",
            params={"key": self.key},
        )
        return DeviceStatus.model_validate(body)

    async def history(
        self,
        device_id: str,
        begin: datetime,
        end: datetime,
        group_by: str | None = None,
    ) -> dict[str, Series]:
        """Readings between `begin` and `end`, keyed by pipeline name (co2, pm25, ...).

        `group_by` is "1h" or "1d" for averages, or None for 1-minute readings.
        """
        params = {"key": self.key, "begin": _iso(begin), "end": _iso(end)}
        if group_by:
            params["group_by"] = group_by
        url: httpx.URL | None = httpx.URL(
            f"{self.base_url}/devices/{device_id}/history", params=params
        )
        merged: dict[str, Series] = {}
        pages = 0
        while url is not None:
            pages += 1
            if pages > MAX_PAGES:
                raise ValueError(f"{SERVICE} history for {device_id} ran past {MAX_PAGES} pages")
            body = await get_json(self.http, SERVICE, "GET", url)
            for raw in body.get("data", []):
                series = Series.model_validate(raw)
                name = PARAM_NAMES.get(series.param, series.param)
                if name in merged and merged[name].param != series.param:
                    continue  # tvoc reported under both names
                if name in merged:
                    merged[name].points.extend(series.points)
                else:
                    merged[name] = series
            # The next link carries its own begin and end but not the key. httpx would
            # replace the link's query with `params`, so the key is merged in instead.
            link = body.get("_links", {}).get("next")
            url = httpx.URL(link).copy_merge_params({"key": self.key}) if link else None
        for series in merged.values():
            series.points = sorted({p.ts: p for p in series.points}.values(), key=lambda p: p.ts)
        return merged


async def simulator_devices(
    base_url: str, http: httpx.AsyncClient | None = None
) -> list[DeviceInfo]:
    """The virtual sensor's device index at `/` (not part of the Kaiterra API)."""
    parts = urlsplit(base_url)
    own = http is None
    http = http or httpx.AsyncClient(timeout=15.0)
    try:
        body = await get_json(http, SERVICE, "GET", f"{parts.scheme}://{parts.netloc}/")
    finally:
        if own:
            await http.aclose()
    return [DeviceInfo.model_validate(d) for d in body["devices"]]


def _iso(t: datetime) -> str:
    return t.strftime("%Y-%m-%dT%H:%M:%SZ")
