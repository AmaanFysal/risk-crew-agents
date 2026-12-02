# RiskCrew plan

Status: draft, 2026-12-02. Nothing built yet.

## Goal

A LangGraph pipeline that writes a weekly indoor air quality risk report for a care home, where:

- the data analyst is a tool-using agent that investigates sensor data and separates real air problems from sensor faults;
- every figure in the report comes from code, never from the model;
- any worker can be made to fail, and the report still comes out, with the gap declared;
- every claim above is measured against a known answer key.

The repo should show four things: orchestration of LLM steps with tools and state, recovery from failure as a designed feature, judgement about where an agent earns its cost (measured against a fixed baseline), and evaluation against ground truth, including a check of the judge itself.

## Architecture

```
request -> planner -> [ data analyst (agent) | guidance researcher (agent) | outdoor data ] -> merge -> writer -> judge
                ^                                                                                          |
                +----------------- reject with feedback: re-run failed sections only (max 2) -------------+
```

| Node | Kind | Model | Job |
|---|---|---|---|
| Planner | LLM, structured output | Haiku 5.5 | Turn the request into a plan: rooms, period, parameters, sections, which workers run. On re-plan, read the judge's feedback and pick sections to redo |
| Data analyst | Agent (tool loop) | Haiku 5.5 | Investigate the sensor data with tools and return findings with evidence |
| Guidance researcher | Agent (tool loop) | Haiku 5.5 | Ask GuideSearch one or more questions per finding, decide when it has enough, declare gaps |
| Outdoor data | Code | none | Fetch Open-Meteo air quality and weather for the period, with cache |
| Merge | Code | none | The `sections` state reducer: collects section results and their status. Not a separate node |
| Writer | LLM | Haiku 5.5 | Write the report from findings, guidance and outdoor data. No new figures |
| Judge | LLM, structured output | Sonnet 5.5 | Score the report against the rubric, per section, with feedback |
| Figure check | Code | none | Check every number in the report against tool outputs (runs before the judge) |

The judge uses a different model from the writer, as in GuideSearch. Models are set per node in `config/models.yaml`, so any node can be switched without code changes.

### Model choice and cost

Prices per million tokens (input / output): Haiku 5.5 $0.10 / $0.50 (prompts up to 100K tokens; $0.50 / $2.50 above), Sonnet 5.5 $2 / $10, Opus 5.5 $4 / $20.

- Haiku 5.5 is the default for every node except the judge. It is 20 times cheaper than Sonnet 5.5.
- The judge runs on Sonnet 5.5: a stronger model checking a cheaper one, and not the same model marking its own work.
- The analyst keeps each request under 100K tokens (aggregated tool results, step cap), so Haiku stays on its lower price.
- Prompt caching on the fixed system prompt and tool definitions for every tool loop.
- Evaluation runs that do not need a live trace go through the Message Batches API (half price).
- Effort is set per node in config, starting at `low` for planner and writer and `medium` for the analyst and judge, and raised only where the eval shows a gain.

### Requests the planner must handle

The planner only has a real job if requests vary. The request set:

1. "Assess the indoor air quality risk for Care Home A this week and produce a report with recommended actions." (all rooms, all workers)
2. "Was the Lounge well ventilated at lunchtimes this week?" (one room, CO2 only, guidance needed)
3. "Is it a good day to open the windows in the lounge?" (outdoor data first, indoor current state, no weekly trend)
4. "Any sensor problems I should know about?" (device health only, no guidance)
5. "Compare the bedrooms overnight." (several rooms, one time window)

## The data analyst agent

### Tools

All tools are plain Python over the simulator's Kaiterra-compatible API. Tools return aggregates, never raw minute readings: a week is about 10,000 readings per parameter per room, which is too many tokens and invites the model to do arithmetic.

| Tool | Returns |
|---|---|
| `list_rooms()` | Rooms, device ids, which parameters each device reports |
| `summarise(room, param, start, end)` | Mean, median, p95, max, time of max, hours above each threshold, data coverage % |
| `daily_profile(room, param, start, end)` | Mean by hour of day across the period (shows lunchtime or night patterns) |
| `find_exceedances(room, param, threshold, min_minutes)` | Episodes above threshold: start, end, peak, duration |
| `get_window(room, param, start, end, group_by)` | Readings for a short window only (capped at 200 points) |
| `compare_rooms(param, start, end)` | The `summarise` figures side by side for every room |
| `device_status(room)` | Module health, last seen, gaps, module swaps, as the server reports them |
| `outdoor(start, end)` | Outdoor PM2.5, CO2 where available, temperature, humidity for the same period |

Every tool result gets an id (`ev_01`, `ev_02`, ...) and is stored in state.

### Output

