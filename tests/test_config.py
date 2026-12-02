import pytest

from riskcrew.config import load_faults, load_pipeline, parse_fault_env


def test_parse_fault_env():
    assert parse_fault_env("outdoor=error, analyst=timeout,") == {
        "outdoor": "error",
        "analyst": "timeout",
    }
    assert parse_fault_env("") == {}


def test_env_overrides_faults_file():
    faults = load_faults(env="outdoor=error")
    assert faults.outdoor == "error"
    assert faults.analyst == "none"


def test_unknown_fault_node_is_rejected():
    with pytest.raises(ValueError, match="writer"):
        load_faults(env="writer=error")


def test_unknown_fault_mode_is_rejected():
    with pytest.raises(ValueError):
        load_faults(env="outdoor=explode")


def test_repo_config_loads():
    settings = load_pipeline()
    assert settings.judge.max_rejections >= 1
    assert settings.workers.max_attempts >= 1
