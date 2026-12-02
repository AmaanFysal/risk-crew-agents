# Faults and recovery

[Home](Home.md)

Surviving a failed worker is what this project is about, and it has to be something you can watch happen, not just a claim. Every fault below can be switched on from `config/faults.yaml` or the `RISKCREW_FAULTS` environment variable, for example `RISKCREW_FAULTS="outdoor=error,analyst=bad_output"`. Each switch accepts only the modes it supports, so a typo fails at start-up rather than doing nothing.

## The switches

| Switch | Modes | How it is injected |
| --- | --- | --- |
| `outdoor` | `error`, `timeout` | The node raises a connection error, or hangs until its time limit, on every attempt |
| `researcher` | `error`, `timeout` | As above |
| `analyst` | `error`, `timeout` | As above |
| `analyst` | `bad_output` | One finding gets a figure that is in no evidence ("It peaked at 9999 ppm.") |
| `sensor_api` | `down` | The analyst is pointed at port 9 on localhost, where nothing listens, so the connection is really refused |
| `agent_tool` | `error` | The agent's `device_status` tool raises the same error a failing API would |
| `writer` | `crash` | The run dies after the workers finish, as if the process were killed |

Where possible the fault is real rather than simulated: a refused connection rather than an exception raised in the node.

## What the pipeline does

**Time limits.** 240 seconds per attempt for the analyst (the agent takes about a minute on a question), 20 for outdoor, 60 otherwise. LangGraph only supports per-node timeouts on async nodes, so every worker is async.

**Retries.** Three attempts with exponential backoff and jitter, but only for failures that can recover: connection errors and timeouts. A bug, such as a `ValueError`, fails at once, since another attempt would give the same result. LangGraph's default does not retry `RuntimeError` or `OSError`, so the rule is set explicitly. The clients follow the same split: `UpstreamUnavailable` (unreachable, timed out, 5xx) is a `ConnectionError` and is retried, `UpstreamRejected` (4xx: a bad key, an unknown device) is not.

**Fallbacks.** Once retries are spent, the node's error handler runs. LangGraph runs async error handlers, so a fallback can do real work:

- **Outdoor**: the last good Open-Meteo response for the period, marked cached with when it was fetched. With no cache, the section is declared missing.
- **Analyst**: when the agent fails, the fixed analyst answers instead, marked as a fallback.
- **Others**: the section is declared missing, with the reason.

If a fallback fails too, the section is declared missing with both reasons.

**Bad output.** From the agent, the figure check sends the answer back once and drops what still fails. From the fixed analyst, the section is marked low confidence.

**The LLM nodes.** A failed planner call means the default full-report plan. A failed writer call means the plain report, flagged. A failed judge call means the report goes out marked not reviewed.

**The judge loop.** A section the judge fails is sent back to its worker with feedback. The second rejection releases the report with the open issues listed, so there is at most one re-plan.

**Crash and resume.** Every run is checkpointed. After the `writer=crash` fault, the command line prints the command that finishes the run:

```bash
uv run riskcrew run --resume --thread-id <id> --analyst hybrid
```

The resumed run reuses the workers' checkpointed results instead of running them again.

## The recovery eval

`riskcrew eval faults` switches each fault on alone and runs the whole pipeline on the simulator, after a reference run with no fault, which also fills the outdoor cache as a normal earlier run would. The timeout runs shorten the time limit to 5 seconds so they finish in seconds. From `results/faults/`, one run each, about two minutes and $0.01 in all:

| Fault | Request | Indoor | Outdoor | Guidance | What happened |
| --- | --- | --- | --- | --- | --- |
| none (reference) | full report | ok | ok | ok | |
| outdoor API error | full report | ok | cached | ok | Cached data, with when it was fetched |
| outdoor API timeout | full report | ok | cached | ok | The same, after three timed-out attempts |
| sensor API down | full report | missing | ok | ok | Declared missing, with the reason and the failed fallback |
| sensor API down | lunch question | missing | ok | ok | The agent and its fallback both fail; declared |
| analyst error | lunch question | fallback | ok | ok | The fixed analyst answered: recall 1.00, precision drops from 1.00 to 0.40 |
| analyst timeout | lunch question | fallback | ok | ok | The same |
| analyst bad output | lunch question | ok | ok | ok | The figure check caught 9999 and the resubmit fixed it |
| analyst bad output | full report | low confidence | ok | ok | Flagged |
| agent tool error | sensor question | ok | ok | ok | Found the sensor problem anyway and said which checks it could not make |
| researcher error | full report | ok | ok | missing | Declared |
| crash, then resume | full report | ok | ok | ok | Same indoor section as the reference, workers not re-run |

Every run produced a report. This eval ran before the LLM planner, writer and judge existed; re-running it on the full pipeline was cut short (below).

## A real outage

Partway through that re-run, the Anthropic credit behind the API key ran out. From the second case on, every Claude call returned 400 ("Your credit balance is too low"), and GuideSearch, which uses the same key, returned 502. Nothing was switched on; it was a real outage of every LLM-backed part at once.

All 27 runs still produced a report. The planner fell back to the full-report plan, the writer to the plain report with the reason flagged, the judge released each report marked not reviewed, guidance was declared missing, and the fixed analyst still found 5 of 5 issues on the full reports. The run's summaries are in `results/no-credit/`. As a measure of phase 5 the run is useless, so its numbers were not kept as results; as a test of the fallbacks it was the most convincing run of the project.

## In the traces

With LangSmith set up, a fault shows up in the trace as repeated attempts of the node followed by its error handler, and in the run's events as `failed`, `fallback`, `released`. The README has a screenshot. One gap: a tool that fails inside the agent shows as a successful step, because the error is caught and returned to the model before the trace sees it.
