# Analysts

[Home](Home.md)

There are two analysts and the pipeline uses both. The fixed analyst writes the full weekly report; the Claude agent answers questions. That split came out of the evaluation, not the original plan, which had the agent do everything.

## The fixed analyst

`analyst/baseline.py`, no LLM. For each room it reads a week of 1-minute readings from the sensor API (seven pages of 1,440 points per parameter), applies the [rules](Answer-keys-and-scoring.md), and writes one finding per issue:

> CO2 above 1500 ppm for 15 minutes or more 7 times on 7 days (286 minutes in all), peaking at 1942 ppm.

It also reports two kinds of sensor finding: gaps of more than an hour in the data, which go into the declared data gaps, and the device's last connection time if it falls inside the week. That time changes on a power-on and on a network reconnect, so the finding says "a restart or reconnection" rather than guessing which.

## The agent

`analyst/agent.py`: Claude Haiku 5.5 with tools, in a loop written out in code rather than the SDK's tool runner, because the rules have to hold whatever the model does.

### Tools

All nine are plain Python over the sensor API and Open-Meteo (`analyst/tools.py`). None returns raw minute readings; a week is about 10,000 readings per parameter per room, which is too many tokens and invites the model to do arithmetic.

| Tool | Returns |
| --- | --- |
| `list_rooms` | Rooms, the period and the parameters |
| `summarise` | Mean, median, 95th percentile, max and min with times, and coverage, for a room and parameter |
| `daily_summary` | Mean, min and max for each day |
| `daily_profile` | The mean for each hour of the day across the week, which shows lunchtime and overnight patterns |
| `find_exceedances` | Episodes above a threshold lasting a minimum time: count, days, total minutes, peak, and each episode |
| `get_window` | Readings for a short window, averaged per step, at most 200 points |
| `compare_rooms` | The `summarise` figures for every room |
| `device_status` | Last connection, modules, and gaps of more than an hour |
| `outdoor` | Outdoor air and weather, hourly for windows up to 48 hours, daily otherwise |

Each room's week is fetched once and reused across calls. Every result is stored as evidence with an id (`ev_01`, `ev_02`, ...), and the model has to cite those ids.

### The loop

- A budget of 20 tool calls. Calls past it get an error result telling the model to submit.
- The answer comes through a strict `submit` tool: a short answer, an optional yes/no verdict, findings and data gaps. Each finding has a room, a parameter, a claim, the evidence ids it rests on, a cause (air, sensor or unclear), a severity and the days it covers.
- If the model stops without submitting, it gets one nudge.
- A tool that fails comes back to the model as an error result, so it can work around it and say what it could not check.
- Usage is added up per run and priced per model.

The system prompt (`analyst/system_prompt.md`) gives the thresholds and their sources, how each kind of sensor fault shows up in the data, and the rules for the answer: keep to the request, every figure from a tool result, every problem filed as a finding.

## The figure check

`figure_check.py` takes every number in a claim and looks for it in the evidence the claim cites, rounded to the number's own decimal places. Dates, clock times and parameter names (CO2, PM2.5) are skipped. The thresholds and the rules' minimum durations are known figures that need no evidence.

On `submit`, any failure goes back to the model once with the list of problems. Findings that still fail are dropped, and the indoor section is marked low confidence. The agent's short answer is checked the same way against all the evidence.

The first version of the check was the biggest single reason the agent looked bad. See [Engineering problems](Issues-log.md), item 9.

## Routing

The agent spends its 20 tool calls before it has checked every room and parameter of a full report: every full report in the phase 4 eval used 19 or 20. On questions it does much better than the rules. So a full report goes to the fixed analyst and a question to the agent. The planner makes that call now and routed all 15 eval requests correctly; in phase 4 a single cheap Haiku call did the same job, also 15 of 15.

If the agent fails on a question, the fixed analyst answers instead and the section is marked as a fallback.

## How they compare

The fixed analyst and the agent on their own are from the phase 4 eval; the last column is the finished pipeline, with the planner routing each request and the writer and judge in place. One run each:

| Request | Fixed analyst | Agent alone | Finished pipeline |
| --- | --- | --- | --- |
| Full weekly report, 6 cases | recall 0.80 to 1.00 | recall 0.20 to 0.80 | recall 0.80 to 1.00, precision 1.00 |
| Lounge at lunchtime, 2 cases | precision 0.40 to 0.67 | recall 1.00, precision 1.00 | recall 1.00, precision 1.00 |
| Sensor problems, 5 cases | finds 3 of 5; misses the outliers and the drift | finds 5 of 5 | finds 4 of 5 (missed Room 1's outliers this run), precision 1.00 |
| Open the windows now? | no answer | right ("yes") | right ("yes") |
| Bedrooms overnight | precision 0.20 | precision 0.50 | recall 1.00, precision 1.00 |
| Cost per request | free | $0.002 to $0.012 | $0.06 to $0.07 for a full report, $0.01 to $0.05 for a question |

The planner sent all 15 requests the right way. The finished pipeline costs more per request than the agent alone because it includes GuideSearch's answers and the Sonnet judge. The missed outliers are the run-to-run variation described under [Results and limits](Results-and-limits.md): the agent found them in both earlier runs.

The agent got there in three runs. The first showed it filing problems in its answer but not as findings, and judging sensor events harmless; a prompt change for those two rules made no clear difference on its own; then logging the figure check's complaints showed most failures were the checker's fault. The prompt was adjusted on the same cases it is scored on, which flatters the agent.
