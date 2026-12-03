# Interfaces

[Home](Home.md)

All three interfaces call the same function, `demo.run_pipeline`, which also handles the crash fault by resuming the run from its checkpoint, so a caller always gets a report.

## Before running anything

- The virtual sensor serving the care home week on port 8790, from a checkout of [virtual-kaiterra-sensor](https://github.com/AmaanFysal/virtual-kaiterra-sensor). The README has the command.
- For the Claude nodes, `ANTHROPIC_API_KEY` in `.env` (see `.env.example`).
- For the guidance section, GuideSearch running on port 8000.

Without the key and GuideSearch, `--analyst baseline` still writes the report from the rules and declares the guidance missing. Without the simulator, `--stub` runs the graph on stand-in nodes.

## Command line

```bash
uv run riskcrew run --analyst hybrid
RISKCREW_FAULTS="outdoor=error" uv run riskcrew run --analyst hybrid
```

It prints the report, its flags and the run log (failures, fallbacks, re-plans, the release). Each run has a thread id and is checkpointed, so `--resume --thread-id <id>` finishes one that stopped.

## Side-by-side view

`uv run streamlit run app/streamlit_app.py` runs the same request twice, once normally and once with a chosen fault, and puts the two reports next to each other. Each side shows:

- every section's status as a coloured chip
- the report's flags, such as "outdoor: cached (... cached data fetched Wed 2 Dec 16:26 UTC)"
- time and cost
- the report itself, and the run log

At the top it says whether the simulator is reachable and whether an API key is set, and offers the fixed analyst when there is no key. The request list is the five eval requests. Streamlit's light theme is pinned in `.streamlit/config.toml`; without it, a browser in dark mode drew Streamlit's dark widgets under the page's light background and the title came out almost invisible.

## HTTP API

```bash
uv run uvicorn riskcrew.api:app --port 8100
```

| Endpoint | Does |
| --- | --- |
| `POST /runs` | Takes a request, an analyst (`baseline`, `agent` or `hybrid`) and faults; runs the pipeline to the end and returns the report, each section's status, source and note, the flags, the run log, time and cost |
| `GET /runs/{thread_id}` | A finished run's saved state, read from the checkpoint |
| `GET /health` | `{"status": "ok"}` |

A bad fault mode gives a 422 and an unknown run a 404. A run takes from a few seconds (fixed analyst) to about a minute (the agent on a question), and the endpoint waits for it.

## LangSmith traces

With `LANGSMITH_TRACING=true`, `LANGSMITH_API_KEY` and `LANGSMITH_PROJECT` in `.env`, every run is traced:

- LangGraph traces the nodes, including each retry and error handler
- every Claude call, through a client wrapped by `langsmith.wrappers.wrap_anthropic` (`llm.py`), with model, tokens and time
- every agent tool call, as its own tool run

Runs are named after their fault ("riskcrew outdoor=error", "riskcrew normal run") and tagged with the analyst and fault, with the thread id and request as metadata, so a fault run and its normal run sit next to each other in the project. Without the keys, nothing changes.

The README has two trace screenshots: the outdoor API failing, and the agent answering a sensor question. A tool call that fails inside the agent shows as a failed tool run, while the agent's own run stays green because it carried on; a test in `test_agent.py` checks this.