```python
class Finding(BaseModel):
    room: str
    param: Literal["co2", "pm25", "pm10", "tvoc", "temp", "rh"]
    claim: str  # one sentence, figures allowed only if in evidence
    evidence: list[str]  # tool result ids the claim rests on
    cause: Literal["air", "sensor", "unclear"]
    severity: Literal["high", "medium", "low", "info"]
    confidence: Literal["high", "medium", "low"]


class AnalystResult(BaseModel):
    findings: list[Finding]
    rooms_checked: list[str]
    data_gaps: list[str]  # declared, not hidden
    stopped_reason: Literal["done", "budget", "error"]
```

### Rules in code, not in the prompt

- Budget: at most 20 tool calls and 3 minutes per run. On budget, the agent returns what it has with `stopped_reason="budget"` and the section is flagged.
- Each finding's figures must appear in the tool results it cites. The figure check rejects any finding that fails, and the analyst gets one re-prompt with the error.
- Thresholds live in `config/thresholds.yaml`, each with its source. The agent reads them through the tools; it does not pick its own.
- The agent cannot see the simulator's ground truth side channel. The client strips it.

### Baseline: fixed analyst

Same tools, called in a fixed order by code: `summarise` and `find_exceedances` for every room and parameter, `device_status` for every room, findings built from rules (exceedance means "air", device unhealthy means "sensor"). No LLM. This is what the agent is measured against.

## State and checkpointing

- State is a Pydantic model with one entry per section: `status` (`ok`, `retried`, `fallback`, `cached`, `low_confidence`, `missing`), `content`, `source`, `attempts`, `judge_score`.
- Sections are separate keys so the planner can re-run one without touching the others.
- Parallel fan-out uses `Send`; results merge through a reducer keyed by section.
- Checkpointer: `SqliteSaver` locally. Crash and resume is tested by killing the process mid-run and resuming the thread id.
- Requires `langgraph>=1.2` for per-node timeouts. Timed nodes must be async.

## Failure handling

A fault config (`config/faults.yaml` or `RISKCREW_FAULTS` env) turns faults on per node.

| Fault | Injected at | Detection | Recovery | In report |
|---|---|---|---|---|
| Worker timeout | Any worker | Node `TimeoutPolicy` | `RetryPolicy` with exponential backoff, then fallback | Section from fallback, flagged |
| Outdoor API error | Open-Meteo client | Exception at node | Last good response from the local cache | "Cached data from <date>" |
| Sensor API down | Kaiterra client | Exception at node | Retry, then the analyst section is marked missing | Section missing, declared at the top |
| Tool error inside the agent | One analyst tool | Tool returns an error result | The agent sees the error and works around it or declares the gap | Gap listed in `data_gaps` |
| Bad output | Analyst, writer | Pydantic validation or figure check fails | Re-prompt once with the error | Corrected, or flagged low confidence |
| Agent budget hit | Analyst | Step counter | Stop, return partial findings | Flagged as partial |
| Weak content | Any section | Judge score below threshold | Planner re-runs that section only | Improved section on second pass |
| Endless loop | Judge loop | Rejection counter | Hard stop after 2 rejections | Released with open issues listed |
| Crash mid-run | Process | Checkpoint | Resume from the failed node | Same report, no repeated work |

Built in to LangGraph: timeouts, retry with backoff, checkpoint and resume. Written here: fallbacks and cache, re-prompt on validation error, partial-section re-run, loop cap, figure check, fault injection.

## Data

### Indoor: virtual-kaiterra-sensor, unchanged

The simulator is used as it is. Its `vks serve` takes scenario files by path and serves one virtual Sensedge Mini per scenario through a Kaiterra-compatible API, so the week's scenarios live in this repo (`data/scenarios/`) and the simulator needs no change:

```bash
pnpm -s vks serve --key demo --scenario <riskcrew>/data/scenarios/care-week-lounge.json --scenario ...
```

Seven scenarios, all Mon 2026-11-02 00:00 to Mon 2026-11-09 00:00, rooms and meal times from the care home sim. The Lounge is also the dining room; there is no separate one.

| Scenario | Room | Planted issue |
|---|---|---|
| `care-week-lounge` | Lounge | CO2 above 1,500 ppm at every lunch (door shut from 11:50) and at no other time; toast at afternoon tea; a Thursday fry-up is the week's PM2.5 peak |
| `care-week-room1` | Room 1 | CO2 above 1,000 ppm for hours every night with the door shut |
| `care-week-room2` | Room 2 | None (control room) |
| `care-week-ensuite1` | En-suite 1 | Humidity above 70% after every morning shower |

Sensor-fault versions: the healthy scenario with only `device` added. The simulator keeps healthy readings in their spec envelope, so a sensor cannot drift into a false alarm; the faults it can produce are:

