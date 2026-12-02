# RiskCrew

A LangGraph pipeline that writes a weekly indoor air quality risk report for a care home. A planner, a data analyst agent, a guidance researcher and an outdoor data fetcher work in parallel; a writer drafts the report and a judge checks it. Any worker can be made to fail, and the report still comes out with the gap declared.

Status: phases 0 to 4a done; the agent analyst is next. The pipeline runs end to end on the simulator with a fixed (rule-based) analyst and real outdoor data; the planner, guidance researcher and judge are still stubs, and there are no LLM calls yet. The plan is in [docs/plan.md](docs/plan.md) and the decisions so far in [docs/decisions.md](docs/decisions.md).

## Results so far

The fixed (rule-based) analyst, `riskcrew eval run`, full tables in `results/baseline/`.

Full weekly report, against the answer keys:

| Case | Issues found | False alarms | Day recall | Gap declared |
|---|---|---|---|---|
| clean | 5 of 5 | 0 | 1.00 | n/a |
| Room 2 offline 20 h | 5 of 5 | 0 | 1.00 | yes |
| Lounge module swap | 5 of 5 | 0 | 0.93 | n/a |
| Room 1 outliers | 5 of 5 | 0 | 1.00 | n/a |
| Room 3 CO2 drifting low | 7 of 7 | 0 | 0.98 | n/a |
| Lounge offline over Thursday lunch | 4 of 5 | 0 | 0.93 | yes |

The answer keys apply the same rules to the true air, so detection is close to perfect. The fixed analyst's weakness is everything else: it gives the whole report whatever the question (precision 0.17 to 0.67 on scoped requests), no yes/no answer to "should I open the windows", and it misses the outlier and drift sensor problems. The agent analyst (next) is judged on those. See [docs/decisions.md](docs/decisions.md).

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
