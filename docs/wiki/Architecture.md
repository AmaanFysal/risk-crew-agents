# Architecture

[Home](Home.md)

## Overview

```mermaid
flowchart TB
    subgraph Data["Data sources"]
        SIM[virtual Kaiterra sensor<br/>vks serve] --> KAI[clients/kaiterra.py]
        OM[Open-Meteo] --> OMC[clients/open_meteo.py<br/>+ cache]
        GS[GuideSearch /ask] --> GSC[clients/guidesearch.py]
    end

    subgraph Graph["graph.py"]
        P[planner.py] --> A[analyst<br/>analyst/baseline.py or analyst/agent.py]
        P --> G[researcher.py]
        P --> O[outdoor]
        A --> W[report_writer.py]
        G --> W
        O --> W
        W --> J[judge.py]
        J --> GATE{gate}
        GATE -- rejected --> P
    end

    KAI --> A
    OMC --> O
    OMC --> A
    GSC --> G
    GATE -- released --> R[Report with flags]
    R --> CLI[cli.py]
    R --> UI[app/streamlit_app.py]
    R --> API[api.py]
```

`nodes.py` builds the real nodes around the clients. `stubs.py` holds stand-ins with fixed output and no network calls, which the graph tests and `riskcrew run --stub` use.

## One run, end to end

1. **Planner.** One Claude Haiku call reads the request and returns a plan: full report or question, which sections (indoor always; guidance and outdoor if the answer needs them), the rooms and parameters in focus, and up to four questions for GuideSearch. Without a key, or if the call fails, the plan is the full report.
2. **Workers, in parallel.** The planner fans out with LangGraph's `Send`, one task per section.
   - The analyst reads the sensor API. A full report goes to the fixed analyst; a question goes to the Claude agent.
   - The researcher asks GuideSearch the plan's questions.
   - The outdoor worker fetches the week's outdoor air and weather.
3. **Merge.** There is no merge node. Each worker writes its section into a `sections` dict whose reducer merges by section name, so one section can be rebuilt without touching the others.
4. **Writer.** Puts the sections together and, with Claude, adds a summary and recommended actions citing the guidance.
5. **Judge.** Claude Sonnet scores the report and names sections to redo.
6. **Gate.** Releases the report, sends the failed sections back to the planner with feedback, or after the second rejection releases it with the open issues listed.

Every worker has a time limit per attempt, three attempts with exponential backoff, and an error handler that runs once retries are spent: a fallback if the worker has one, otherwise the section is declared missing. See [Faults and recovery](Faults-and-recovery.md).

## State

`state.py` holds the graph state. The parts that matter:

| Key | What it is |
| --- | --- |
| `plan` | Request, period, kind, sections, sections to run this pass, focus, guidance questions, judge feedback |
| `sections` | One `Section` per name: status (`ok`, `cached`, `fallback`, `low_confidence`, `missing`), text, source, a note when not plain ok, and structured data |
| `report` | The text, the sections it covers, and its flags |
| `verdict` | The judge's scores, failed sections and feedback |
| `events` | The run log: failures, fallbacks, re-plans and the release, appended by every node |

Runs are checkpointed to SQLite (`.checkpoints/riskcrew.sqlite`). The state types are registered with LangGraph's serializer, which otherwise warns that it will stop loading them.

## Modules

| Module | Role |
| --- | --- |
| `graph.py` | The graph, retry and timeout policies, error handlers with fallbacks, the gate, the checkpointer |
| `nodes.py` | Real nodes built around the clients, and the in-node faults |
| `planner.py` | The planner node and the default plan |
| `analyst/baseline.py` | The fixed analyst |
| `analyst/agent.py`, `analyst/tools.py`, `analyst/system_prompt.md` | The Claude agent, its nine tools and its prompt |
| `analyst/models.py` | Findings, evidence and the analyst result |
| `researcher.py` | Questions to GuideSearch, numbered G1, G2, ... |
| `writer.py`, `report_writer.py` | The plain writer, and the Claude writer that falls back to it |
| `judge.py` | The Sonnet judge and the code checks around it |
| `rules.py` | Thresholds and the rules that turn a time series into issues |
| `figure_check.py` | Checks every figure against the evidence it cites |
| `faults.py`, `config.py` | Fault switches and settings |
| `clients/` | Sensor API, Open-Meteo and GuideSearch clients |
| `evaluation/` | Answer keys, scoring, the eval runner, the recovery eval and the planner and judge checks |
| `demo.py`, `api.py`, `cli.py`, `llm.py` | One run with its outcome, the HTTP API, the command line, the traced Claude client |

## Commands

| Command | What it does |
| --- | --- |
| `riskcrew run [--analyst baseline\|agent\|hybrid] [--stub]` | One report in the terminal |
| `riskcrew run --resume --thread-id <id>` | Finish a run that stopped, from its checkpoint |
| `riskcrew eval keys --vks-dir <dir>` | Answer keys from the simulator's true air |
| `riskcrew eval run --vks-dir <dir> --analyst <kind>` | Every case and request, scored |
| `riskcrew eval faults --vks-dir <dir>` | Each fault on its own |
| `riskcrew eval checks --vks-dir <dir>` | Planner and judge checks |

`--analyst hybrid` is the one to use: rules for the full report, the agent for questions, and the Claude planner, writer and judge. `baseline` needs no API key.

## Files

| Path | Contents |
| --- | --- |
| `config/` | `pipeline.yaml` (timeouts, retries, judge threshold), `models.yaml`, `faults.yaml`, `rubric.yaml`, `thresholds.yaml`, `sources.yaml` |
| `data/scenarios/` | The nine week-long scenarios |
| `eval/cases/`, `eval/keys/`, `eval/requests.yaml` | Cases, answer keys and the request set |
| `results/` | Every eval run that is reported, including the earlier rounds |
| `tests/fixtures/` | Recorded responses from the three services |
