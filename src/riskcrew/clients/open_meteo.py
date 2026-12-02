"""Client for Open-Meteo's air quality and weather APIs, with a cache of good responses.

Free tier, no key, non-commercial use. The data is CC BY 4.0: reports must credit
Open-Meteo and, for air quality, CAMS (see ATTRIBUTION).

Every successful fetch is saved with its fetch time. When the API is unavailable the
pipeline can fall back to `cached()`, and the report shows the fetch time.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Literal

import httpx
from pydantic import BaseModel

from riskcrew.clients.errors import get_json

SERVICE = "Open-Meteo"
AIR_QUALITY_URL = "https://air-quality-api.open-meteo.com/v1/air-quality"
WEATHER_URL = "https://api.open-meteo.com/v1/forecast"
AIR_VARIABLES = ("pm2_5", "pm10", "carbon_dioxide", "nitrogen_dioxide", "ozone")
WEATHER_VARIABLES = ("temperature_2m", "relative_humidity_2m", "wind_speed_10m", "precipitation")
ATTRIBUTION = (
    "Outdoor air quality: Copernicus Atmosphere Monitoring Service (CAMS) via Open-Meteo. "
    "Weather: Open-Meteo. Licensed under CC BY 4.0."
)


class OutdoorData(BaseModel):
    latitude: float
    longitude: float
    start: date
    end: date
    times: list[datetime]
    air: dict[str, list[float | None]]
    weather: dict[str, list[float | None]]
    units: dict[str, str]
    fetched_at: datetime
    source: Literal["live", "cache"] = "live"


class NoCachedData(LookupError):
    """There is no saved response for this place and period."""


class OpenMeteoClient:
    def __init__(
        self,
        latitude: float,
        longitude: float,
        cache_dir: Path,
        http: httpx.AsyncClient | None = None,
        timeout: float = 15.0,
        now: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self.latitude = latitude
        self.longitude = longitude
        self.cache_dir = cache_dir
        self.http = http or httpx.AsyncClient(timeout=timeout)
        self.now = now

    async def aclose(self) -> None:
        await self.http.aclose()

    async def fetch(self, start: date, end: date) -> OutdoorData:
        """Hourly outdoor air and weather for `start` to `end` inclusive, in UTC."""
        common = {
            "latitude": self.latitude,
            "longitude": self.longitude,
            "start_date": start.isoformat(),
            "end_date": end.isoformat(),
            "timezone": "GMT",
        }
        air = await get_json(
            self.http,
            SERVICE,
            "GET",
            AIR_QUALITY_URL,
            params={**common, "hourly": ",".join(AIR_VARIABLES)},
        )
        weather = await get_json(
            self.http,
            SERVICE,
            "GET",
            WEATHER_URL,
            params={**common, "hourly": ",".join(WEATHER_VARIABLES)},
        )
        if air["hourly"]["time"] != weather["hourly"]["time"]:
            raise ValueError("Open-Meteo air quality and weather hours do not match")
        data = OutdoorData(
            latitude=self.latitude,
            longitude=self.longitude,
            start=start,
            end=end,
            times=[datetime.fromisoformat(t).replace(tzinfo=UTC) for t in air["hourly"]["time"]],
            air={v: air["hourly"][v] for v in AIR_VARIABLES},
            weather={v: weather["hourly"][v] for v in WEATHER_VARIABLES},
            units={**air["hourly_units"], **weather["hourly_units"]},
            fetched_at=self.now(),
        )
        self._save(data)
        return data

    def cached(self, start: date, end: date) -> OutdoorData:
        """The last good response for this place and period, marked as cached."""
        path = self._path(start, end)
        if not path.exists():
            raise NoCachedData(f"no cached outdoor data for {start} to {end}")
        data = OutdoorData.model_validate_json(path.read_text())
        return data.model_copy(update={"source": "cache"})

    def _path(self, start: date, end: date) -> Path:
        name = f"{self.latitude:.4f}_{self.longitude:.4f}_{start}_{end}.json"
        return self.cache_dir / name

    def _save(self, data: OutdoorData) -> None:
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        path = self._path(data.start, data.end)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data.model_dump(mode="json")))
        tmp.replace(path)
