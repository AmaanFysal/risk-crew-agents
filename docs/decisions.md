# Decisions

What was decided at each phase and why. The plan is in [plan.md](plan.md).

## Phase 1: skeleton (2026-12-02)

- **No merge node.** Workers write their section into a `sections` dict whose reducer merges by section name. A merge node would only copy state.
- **Retry only what can recover.** Workers retry on `ConnectionError` and LangGraph's `NodeTimeoutError`, three attempts with exponential backoff and jitter. A `ValueError` or other bug fails at once, since another attempt gives the same result. LangGraph's default predicate does not retry `RuntimeError` or `OSError`, so the predicate is set explicitly.
- **Injected faults are `ConnectionError`s.** The `error` fault stands in for a failed upstream call, so it goes through the same retry path a real one would. The `timeout` fault hangs until the node's timeout cancels it.
- **A worker that runs out of retries does not fail the run.** Its error handler records the section as `missing` with the reason, and the writer declares the gap in the report.
- **Rejection cap.** `max_rejections: 2` means the second rejection releases the report with its open issues listed, so there is at most one re-plan. The brief's "hard stop after 2 rejections" is read this way.
- **Workers are async.** LangGraph 1.2 supports per-node timeouts only on async nodes.
- **No fake LLM yet.** The stubs make no LLM calls, so the fake LLM arrives with the first real LLM node.

## Phase 0: care home week scenarios (2026-12-02)

- **Scenarios live here, the simulator is unchanged.** `vks serve --scenario` takes a file path, so the seven week-long scenarios are in `data/scenarios/` and the simulator is used as it is. They were first written as a change to the simulator repo (PR #4 there); that PR was closed because the simulator did not need to change.
- **No dining room.** The care home's Lounge is its day room and dining room, so the lunchtime CO2 problem is in the Lounge. Lunch times come from the care home sim (residents arrive from 11:50, lunch 12:15 to 13:30).
- **No false-alarm drift.** The simulator keeps healthy readings within the sensor's spec envelope by design, so the sensor faults are the ones it can produce: going offline, a module swap with warm-up, and outliers.
- **Tuned for margin.** The Lounge runs at 0.4 air changes an hour with a relative helping at lunch, and the bedrooms at 0.25, so the planted issues hold across six seeds (lunch above 1,500 ppm for 21 to 55 minutes a day; Room 1 above 1,000 ppm for 3 to 7.7 hours a night).
- **Planted issues are tested against the simulator** when `VKS_DIR` is set; CI runs only the structure tests, since it has no simulator checkout.

## Phase 2: clients (2026-12-02)

- **Two kinds of failure.** Every client raises `UpstreamUnavailable` (a `ConnectionError`) for timeouts, refused connections and 5xx, which the graph retries, and `UpstreamRejected` for 4xx, which it does not: a bad key or an unknown device fails the same way every time.
- **History pages are followed in the client.** The Kaiterra API pages back through time at 1,440 points per series; the client follows `_links.next`, adds the key the link leaves out, and merges and sorts the points. A cap of 100 pages stops a bad link looping. The first version passed the key as `params`, which httpx uses to replace the link's whole query string, so it fetched the first page forever; a test now covers it, and a raw week from the running simulator comes back as 10,080 points over 7 pages.
- **Pipeline names for readings.** `rco2`, `rpm25c` and so on become `co2`, `pm25`, matching the scenarios and thresholds. The simulator reports TVOC as both `tvoc` and `rtvoc`; the client keeps one.
- **The outdoor cache lives in the client, the fallback decision in the graph.** `fetch()` saves every good response with its fetch time; `cached()` returns it marked as cached. Which to use when the API is down is the outdoor node's job (phase 6).
- **GuideSearch "not found" is an answer, not an error.** `found: false` comes back as a normal result, so the researcher can declare the gap.
- **Location.** London, because the care home sim uses London weather.
- **Recorded responses** are real (tests/fixtures/README.md). The GuideSearch ones cost two answer calls, about $0.03.

## Phase 3: fixed analyst and scoring (2026-12-02)

- **One set of rules, two uses.** `rules.py` defines the issues (CO2 above 1,500 ppm for 15 minutes; above 800 ppm for an hour without reaching 1,500; PM2.5 daily mean above 15 µg/m³; humidity above 60% for 15 minutes). The answer keys apply them to the true air, the fixed analyst to the sensor's readings. The minimum lengths keep single readings, such as the outliers, from counting.
- **Answer keys are generated and committed.** `riskcrew eval keys` runs the simulator's generator with the seed `vks serve` uses (the scenario id) and writes `eval/keys/`. Scoring then needs no simulator. The keys also hold incidental issues the true air contains, such as the Lounge passing 800 ppm at supper.
- **Scoring.** An issue is found when a finding names its room, parameter and level with cause "air"; day recall is the share of its days named; any other air finding is a false alarm. A lost-data fault counts as declared when the analyst lists a gap for the room.
- **Findings cite evidence.** Each finding lists the ids of the computed results behind it, and the figure check confirms every number in the claim appears in them (dates, times and parameter names are skipped). A finding that fails marks the indoor section low confidence. The fixed analyst passes by construction; the check is there for the agent.
- **The handshake time is not a restart time.** The API's handshake changes on a power-on and on a network reconnect, so the analyst says "last connected (a restart or reconnection)".
- **The writer adds no figures.** Each worker writes its own section from its own evidence; the writer joins them and declares gaps. An LLM writer comes in phase 5.
- **Result: the baseline is near perfect on these cases.** It finds 5 of 5 issues with no false alarms in all four cases, declares Room 2's 19-hour gap, and notes the Lounge sensor's restart. The one miss is in the module-swap case: the Lounge's supper CO2 only just passes 800 ppm (peaks of 870 to 910), and after the swap two of those evenings read below it, so day recall for that issue is 0.67. Detection on these cases is mostly a solved problem for fixed rules, because the keys come from the same rules and the sensor's error is small. Phase 4 has to be judged on what the rules cannot do (see the plan's open questions).
