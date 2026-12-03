# Testing

[Home](Home.md)

## Unit tests

121 tests, run with `uv run pytest` and on every push by [GitHub Actions](https://github.com/AmaanFysal/risk-crew-agents/blob/main/.github/workflows/tests.yml) together with `ruff`. None of them call the Anthropic API or need a network connection.

| File | Tests | Covers |
| --- | --- | --- |
| `test_graph.py` | 9 | A normal run, injected errors and timeouts, retry counts, no retry for bugs, re-running only the rejected section, the rejection cap, resuming after a crash |
| `test_config.py` | 5 | Fault switches from the file and the environment, unknown switches and modes rejected |
| `test_clients.py` | 20 | The three clients against recorded responses: history pages, error types, the outdoor cache, GuideSearch answers that are not found |
| `test_scenarios.py` | 23 | The scenario files, and each planted problem and fault on the simulator's output |
| `test_analysis.py` | 17 | The rules, the fixed analyst and its low-reading warning, the figure check, scoring of issues, requests, drift warnings and declared gaps |
| `test_agent.py` | 15 | The agent loop with a scripted model: budget, resubmit, dropped findings, tool errors, refusals, markup leaked into the answer, the tools themselves, and failing tools traced as errors |
| `test_faults.py` | 11 | Fallbacks in the graph, the outdoor cache fallback, crash and resume, bad output, a failing tool |
| `test_phase5.py` | 17 | The planner, researcher, writer and judge with fake models, including their fallbacks and the writer's own action numbers |
| `test_api.py` | 4 | The HTTP API |

Nine of the scenario tests need the simulator. They run when `VKS_DIR` points at a checkout of it and skip otherwise, so CI runs the other 112.

The LLM nodes are tested with fakes that return what the Anthropic SDK returns: content blocks, a stop reason and usage for the agent; a parsed output and usage for the structured calls. That covers the parts most likely to break, such as the budget, the resubmit after a failed figure check, and every fallback, without cost or flaky calls.

One test was wrong rather than the code. The scripted model kept a reference to the message list it was given, and the loop keeps appending to that list, so every request looked like the last one. It now copies the list as sent.

## Recorded responses

`tests/fixtures/` holds real responses saved on 2 December 2026: the simulator serving three of the scenarios, GuideSearch answering a question it covers and one it does not, and Open-Meteo for the real week. `tests/fixtures/README.md` says where each came from. The two GuideSearch answers cost about $0.03. The pagination test uses small pages written by hand, because a recorded week of raw readings is several hundred kilobytes.

## Checking changes beyond unit tests

**Against the simulator.** Each client was tried against a running simulator, not just fixtures. That is how the pagination bug in [Engineering problems](Issues-log.md) was confirmed fixed: a raw week came back as 10,080 points over seven pages.

**End to end.** The command line, the view and the API were run on the simulator with and without faults, including a crash followed by a resume.

**Evaluations.** Changes to the analysts and the LLM nodes were judged by re-running the evals and reading the individual answers that changed, not only the totals. Most of what is known about why something failed came from reading those answers and, for the agent, from logging the figure check's complaints.

**Exit codes.** One run of the judge check went ahead with three failing unit tests and two lint errors, because piping pytest into `tail` hides its exit code. The judge code had not changed after that point, so the results stood, but checks are now run without a pipe.