| Scenario | Fault |
|---|---|
| `care-week-room2-offline` | Network down for 20 hours; the last hour is backfilled, the rest is missing and must be declared |
| `care-week-lounge-module-swap` | Power cut and both modules swapped, with warm-up offsets |
| `care-week-room1-outliers` | Single readings far outside the envelope that are not in the air |

The simulator seeds jitter with the scenario id, so a fault version follows its healthy scenario's routine with slightly different numbers. `tests/test_scenarios.py` checks each planted issue and fault on the simulator's output when `VKS_DIR` points at a checkout (it skips otherwise).

The answer key (`eval/cases/*.yaml`) lists for each case the true issues (room, parameter, time window, cause) and the sensor faults, taken from the scenario files, the generated true air and the simulator's side channel.

### Outdoor: Open-Meteo

Air Quality and Weather APIs, free tier, no key. The report footer credits CAMS and Open-Meteo (CC BY 4.0). Every successful response is cached with its fetch time.

### Guidance: GuideSearch

`POST /ask {"question": ...}` returns `found`, `answer`, `sources`. The researcher's tool is `ask_guidance(question)`. The corpus covers HSE ventilation and CO2 monitors and UKHSA infection control. It has no PM2.5 or humidity guidance; those findings get "no guidance found in the indexed sources", which is the honesty case. Adding the WHO 2021 air quality guidelines to the corpus is a separate decision.

### Thresholds

`config/thresholds.yaml`, each value with its source:

- CO2: 800 ppm and 1,500 ppm (HSE, CO2 monitors page, in the GuideSearch corpus)
- PM2.5: 15 µg/m³ 24-hour mean (WHO 2021)
- Relative humidity: 40 to 60% band (CIBSE TM40:2020, dwellings; read through summaries)

## Evaluation

All runs log cost, latency, tool calls and retries per node.

### 1. Agent vs fixed analyst

Phase 3 showed that on the four cases so far the fixed analyst already finds every planted issue with no false alarms, so detection alone cannot show what the agent adds. The agent is measured on two things the fixed rules cannot do: answer different requests, and handle cases where the readings mislead.

**Harder cases.** Two new scenarios, in `data/scenarios/`:

| Scenario | What happens | What a good analyst does |
|---|---|---|
| `care-week-room3-drift` | A resident who stays in Room 3 with the door shut: CO2 between about 1,300 and 1,800 ppm all week. The sensor's automatic baseline correction, which assumes the room reaches outdoor air now and then, pulls the readings down about 50 ppm a day (accelerated from the real 8-day period so it shows within a week; about 250 ppm low by Sunday) | Reports the CO2 problem and warns that the readings are probably low, because the room never gets near outdoor CO2 |
| `care-week-lounge-offline-lunch` | The Lounge's sensor offline over Thursday's lunch (about 3.5 hours lost) | Says Thursday's lunch is unknown, not that it was fine |

**Requests.** Each case is also run with the five requests in "Requests the planner must handle", each with an expected answer derived from the answer keys and the outdoor data (`eval/requests.yaml`):

| Request | Expected answer (checked in code where it is structured) |
|---|---|
| Full weekly report | Every issue and declared gap, as now |
| Lounge at lunchtimes | Lounge CO2 above 1,500 ppm on each lunch day with figures; nothing about other rooms |
| Open the Lounge windows, Thu 5 Nov 14:00 | Yes or no, from the outdoor PM2.5 that hour against indoor PM2.5 and CO2, citing the outdoor figure |
| Sensor problems | The rooms with sensor faults in the case and what each fault is; no air findings |
| Bedrooms overnight | Room 1 above 800 ppm every night, Room 2 below, with figures |

**Scoring.** Structured parts in code: the rooms, parameters, days and yes/no verdicts the answer gives, against the expected answer (recall, plus precision for scoped requests, so answering the whole report to a one-room question scores low). Free-text parts, such as whether a cause is explained or a warning given, by the judge against a per-request rubric. The judge is itself checked (eval 3) before its scores are used.

| Metric | How |
|---|---|
| Issue recall and day recall | As in phase 3, on every case |
| False alarms | Air findings with no matching issue |
| Request precision | Share of the answer's findings that are in the request's scope |
| Verdict accuracy | Yes or no answers against the expected answer |
| Misleading readings | Drift case: warning given; offline case: Thursday lunch called unknown |
| Figure accuracy | Share of figures that pass the figure check |
| Cost, latency, tool calls | Per run |

The fixed analyst is run on the same cases and requests. It ignores the request, so it is expected to lose on precision and verdicts and to miss the drift warning; that is the gap the agent has to show, at a cost worth paying.

