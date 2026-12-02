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
