# RiskCrew

[![tests](https://github.com/AmaanFysal/risk-crew-agents/actions/workflows/tests.yml/badge.svg)](https://github.com/AmaanFysal/risk-crew-agents/actions/workflows/tests.yml)
[![DOI](https://zenodo.org/badge/DOI/10.5281/zenodo.24784942.svg)](https://doi.org/10.5281/zenodo.24784942)

A LangGraph pipeline that writes a weekly indoor air quality report for a small UK care home, and keeps working when part of it fails. Any worker can be made to time out, error or return bad output; the report still comes out, with the gap or the fallback declared. A Claude planner reads the request; questions from the manager ("was the Lounge ventilated at lunch?", "any sensor problems?") go to a Claude agent with tools, while the full weekly report comes from fixed rules, because they scored better on it. A writer adds recommended actions citing UK guidance, and a Claude judge checks the report and sends weak sections back.

The design and evaluation are written up as a paper: [RiskCrew: A Fault-Tolerant Multi-Agent Pipeline for Indoor Air Quality Reporting in Care Homes](https://doi.org/10.5281/zenodo.24784942) (preprint on Zenodo, 2026).

<p align="center">
  <img src="docs/images/side-by-side.png" width="860" alt="The same weekly report run twice: normally, and with the outdoor air API failing. The fault run shows the outdoor section as cached, with a flag saying Open-Meteo was unavailable after 3 attempts and when the cached data was fetched.">
</p>

## What it shows

- **Recovery as a designed feature.** Per-worker timeouts, retries with exponential backoff on failures that can recover, fallbacks (cached outdoor data, the fixed analyst standing in for a failed agent), declared gaps, and resuming a crashed run from its checkpoint without redoing finished work. All eleven fault runs in the recovery eval produce a report.
- **Figures that can be trusted.** Every number in a finding must appear in the tool result it cites; a code check enforces it, sends a bad answer back once, and drops what still fails.
- **An agent only where it pays.** Measured against a fixed analyst on answer keys built from the simulator's true air: the agent wins every focused question and loses the full report, so requests are routed accordingly.
- **Honest data.** Synthetic indoor sensor data from a [virtual Kaiterra sensor](https://github.com/AmaanFysal/virtual-kaiterra-sensor) with known problems planted in it, including sensor faults that look like air problems or hide real ones; real outdoor air and weather from Open-Meteo.

## How it works

```mermaid
flowchart LR
  R[Request] --> P["Planner<br/>Claude Haiku"]
  P --> A["Analyst<br/>rules for the full report,<br/>Claude agent for questions"]
  P --> G["Guidance researcher<br/>GuideSearch"]
  P --> O["Outdoor data<br/>Open-Meteo"]
  A -. "retries spent" .-> AF[Fixed analyst<br/>fallback]
  O -. "retries spent" .-> OC[Cached outdoor<br/>data]
  A & G & O & AF & OC --> W["Writer<br/>Claude Haiku"]
  W --> J["Judge<br/>Claude Sonnet"]
  J --> Q{Gate}
  Q -- "approved, or 2 rejections" --> Out[Report with flags]
  Q -- "rejected: re-run failed sections" --> P
```

- **Workers run in parallel** (LangGraph `Send`). Each section is its own key in the state, so one can be re-run without the others.
- **The analyst agent** is Claude Haiku 5.5 with nine tools over the sensor API and Open-Meteo (summaries, daily profiles, exceedances, device status, outdoor air). Tools return summaries, never raw minute readings, and each result is stored as evidence with an id. A loop in code enforces a budget of 20 tool calls and the figure check.
- **The planner** (Claude Haiku) decides whether the request is the full report or a question, which sections it needs, the rooms and parameters in focus, and what to ask GuideSearch. If it fails, the full-report plan is used.
- **The guidance researcher** asks [GuideSearch](https://github.com/AmaanFysal/guide-search-rag) (project 01, cited answers over HSE, UKHSA and CQC guidance) the plan's questions and declares what the guidance does not cover.
- **The writer** (Claude Haiku) adds a summary and recommended actions citing the guidance; any figure not already in the sections, or a failed call, falls back to the plain report, flagged.
- **The judge** (Claude Sonnet) scores completeness, accuracy, grounding and honesty against the workers' own record of the run and sends sections scoring below 3 back, at most twice; missing sections and figures are checked in code as well. A failed judge releases the report marked not reviewed.
- **The fixed analyst** applies the same thresholds as rules: CO2 above 1,500 ppm for 15 minutes (HSE), above 800 ppm for an hour, PM2.5 daily mean above 15 µg/m³ (WHO 2021), humidity above 60% for 15 minutes (CIBSE TM40). It also warns when a room's CO2 never falls below 800 ppm on three or more days, since the sensor's baseline correction then reads low.
- **Checkpoints** go to SQLite; a crashed run resumes with `--resume`.

### Traces

With LangSmith keys in `.env` (see `.env.example`), every run is traced: the graph's nodes, each Claude call and each agent tool call. Runs are named after their fault and tagged with the analyst and fault.

<p align="center">
  <img src="docs/images/trace-outdoor-fault.png" width="620" alt="LangSmith trace of a run with the outdoor fault: the outdoor node attempted three times, then its error handler; the run's events read failed, fallback (Open-Meteo unavailable), released.">
  <img src="docs/images/trace-agent.png" width="230" alt="LangSmith trace of the agent answering a sensor question: Claude Haiku calls alternating with tool calls such as list_rooms, device_status, compare_rooms, daily_summary and get_window.">
</p>

Left: the outdoor API failing. The `outdoor` node runs three times (retries with backoff), then its error handler swaps in the cached data. Right: the agent answering "any sensor problems?", alternating Claude Haiku calls with tool calls.



## Results

### Recovery

Each fault switched on alone, end to end on the finished pipeline (planner, analysts, GuideSearch, writer and judge) on the simulator (`riskcrew eval faults`, `results/faults/`, one run each, $0.58 in all). Every run produced a report and ended with the judge releasing it:

| Fault | What happened |
| --- | --- |
| Outdoor API error or timeout | Cached outdoor data, flagged with when it was fetched; the rest unchanged |
| Sensor API down | Indoor section declared missing with the reason. The judge sent it back once, it failed again, and the report went out with the problem listed |
| Analyst error or timeout on a question | The fixed analyst answered instead, flagged as a fallback (recall 1.00, precision 0.40, because it answers with the whole report) |
| Bad output | From the agent: caught by the figure check and corrected on resubmit. From the rules: section flagged low confidence and sent back once by the judge |
| An agent tool fails | The agent still found the sensor problem and said which checks it could not make |
| Guidance researcher error | Guidance declared missing, sent back once, then released with the gap listed |
| Crash after the workers | Resumed from the checkpoint without re-running the workers |

The judge sent a section back in 8 of the 12 runs. An earlier run of this eval had the writer fall back to the plain report twice; the cause was its figure check counting the action numbers it adds itself, now fixed. Running this eval on the finished pipeline also found a real bug: when every worker in a pass failed, nothing started the writer, so the run stopped silently after the judge's re-plan. The error handler now carries on to the writer ([docs/decisions.md](docs/decisions.md)).

### A real outage

Partway through an earlier attempt at that eval, the Anthropic credit behind the API key ran out. Every Claude call then failed, and GuideSearch with it, yet all 27 runs still produced a report: the planner fell back to the full-report plan, the writer to the plain report (with the reason flagged), the judge released each report marked not reviewed, guidance was declared missing, and the fixed analyst still found 5 of 5 issues on the full reports (`results/no-credit/`). Nothing was switched on; it was the most convincing test of the fallbacks in the project.

### Planner and judge

Checked on their own (`riskcrew eval checks`, `results/checks/`), three times each:

- **Planner**: full report or question, sections and rooms right for all five eval requests, 15 of 15.
- **Judge**: real reports from the pipeline, as they are and with one planted defect each (a contradicted figure, a section removed, actions stripped of their guidance, invented guidance, a hidden data gap). It approved all 6 clean reports and rejected all 27 defective ones, sending back the right section each time. This took four rounds: the first judge passed uncited actions and could not see a hidden gap, and a later one passed reports with a section cut; the fixes (a citation rule, the workers' record, a completeness check in code) and the earlier rounds are in [docs/decisions.md](docs/decisions.md).

### Analysts

Scored in code against answer keys from the simulator's true air (`riskcrew eval run`, `results/`). One run each. The fixed analyst and the agent on their own were measured in phase 4 (`results/baseline/`, `results/agent/`); the last column is the finished pipeline, with the planner routing each request (`results/hybrid/`).

| Request | Fixed analyst (rules) | Agent alone (Claude Haiku 5.5 with tools) | Finished pipeline |
| --- | --- | --- | --- |
| Full weekly report, 6 cases | recall 0.80 to 1.00 | recall 0.20 to 0.80 (runs out of its 20 tool calls) | recall 0.80 to 1.00, precision 1.00 |
| Lounge at lunchtime, 2 cases | precision 0.40 to 0.67 | recall 1.00, precision 1.00 | recall 1.00, precision 1.00 |
| Sensor problems, 5 cases | finds 4 of 5; misses the outliers | finds 5 of 5 | finds 4 of 5 (missed Room 1's outliers in the last two runs), precision 1.00 |
| Weekly report warns that a drifting sensor reads low | yes | not run on full reports | yes, in the summary and an action |
| Open the windows now? | no answer | right ("yes") | right ("yes") |
| Bedrooms overnight | precision 0.20 | precision 0.50 | recall 1.00, precision 0.67 to 1.00 |
| Cost per request | free | $0.002 to $0.012 | $0.06 to $0.07 for a full report, $0.007 to $0.05 for a question |

The planner sent all 15 requests the right way. The only full-report miss is the Lounge's Thursday PM2.5, which was lost with the data. In the drift case the sensor's baseline correction hides real CO2 (true air above 1,500 ppm on 7 days, readings on 5); the fixed analyst spots a room that never airs out enough for the correction to work and the report says its readings may be low. A full request costs more than the agent alone because it includes GuideSearch's answers, about two thirds of the cost, and the Sonnet judge.

**Limits.** Each figure is one run, and the agent's answers vary between runs. The agent's prompt was adjusted on the same cases it is scored on. The answer keys use the same rules as the fixed analyst, so its near-perfect detection mostly measures the sensor's small error. The indoor data is synthetic. [docs/decisions.md](docs/decisions.md) has how each number was reached, including a figure-checker bug that first made the agent look worse than it was.

## Running it

Requires [uv](https://docs.astral.sh/uv/), and for real data a checkout of [virtual-kaiterra-sensor](https://github.com/AmaanFysal/virtual-kaiterra-sensor) (Node 22, pnpm). For the Claude nodes, put `ANTHROPIC_API_KEY` in `.env` (see `.env.example`); for the guidance section, run [GuideSearch](https://github.com/AmaanFysal/guide-search-rag) on port 8000. Without them, `--analyst baseline` still writes the report from the rules and declares the guidance missing.

```bash
uv sync
uv run riskcrew run --stub      # stub nodes: no simulator, network or key needed
```

Serve the care home week from the simulator checkout (port 8790):

```bash
pnpm -s vks serve --key demo --scenario <riskcrew>/data/scenarios/care-week-lounge.json --scenario <riskcrew>/data/scenarios/care-week-room1.json --scenario <riskcrew>/data/scenarios/care-week-room2.json --scenario <riskcrew>/data/scenarios/care-week-ensuite1.json
```

Then:

```bash
uv run riskcrew run --analyst hybrid                 # the report, in the terminal
uv run streamlit run app/streamlit_app.py            # the side-by-side view
uv run uvicorn riskcrew.api:app --port 8100          # POST /runs, GET /runs/{thread_id}
```

### Fault demo

Run once normally (this also caches the outdoor data), then switch a fault on:

```bash
RISKCREW_FAULTS="outdoor=error" uv run riskcrew run --analyst hybrid
```

The switches, in `config/faults.yaml` or `RISKCREW_FAULTS`:

| Switch | Modes | What happens |
|---|---|---|
| `outdoor` | `error`, `timeout` | Retries with backoff, then cached outdoor data, marked with its fetch time |
| `sensor_api` | `down` | The sensor API refuses connections: the indoor section is declared missing |
| `analyst` | `error`, `timeout` | Retries, then the fixed analyst answers instead of the agent, marked as a fallback |
| `analyst` | `bad_output` | A finding gets a figure that is in no evidence: the figure check sends it back to the agent, or flags the fixed analyst's section |
| `agent_tool` | `error` | The agent's device status tool fails; the agent says what it could not check |
| `researcher` | `error`, `timeout` | Guidance declared missing |
| `writer` | `crash` | The run dies after the workers; it prints the `--resume` command that finishes it |

The stub nodes (`--stub`) show the retries, declared gaps and crash and resume without the simulator, but have no fallbacks.

### Evaluation and tests

```bash
uv run riskcrew eval keys   --vks-dir <simulator checkout>                    # answer keys from the true air
uv run riskcrew eval run    --vks-dir <simulator checkout> --analyst hybrid   # every case and request
uv run riskcrew eval faults --vks-dir <simulator checkout>                    # each fault on its own
uv run riskcrew eval checks --vks-dir <simulator checkout>                    # planner and judge checks
uv run pytest                                                                  # VKS_DIR=<checkout> adds the simulator tests
```

## Data and credits

- **Indoor:** `data/scenarios/` holds a care home's week (Mon 2 to Sun 8 Nov 2026), one scenario per room, using the rooms and meal times of the [virtual care home](https://github.com/AmaanFysal/virtual-care-home), plus versions with the sensor offline, its modules swapped, outliers, CO2 readings drifting low, and an outage over Thursday's lunch. Synthetic: no real care home data.
- **Outdoor:** air quality from the Copernicus Atmosphere Monitoring Service (CAMS) via [Open-Meteo](https://open-meteo.com/), and weather from Open-Meteo, for London; CC BY 4.0.
- **Thresholds:** HSE guidance on CO2 monitors; WHO global air quality guidelines (2021); CIBSE TM40:2020 for humidity (40 to 60% in dwellings, the band used for bedrooms and en-suites; read through summaries, as TM40 is paywalled). The minimum durations (15 minutes, an hour) are RiskCrew's own.

## Docs

- [docs/plan.md](docs/plan.md): the design, phases and evaluation plan.
- [docs/decisions.md](docs/decisions.md): what was decided at each phase and why, with the numbers.
