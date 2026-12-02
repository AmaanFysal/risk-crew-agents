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
