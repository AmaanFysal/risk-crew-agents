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

## Phase 4a: harder eval set (2026-12-02)

- **Two harder scenarios.** `care-week-room3-drift`: a resident who stays in Room 3 with the door shut, so CO2 sits around 1,300 to 1,800 ppm and the sensor's automatic baseline correction (shortened from 8 days to 24 hours so it shows within a week) pulls the readings down about 50 ppm a day. True CO2 is above 1,500 ppm on 7 days for 3,108 minutes; the readings show 5 days and 962 minutes. `care-week-lounge-offline-lunch`: the Lounge sensor offline on Thursday from 11:00 to 15:30, which loses that lunch.
- **Five requests with expected answers** (`eval/requests.yaml`): the full report, the Lounge at lunchtimes, whether to open the Lounge windows at Thu 14:00, sensor problems, and the bedrooms overnight. The windows answer is "yes": outdoor PM2.5 that hour was 11.1 µg/m³ with no rain, against 76.5 µg/m³ and 1,184 ppm CO2 in the Lounge after Thursday's fry-up.
- **Scored in code where the answer is structured.** Recall of the in-scope issues from the answer keys (filtered by room, parameter and a clock-time window), precision as the share of findings in scope, and the yes/no verdict. Free-text parts (a cause explained, a warning given) wait for the judge in phase 5.
- **What the fixed analyst scores.** It still finds every issue except where the data is lost (the Lounge's Thursday PM2.5 in the outage case), but because it ignores the request its precision on scoped questions is 0.17 to 0.67, it gives no verdict to the windows question, and it misses the outlier and drift sensor problems entirely (sensor recall 0 on those cases). These are the gaps the agent has to close.
- **Phases reordered.** After the agent (phase 4), the fault demo (6) and the interface and write-up (7) come before the planner, researcher and judge (5), so the brief's main demo works early and the project stays a fault-tolerant pipeline first.

## Phase 4: agent analyst (2026-12-02)

- **Claude Haiku 5.5 with nine tools** over the sensor API and Open-Meteo, a strict `submit` tool, and a loop written out in code (not the SDK's tool runner) so the rules hold whatever the model does: 20 tool calls, refused calls after that, a nudge if it stops without submitting, and the figure check on submit with one chance to fix. The answer text is figure-checked too. Effort `medium`.
- **First live run failed on a schema 400** (an enum next to a nullable type); the analyst section was marked missing and the report still came out, which is the fault handling working. The schema now uses `anyOf`.
- **Three eval runs, each about $0.10 for 15 agent runs.** The first (kept in `results/agent-prompt-v1/`) showed two reporting faults: problems named in the answer but not filed as findings, and sensor events judged harmless and not reported. A prompt change for those two rules (every problem in the answer is a finding with its defined severity; every sensor event is reported) made no clear difference on its own; its results were not kept. Logging the figure check's complaints then showed most failures were the checker, not the model: the model described evidence (`"ev_04: find_exceedances ..."`) instead of giving the id, thresholds such as 800 and 1500 counted as unbacked figures, and the year in "5 Nov 2026" counted as a figure. With those fixed (ids are pulled out of the text; thresholds and rule lengths are known figures; years next to a month are dates), the third run is the result below. The prompt was tuned on the same cases it is scored on, which flatters it.
- **Result.** On scoped requests the agent does what the fixed analyst cannot: precision 1.00 on the lunchtime and sensor questions (fixed: 0.00 to 0.67), the right yes/no on the windows question (fixed: none), and it finds the outlier and drift sensor problems (fixed: 0 of 2), and it says Thursday's lunch is unknown in the outage case. On the full weekly report it is worse: recall 0.20 to 0.80 against 0.80 to 1.00, because it spends its 20 tool calls before it has checked every room and parameter (every full report used 19 or 20). Each scoped answer costs $0.002 to $0.006 and a full report about $0.01, taking about a minute against about a second for the fixed analyst.
- **Single runs.** Each figure is one run; answers vary between runs (the second run differed from the first on several requests), so a difference of one issue is within the noise.
- **Open: the full report.** Either give the full report a larger budget, or let the fixed analyst write the full report and use the agent for questions. That is a design choice for the next step, not something to tune on these cases.

## The full report goes to the fixed analyst (2026-12-02)

- **Decision.** The fixed analyst writes the full weekly report; the agent answers questions. Phase 4 showed the agent runs out of tool calls on the full report and adds nothing there that the rules do not already do, while on questions it wins clearly.
- **How a request is routed.** One structured call to Claude Haiku 5.5 (effort low) labels the request `full_report` or `question` (`analyst/router.py`); `--analyst hybrid` uses it. In phase 5 the planner makes this decision and the call goes away.
- **Result** (`results/hybrid/`, one run): all 15 requests routed correctly. Full reports score as the fixed analyst (recall 0.80 to 1.00, precision 1.00); questions score as the agent (precision 0.57 to 1.00, the windows verdict right, every sensor problem found, including the outliers and drift the rules miss). The whole eval cost $0.04: the routing call is about $0.0001, and a question $0.002 to $0.008.

## Phase 6: faults and recovery (2026-12-02)

- **Every fault in the plan's table can be switched on** from `config/faults.yaml` or `RISKCREW_FAULTS`, each switch taking only the modes it supports. Where possible the fault is real rather than simulated: "sensor API down" points the analyst at a closed port so the connection is refused, and "agent tool error" makes a tool raise the same error a failing API would.
- **Fallbacks run in the error handler**, after retries are used up: the outdoor section uses the last good Open-Meteo response for the period, marked cached with its fetch time; a failed agent analyst is replaced by the fixed analyst, marked fallback. If the fallback fails too (no cache, or the sensor API is down for both), the section is declared missing with both reasons. LangGraph runs async error handlers, so a fallback can do real work.
- **Per-worker timeouts**: 240 s for the analyst (the agent takes about a minute), 20 s for outdoor, 60 s otherwise. The recovery eval shortens them to 5 s for the timeout runs so a run takes seconds, not minutes.
- **Crash and resume.** The writer fault kills the run after the workers finish; the CLI prints the resume command, and the resumed run reuses the checkpointed worker results. State types are now registered with the checkpoint serializer, which LangGraph warned it would otherwise stop loading.
- **Weak content and the rejection cap** are not exercised here: they need the judge (phase 5). The gate and the cap are already tested with a scripted judge.
- **Recovery eval** (`riskcrew eval faults`, `results/faults/`, one run each, 2 minutes, about $0.01): every one of 12 runs produced a report. Outdoor error and timeout: cached data, analyst unaffected. Sensor API down: indoor declared missing with the reason and the failed fallback, the rest of the report intact. Agent error or timeout on a question: the fixed analyst answers (recall stays 1.00, precision drops from 1.00 to 0.40, because it answers with the full report). Bad output from the agent: caught by the figure check and corrected on resubmit; from the fixed analyst: the section is marked low confidence. Agent tool error: the agent still found the sensor problem and said which checks it could not make. Researcher error: guidance declared missing. Crash: resumed with the same indoor section as the reference run, without redoing the workers.

## Phase 7: interface and write-up (2026-12-02)

- **Side-by-side view** (`app/streamlit_app.py`): the same request run normally and with a chosen fault, each with its sections' statuses, flags, time, cost and run log. It says whether the simulator is reachable and whether an Anthropic key is set, and offers the fixed analyst when there is no key. Streamlit's theme is pinned to light so the page reads the same everywhere.
- **HTTP API** (`src/riskcrew/api.py`): `POST /runs` and `GET /runs/{thread_id}`, built on the same `run_pipeline` as the view, which also resumes a crash run so the caller gets a report.
- **Graph diagram drawn by hand** in the README: LangGraph's generated Mermaid shows the error handlers as unconnected boxes and not the fallbacks, which are the point.
- **README** rewritten for a reviewer: what it shows, how it works, the recovery and analyst results with their limits, how to run it, data and credits. The CLI and the view read `.env`.
- **LangSmith traces.** Claude calls go through `langsmith.wrappers.wrap_anthropic`, each agent tool call is a tool run, and LangGraph traces the nodes. Runs are named after their fault and tagged with the analyst and fault, so a fault run and its normal run sit side by side in the project. The README shows two traces: the outdoor retries and error handler, and the agent's loop of model and tool calls.
