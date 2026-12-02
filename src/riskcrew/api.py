"""HTTP API: start a run and read it back.

    uv run uvicorn riskcrew.api:app --port 8100

POST /runs runs the pipeline to the end and returns the report, each section's status,
the flags and the run log. GET /runs/{thread_id} returns a finished run's saved state.
Runs are checkpointed in .checkpoints/, as with the command line.
"""

from __future__ import annotations

from typing import Literal

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field

from riskcrew.config import Faults
from riskcrew.demo import RunOutcome, load_run, run_pipeline

app = FastAPI(title="RiskCrew", version="0.1.0")


class RunRequest(BaseModel):
    request: str = Field(min_length=3)
    analyst: Literal["baseline", "agent", "hybrid"] = "hybrid"
    faults: Faults = Faults()


class SavedRun(BaseModel):
    thread_id: str
    request: str
    report: str | None
    sections: dict[str, str]
    events: list[str]


@app.get("/health")
def health() -> dict:
    return {"status": "ok"}


@app.post("/runs")
async def create_run(body: RunRequest) -> RunOutcome:
    return await run_pipeline(body.request, body.analyst, body.faults)


@app.get("/runs/{thread_id}")
async def get_run(thread_id: str) -> SavedRun:
    state = await load_run(thread_id)
    if state is None:
        raise HTTPException(404, f"no run {thread_id}")
    report = state.get("report")
    return SavedRun(
        thread_id=thread_id,
        request=state.get("request", ""),
        report=report.text if report else None,
        sections={n: s.status for n, s in state.get("sections", {}).items()},
        events=[f"{e.node}: {e.kind}" for e in state.get("events", [])],
    )
