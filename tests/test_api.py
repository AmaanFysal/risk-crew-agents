"""The HTTP API, with the pipeline replaced where a run would need the simulator."""

from fastapi.testclient import TestClient

from riskcrew import api
from riskcrew.demo import RunOutcome, SectionOutcome

client = TestClient(api.app)


def test_health():
    assert client.get("/health").json() == {"status": "ok"}


def test_run_passes_request_analyst_and_faults(monkeypatch):
    seen = {}

    async def fake_run(request, analyst, faults):
        seen.update(request=request, analyst=analyst, faults=faults)
        return RunOutcome(
            thread_id="t1",
            request=request,
            analyst=analyst,
            faults={"outdoor": "error"},
            report="# Report",
            flags=["outdoor: cached (...)"],
            sections=[
                SectionOutcome(
                    name="outdoor", status="cached", source="Open-Meteo (cached)", note=""
                )
            ],
            events=["outdoor: failed", "outdoor: fallback"],
            seconds=1.0,
            cost_usd=0.0,
        )

    monkeypatch.setattr(api, "run_pipeline", fake_run)
    body = {"request": "Assess the week", "analyst": "baseline", "faults": {"outdoor": "error"}}
    out = client.post("/runs", json=body).json()

    assert seen["analyst"] == "baseline" and seen["faults"].outdoor == "error"
    assert out["sections"][0]["status"] == "cached"
    assert out["events"] == ["outdoor: failed", "outdoor: fallback"]


def test_bad_fault_mode_is_rejected():
    r = client.post("/runs", json={"request": "Assess the week", "faults": {"outdoor": "explode"}})
    assert r.status_code == 422


def test_unknown_run_is_404(monkeypatch, tmp_path):
    async def no_run(thread_id):
        return None

    monkeypatch.setattr(api, "load_run", no_run)
    assert client.get("/runs/nope").status_code == 404
