# RiskCrew

A LangGraph pipeline that writes a weekly indoor air quality risk report for a care home. A planner, a data analyst agent, a guidance researcher and an outdoor data fetcher work in parallel; a writer drafts the report and a judge checks it. Any worker can be made to fail, and the report still comes out with the gap declared.

Status: phases 0 to 4 done; the fault demo (cached outdoor data) is next. The pipeline runs end to end on the simulator with a fixed (rule-based) analyst and real outdoor data; the planner, guidance researcher and judge are still stubs. `--analyst agent` uses the Claude agent analyst (needs `ANTHROPIC_API_KEY`). The plan is in [docs/plan.md](docs/plan.md) and the decisions so far in [docs/decisions.md](docs/decisions.md).

## Results so far

The fixed (rule-based) analyst against the agent analyst (Claude Haiku 5.5 with tools), scored in code against answer keys from the simulator's true air (`riskcrew eval run`, full tables in `results/`). One run each.

| Request | Fixed analyst | Agent analyst |
|---|---|---|
| Full weekly report, 6 cases | recall 0.80 to 1.00 | recall 0.20 to 0.80 (runs out of its 20 tool calls) |
| Lounge at lunchtime, 2 cases | recall 1.00, precision 0.40 to 0.67 | recall 1.00, precision 1.00 |
| Sensor problems, 5 cases | finds 3 of 5; misses outliers and drift; precision 0.00 to 0.33 | finds 5 of 5; precision 0.50 to 1.00 |
| Open the windows now? | no answer | right ("yes") |
| Bedrooms overnight | recall 1.00, precision 0.20 | recall 1.00, precision 0.50 |
| Cost and time | free, about 1 s | $0.002 to $0.012 per answer, about 1 minute for a full report |

The agent is worth it for questions, not (yet) for the full report. The whole agent eval costs about $0.10. See [docs/decisions.md](docs/decisions.md) for how these numbers were reached, including a checker bug that first made the agent look worse than it was.

## Quick start

Requires [uv](https://docs.astral.sh/uv/).

```bash
uv sync
uv run riskcrew run --stub      # stub nodes: no simulator or network needed
```

With the simulator serving the week on port 8790 (see Sensor data below), `uv run riskcrew run` writes the real report. `uv run riskcrew eval run --vks-dir <simulator checkout>` runs and scores every case.

Make a worker fail and see the report come out with the gap declared:

```bash
RISKCREW_FAULTS="outdoor=error" uv run riskcrew run --stub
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