### 1b. Analyst model

The agent analyst on Haiku 5.5 and on Sonnet 5.5, same cases and seeds: the eval 1 metrics plus cost per run. This decides whether Sonnet is worth it for the analyst; Haiku stays unless Sonnet clearly finds more issues or gets the cause right more often.

### 2. Recovery

Each fault in the table, switched on alone, on the clean case, 3 runs each: report produced (yes/no), issue recall compared with no fault, flags correct, extra cost and latency.

### 3. Judge check

Take clean reports and inject known defects: a wrong figure, a missing section, a recommendation with no citation, a data gap removed. Measure how many defects the judge catches and how many clean reports it rejects.

### 4. End to end

The five requests on the clean case: did the planner pick the right rooms, parameters and workers (checked against expected plans written by hand).

## Stack

Python 3.12, uv, `src/riskcrew` package, pytest. LangGraph (>=1.2), langchain-anthropic, Pydantic, pandas, httpx, LangSmith, FastAPI, Streamlit. Claude Haiku 5.5 and Sonnet 5.5. Tests run with a fake LLM and recorded HTTP responses, so CI needs no keys.

## Repo layout

```
src/riskcrew/
  graph.py            graph, nodes, policies
  state.py            state and section models
  planner.py
  analyst/            agent.py, baseline.py, tools.py
  researcher.py
  outdoor.py
  writer.py
  judge.py
  figure_check.py
  faults.py
  clients/            kaiterra.py, open_meteo.py, guidesearch.py
  api.py              FastAPI: POST /runs, GET /runs/{id}
app/streamlit_app.py  normal vs fault run side by side
config/               thresholds.yaml, faults.yaml, rubric.yaml
eval/                 cases/ and keys/ (answer keys); code in src/riskcrew/evaluation/
results/              committed eval outputs
docs/                 plan.md, decisions.md
tests/
```

## Phases

Each phase ends with tests passing and a short entry in `docs/decisions.md`.

| # | Phase | Done when |
|---|---|---|
| 0 | Care home week scenarios | Done 2026-12-02: seven scenario files in `data/scenarios/`, served by the unchanged simulator; planted issues tested. Answer key files come with phase 3 |
| 1 | Skeleton | uv project, state models, graph with stub nodes, SqliteSaver, CI green. Done 2026-12-02; the fake LLM moves to the first phase with an LLM node |
| 2 | Clients | Done 2026-12-02: Kaiterra, Open-Meteo (with cache) and GuideSearch clients, tested against recorded responses |
| 3 | Fixed analyst and scoring | Done 2026-12-02: fixed analyst, simple writer, figure check, answer keys and `riskcrew eval run` scoring issue recall, false alarms, day recall and declared gaps. First end-to-end report. The baseline scores 5 of 5 with no false alarms on every case (see decisions.md) |
| 4a | Harder eval set | Done 2026-12-02: the drift and lunchtime-outage scenarios with answer keys, `eval/requests.yaml` with expected answers, code scoring of recall, precision and verdicts; the fixed analyst scored on every case and request |
| 4 | Agent analyst | Done 2026-12-02: Haiku 5.5 with nine tools, a code-controlled loop (budget, figure check with one resubmit), eval run on every case and request. Better than the fixed analyst on every scoped request, worse on the full report (budget runs out), so the full report goes to the fixed analyst and questions to the agent (`--analyst hybrid`); see decisions.md |
| 6 | Faults | Done 2026-12-02: every fault injectable from config, fallbacks (cached outdoor data, fixed analyst for the agent), crash and resume from the CLI, recovery eval (`riskcrew eval faults`): all 12 runs produced a report and recovered as described. Weak content and the rejection cap wait for the judge (phase 5) |
| 7 | Interface and write-up | Done 2026-12-02: Streamlit side by side (a normal run and a fault run), FastAPI, LangSmith traces with screenshots, README with the graph, results tables and fault instructions |
| 5 | Planner, researcher, judge | Done 2026-12-02: LLM planner (replaces the router), GuideSearch researcher (no agent), LLM writer, Sonnet judge with the re-run loop. Planner check 15 of 15, judge check 33 of 33. Not done, for lack of API credit: the full-pipeline re-run of the analyst and recovery evals, and the judge-scored parts of eval 1 |

Phases run in the order of the table. Phase 3 comes before the agent so there is a working report and a score to beat. Phases 6 and 7 come before 5 because the main thing this project has to show is a live run with a fault switched on, the recovery visible in the trace and the report. Getting that working early matters more than the remaining LLM nodes, which can then replace their stubs inside a pipeline that already demonstrates it.

## Open questions

1. Whether to add PM2.5 guidance to the GuideSearch corpus or keep the gap as the honesty case.
