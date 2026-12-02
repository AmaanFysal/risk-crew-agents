"""Answer keys: what each scenario's week really contains.

Air issues come from the true air the simulator generates (the same seed `vks serve`
uses by default, the scenario id), run through the same rules as the fixed analyst.
Sensor faults come from the scenario's device settings. Keys are written to
eval/keys/<scenario>.json and committed, so scoring needs no simulator.
"""

from __future__ import annotations

import csv
import json
import subprocess
import tempfile
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Literal

from pydantic import BaseModel

from riskcrew.rules import Issue, Thresholds, find_issues, load_thresholds

ROOT = Path(__file__).resolve().parents[3]
SCENARIOS = ROOT / "data" / "scenarios"
KEYS = ROOT / "eval" / "keys"
BUFFER = timedelta(minutes=60)  # the Sensedge Mini keeps an hour of readings while offline


class SensorFault(BaseModel):
    kind: Literal["offline", "power", "module-swap", "outliers", "baseline-drift"]
    start: datetime | None = None
    end: datetime | None = None
    lost: tuple[datetime, datetime] | None = None  # readings that never arrive


class ScenarioKey(BaseModel):
    scenario: str
    room: str
    issues: list[Issue]
    faults: list[SensorFault]


def load_scenario(name: str) -> dict:
    return json.loads((SCENARIOS / f"{name}.json").read_text())


def generate_true_air(name: str, vks_dir: Path) -> dict[str, list[tuple[datetime, float]]]:
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp) / "air.csv"
        subprocess.run(
            [
                "pnpm",
                "-s",
                "--dir",
                str(vks_dir),
                "vks",
                "generate",
                "--scenario",
                str(SCENARIOS / f"{name}.json"),
                "--out",
                str(out),
            ],
            check=True,
            capture_output=True,
        )
        series: dict[str, list[tuple[datetime, float]]] = {}
        with open(out) as f:
            for row in csv.DictReader(line for line in f if not line.startswith("#")):
                t = datetime.fromisoformat(row.pop("timestamp").replace("Z", "+00:00"))
                for k, v in row.items():
                    if v:
                        series.setdefault(k, []).append((t, float(v)))
        return series


def sensor_faults(scenario: dict) -> list[SensorFault]:
    start = datetime.fromisoformat(scenario["start"].replace("Z", "+00:00")).astimezone(UTC)
    device = scenario.get("device", {})
    at = lambda e: start + timedelta(minutes=e["atMinutes"])  # noqa: E731
    faults: list[SensorFault] = []
    events = device.get("events", [])
    offline = [e for e in events if e["kind"] == "network"]
    for down, up in zip(offline[::2], offline[1::2], strict=True):
        faults.append(
            SensorFault(
                kind="offline", start=at(down), end=at(up), lost=(at(down), at(up) - BUFFER)
            )
        )
    power = [e for e in events if e["kind"] == "power"]
    for off, on in zip(power[::2], power[1::2], strict=True):
        faults.append(SensorFault(kind="power", start=at(off), end=at(on)))
    for e in events:
        if e["kind"] == "replace-module":
            faults.append(SensorFault(kind="module-swap", start=at(e)))
    conditions = device.get("conditions", {})
    if conditions.get("outliers", {}).get("enabled"):
        faults.append(SensorFault(kind="outliers"))
    if conditions.get("abc", {}).get("enabled"):
        faults.append(SensorFault(kind="baseline-drift"))
    return faults


def build_key(name: str, vks_dir: Path, thresholds: Thresholds | None = None) -> ScenarioKey:
    scenario = load_scenario(name)
    room = scenario["room"]["id"]
    air = generate_true_air(name, vks_dir)
    return ScenarioKey(
        scenario=name,
        room=room,
        issues=find_issues(room, air, thresholds or load_thresholds()),
        faults=sensor_faults(scenario),
    )


def write_keys(vks_dir: Path) -> list[Path]:
    KEYS.mkdir(parents=True, exist_ok=True)
    paths = []
    thresholds = load_thresholds()
    for path in sorted(SCENARIOS.glob("*.json")):
        key = build_key(path.stem, vks_dir, thresholds)
        out = KEYS / f"{path.stem}.json"
        out.write_text(key.model_dump_json(indent=2) + "\n")
        paths.append(out)
    return paths


def load_key(name: str) -> ScenarioKey:
    return ScenarioKey.model_validate_json((KEYS / f"{name}.json").read_text())
