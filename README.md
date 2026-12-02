# RiskCrew

A LangGraph pipeline that writes a weekly indoor air quality risk report for a care home. A planner, a data analyst agent, a guidance researcher and an outdoor data fetcher work in parallel; a writer drafts the report and a judge checks it. Any worker can be made to fail, and the report still comes out with the gap declared.

Status: phases 0 and 1 of 7. The graph, recovery paths and checkpointing work with stub nodes; no real data or LLM calls yet. The plan is in [docs/plan.md](docs/plan.md) and the decisions so far in [docs/decisions.md](docs/decisions.md).

## Quick start

Requires [uv](https://docs.astral.sh/uv/).

```bash
uv sync
uv run riskcrew run
```

Make a worker fail and see the report come out with the gap declared:

```bash
RISKCREW_FAULTS="outdoor=error" uv run riskcrew run
```

Faults are `error` or `timeout`, set per worker (`analyst`, `researcher`, `outdoor`) in `config/faults.yaml` or `RISKCREW_FAULTS`.

Resume a run that stopped part way, from its last checkpoint:

```bash
uv run riskcrew run --resume --thread-id <id>
```

Tests: `uv run pytest`. The scenario tests that need the simulator run only with `VKS_DIR` set to a checkout of [virtual-kaiterra-sensor](https://github.com/AmaanFysal/virtual-kaiterra-sensor).

## Sensor data

`data/scenarios/` holds a care home's week, one scenario per room, with known problems planted in the air and three versions with a misbehaving sensor. The [virtual Kaiterra sensor](https://github.com/AmaanFysal/virtual-kaiterra-sensor) serves them through a Kaiterra-compatible API. From a checkout of it:

```bash
pnpm -s vks serve --key demo --scenario /path/to/risk-crew-agents/data/scenarios/care-week-lounge.json --scenario /path/to/risk-crew-agents/data/scenarios/care-week-room1.json
```

The scenarios are described in [docs/plan.md](docs/plan.md#indoor-virtual-kaiterra-sensor-unchanged).
