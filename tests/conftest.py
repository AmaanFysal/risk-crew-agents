import pytest

from riskcrew.config import Faults, JudgeSettings, PipelineSettings, WorkerSettings


@pytest.fixture
def settings() -> PipelineSettings:
    """Short timeouts and waits so retry paths run in milliseconds."""
    return PipelineSettings(
        workers=WorkerSettings(
            timeout=0.2, max_attempts=3, initial_interval=0.01, max_interval=0.02
        ),
        judge=JudgeSettings(min_score=3, max_rejections=2),
    )


@pytest.fixture
def no_faults() -> Faults:
    return Faults()
