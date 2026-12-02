"""Settings loaded from config/*.yaml."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel

CONFIG_DIR = Path(__file__).resolve().parents[2] / "config"

FaultMode = Literal["none", "error", "timeout", "bad_output", "down", "crash"]
WORKER_NODES = ("analyst", "researcher", "outdoor")


class WorkerSettings(BaseModel):
    timeout: float
    timeouts: dict[str, float] = {}  # per worker, overriding `timeout`
    max_attempts: int
    initial_interval: float
    max_interval: float


class JudgeSettings(BaseModel):
    min_score: int
    max_rejections: int


class PipelineSettings(BaseModel):
    workers: WorkerSettings
    judge: JudgeSettings


class Faults(BaseModel):
    """Which faults are switched on. Each switch accepts only the modes it supports."""

    analyst: Literal["none", "error", "timeout", "bad_output"] = "none"
    researcher: Literal["none", "error", "timeout"] = "none"
    outdoor: Literal["none", "error", "timeout"] = "none"
    sensor_api: Literal["none", "down"] = "none"  # the sensor API refuses connections
    agent_tool: Literal["none", "error"] = "none"  # one of the agent's tools fails
    writer: Literal["none", "crash"] = "none"  # the run dies after the workers finish

    def for_node(self, node: str) -> FaultMode:
        """The mode for a worker node's wrapper: only error and timeout act there."""
        mode = getattr(self, node, "none")
        return mode if mode in ("error", "timeout") else "none"


class KaiterraSource(BaseModel):
    base_url: str
    key: str = "demo"


class GuideSearchSource(BaseModel):
    base_url: str


class OutdoorSource(BaseModel):
    latitude: float
    longitude: float
    cache_dir: Path


class Sources(BaseModel):
    kaiterra: KaiterraSource
    guidesearch: GuideSearchSource
    outdoor: OutdoorSource


def _read(name: str, config_dir: Path) -> dict:
    with open(config_dir / name) as f:
        return yaml.safe_load(f) or {}


def load_pipeline(config_dir: Path = CONFIG_DIR) -> PipelineSettings:
    return PipelineSettings.model_validate(_read("pipeline.yaml", config_dir))


def parse_fault_env(value: str) -> dict[str, str]:
    """Parse "outdoor=error,analyst=timeout" into a dict."""
    out = {}
    for part in value.split(","):
        part = part.strip()
        if not part:
            continue
        node, _, mode = part.partition("=")
        out[node.strip()] = mode.strip()
    return out


def load_faults(config_dir: Path = CONFIG_DIR, env: str | None = None) -> Faults:
    """Faults from config/faults.yaml, overridden by RISKCREW_FAULTS."""
    values = _read("faults.yaml", config_dir)
    env = os.environ.get("RISKCREW_FAULTS", "") if env is None else env
    values.update(parse_fault_env(env))
    unknown = set(values) - set(Faults.model_fields)
    if unknown:
        raise ValueError(f"Unknown fault nodes: {sorted(unknown)}")
    return Faults.model_validate(values)


def load_sources(config_dir: Path = CONFIG_DIR) -> Sources:
    """Data source settings from config/sources.yaml; the Kaiterra key from the environment."""
    values = _read("sources.yaml", config_dir)
    key = os.environ.get("RISKCREW_KAITERRA_KEY")
    if key:
        values["kaiterra"]["key"] = key
    return Sources.model_validate(values)


class ModelSetting(BaseModel):
    model: str
    effort: str


def load_models(config_dir: Path = CONFIG_DIR) -> dict[str, ModelSetting]:
    """Model and effort per node, from config/models.yaml."""
    return {k: ModelSetting.model_validate(v) for k, v in _read("models.yaml", config_dir).items()}
