# RiskCrew

A LangGraph pipeline that writes a weekly indoor air quality risk report for a care home. A planner, a data analyst agent, a guidance researcher and an outdoor data fetcher work in parallel; a writer drafts the report and a judge checks it. Any worker can be made to fail, and the report still comes out with the gap declared.

Status: phases 0 to 4 and 6 done; the interface and write-up (phase 7) are next. The pipeline runs end to end on the simulator with a fixed (rule-based) analyst and real outdoor data; the planner, guidance researcher and judge are still stubs. `--analyst hybrid` routes questions to the Claude agent analyst and the full report to the rules (needs `ANTHROPIC_API_KEY`). The plan is in [docs/plan.md](docs/plan.md) and the decisions so far in [docs/decisions.md](docs/decisions.md).

## Results so far

Three analysts, scored in code against answer keys from the simulator's true air (`riskcrew eval run`, full tables in `results/`). One run each.

| Request | Fixed analyst (rules) | Agent (Claude Haiku 5.5 with tools) | Routed: rules for the full report, agent for questions |
|---|---|---|---|
| Full weekly report, 6 cases | recall 0.80 to 1.00 | recall 0.20 to 0.80 (runs out of its 20 tool calls) | recall 0.80 to 1.00 |
| Lounge at lunchtime, 2 cases | precision 0.40 to 0.67 | recall 1.00, precision 1.00 | recall 1.00, precision 1.00 |
| Sensor problems, 5 cases | finds 3 of 5; misses outliers and drift | finds 5 of 5 | finds 5 of 5, precision 1.00 |
| Open the windows now? | no answer | right ("yes") | right ("yes") |
| Bedrooms overnight | precision 0.20 | precision 0.50 | precision 0.57 |
| Cost for all 15 requests | free | about $0.09 | about $0.04 |

The routed analyst is the one the pipeline uses (`--analyst hybrid`). See [docs/decisions.md](docs/decisions.md) for how these numbers were reached, including a checker bug that first made the agent look worse than it was.

## Quick start

Requires [uv](https://docs.astral.sh/uv/).

```bash
uv sync
uv run riskcrew run --stub      # stub nodes: no simulator or network needed
```

With the simulator serving the week on port 8790 (see Sensor data below), `uv run riskcrew run` writes the real report. `uv run riskcrew eval run --vks-dir <simulator checkout>` runs and scores every case.

### Fault demo

With the simulator serving the week (see Sensor data below), run once normally, which also caches the outdoor data, then switch a fault on:

```bash
uv run riskcrew run --analyst hybrid
RISKCREW_FAULTS="outdoor=error" uv run riskcrew run --analyst hybrid
```

The second report uses the cached outdoor data and says when it was fetched, and the run log shows the failure and the fallback. The switches are in `config/faults.yaml`:

| Switch | Modes | What happens |
|---|---|---|
| `outdoor` | `error`, `timeout` | Retries with backoff, then cached outdoor data, marked with its fetch time |
| `sensor_api` | `down` | The sensor API refuses connections: the indoor section is declared missing, the rest of the report stands |
| `analyst` | `error`, `timeout` | Retries, then the fixed analyst answers instead of the agent, marked as a fallback |
| `analyst` | `bad_output` | A finding gets a figure that is in no evidence: the figure check sends it back to the agent, or marks the fixed analyst's section low confidence |
| `agent_tool` | `error` | The agent's device status tool fails; the agent works around it and says what it could not check |
| `researcher` | `error`, `timeout` | Guidance declared missing |
| `writer` | `crash` | The run dies after the workers; resume it with the command it prints |

`uv run riskcrew eval faults --vks-dir <simulator checkout>` runs every fault on its own and writes `results/faults/summary.md`: all 12 runs produce a report and recover as above. Without the simulator, `--stub` shows the retries, the declared gaps and crash and resume on stub nodes; the stubs have no fallbacks, so a failed outdoor section is declared missing rather than cached.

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
