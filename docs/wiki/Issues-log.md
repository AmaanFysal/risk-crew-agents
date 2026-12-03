# Engineering problems

[Home](Home.md)

The problems worth knowing about, roughly in the order they came up. Most were found by reading individual outputs, not by a failing test.

## Data

**1. A detour into the simulator's repo.** The plan said to add the care home week to the simulator, so the scenarios were first built there, with a spec, tests, reports and a pull request. Only afterwards did it turn out that `vks serve --scenario` already takes a file path, so the simulator never needed to change. The scenarios moved to this repo and the pull request was closed. The tuning work carried over; the time spent on the simulator's process did not.

**2. No dining room.** The plan had a dining room with a lunchtime CO2 problem. The care home's floorplan has none: the Lounge is the dining room. The lunch problem moved to the Lounge, with the meal times taken from the care home sim.

**3. A sensor that cannot raise a false alarm.** The plan also had a sensor drifting high to fake a CO2 problem. The simulator keeps a healthy sensor inside its accuracy envelope by design, so that cannot happen. The sensor faults became the ones it does model: going offline, a module swap with warm-up, outliers, and baseline correction pulling readings low.

**4. Fault versions do not share their air.** A fault scenario was meant to be its healthy scenario with the same air and a different device. The simulator seeds its jitter with the scenario id, so the air follows the same routine but differs sample by sample. A test now checks the two files differ only in their device settings, and each case is scored against its own scenario's air.

**5. Lunch that only sometimes crossed 1,500.** The first Lounge draft crossed 1,500 ppm on some days and not others, depending on the seed. Checking six seeds instead of one showed it; lower ventilation, the door shut from 11:50 and a relative helping at lunch fixed it. Room 1 had the same problem at night.

## Clients

**6. Pagination looped forever.** The first sensor client passed the API key as `params` when following a next-page link. httpx replaces a URL's whole query string with `params`, so the link lost its `begin` and `end` and the client fetched page one again and again. The test suite hung rather than failed, which is how it showed. The key is now merged into the link, there is a cap of 100 pages, and a test covers both.

**7. A reconnect is not a restart.** The device's handshake time was read as "restarted at". It also changes when the network comes back, so after the 20-hour outage the report said Room 2's sensor had restarted. It now says "last connected (a restart or reconnection)".

## The agent

**8. The schema the API refused.** The first live run of the agent failed with a 400: the `submit` tool's schema put an `enum` next to a nullable type list, which the API rejects. The fault handling worked as designed, marking the analyst's section missing while the report still came out, which was a good first sign. Nullable enums now use `anyOf`.

**9. The figure check was the problem, not the model.** In the first agent eval the agent missed issues it plainly knew about, and a prompt change made no clear difference. Logging every complaint from the figure check showed why: the model wrote evidence as `"ev_04: find_exceedances Room1 co2 >800 ..."` instead of the bare id, thresholds such as 800 and 1,500 counted as unbacked figures whenever the cited tool did not echo them, and the year in "5 Nov 2026" counted as a figure. Whole findings were being dropped for these. Ids are now pulled out of the text, thresholds and rule lengths are known figures, and years next to a month are dates.

**10. Out of tool calls on the full report.** Every full report used 19 or 20 of the agent's 20 tool calls and stopped before checking every room. On questions it did far better than the rules. Rather than raise the budget and tune on the same cases, the full report went to the fixed analyst and questions to the agent.

**11. A window one hour too long.** On "is it a good time to open the windows at 14:00?", the agent asked for outdoor data over a window just over 24 hours. The tool switched to daily means above 24 points, so the hourly reading the answer depended on never came back, and the agent hedged. Hourly data now comes back for windows up to 48 hours.

## LLM nodes

**12. The judge could not see what was hidden.** The judge passed a report with a data gap removed, every time. It only saw the report, so a well-hidden gap was invisible to it. It now gets the workers' own record of the run to hold the report to.

**13. The test that did not hide the gap.** The next round still passed the hidden-gap report, and this time the judge was right: an action still said "No Room2 readings were recorded ...", which the test's filter had missed. The test now removes every sentence that mentions the gap and saves every judged report for audit.

**14. Fixing one thing loosened another.** With the workers' record, which says "outdoor: ok", the judge passed every report with the outdoor section cut, scoring completeness 4 out of 5, after catching it every time before. Whether a section is present is a fact, so it is now checked in code.

**15. The writer never saw the judge's feedback.** When the judge sent a report back over its citations, only the guidance section re-ran, and the actions it objected to were written by the writer, which got no feedback. The writer now gets it.

## Tooling and running

**16. Checkpoints LangGraph would stop loading.** Resuming a run printed warnings that the state types were unregistered and would be blocked in a future version. They are now registered with the serializer.

**17. A diagram that hid the point.** LangGraph's generated Mermaid diagram shows the error handlers as boxes with no edges and leaves out the fallbacks, which are what the project is about. The README's diagram is drawn by hand.

**18. A hidden exit code.** See [Testing](Testing.md): one judge-check run went ahead with failing tests because `pytest | tail` reports `tail`'s exit code.

**19. The API credit ran out.** Partway through re-running the evals on the full pipeline, every Claude call started returning 400, and GuideSearch with it. The pipeline kept producing reports, which turned into the best evidence of its fallbacks; see [Faults and recovery](Faults-and-recovery.md). The evals were finished later, after credit was added and then an account spend limit raised.

**20. A deprecation warning that was not the pipeline's.** LangSmith warned that the project's API key had called deprecated endpoints. Those were two one-off lookups used to find trace URLs for screenshots; nothing in the repo calls them.

**21. A withdrawn source.** The clearest source for the humidity threshold, an HSE note for inspectors, has been removed from hse.gov.uk and could not be fetched from the archive. The threshold is now sourced from CIBSE TM40, read through summaries; see [Scenarios and data](Scenarios-and-data.md).

**22. A run that stopped without a word.** Re-running the recovery eval on the finished pipeline, the sensor-down and researcher-error runs had run logs ending after the judge's re-plan: no writer, judge or gate. A failed node does not follow its own edges, so the writer had only started because other workers in the same pass succeeded. When the one section the judge sent back failed again, nothing started the writer, and the report left over was the previous pass's, with no open issues listed. The same would have happened if every worker failed on a first pass. No earlier test or eval hit it, because a stub judge never sent anything back and every earlier fault run had healthy workers alongside the failing one. The error handler now returns `Command(goto="writer")`, and two tests cover it.

**23. The writer's check counted its own list numbers.** In the recovery eval the writer's summary twice failed the figure check ("figures not in the sections: 2", and "5"), so the plain report went out instead. It looked like the check was too strict about small counts such as "2 rooms". Reproducing it showed something simpler: the check ran on the rendered summary, and the code numbers the recommended actions 1., 2., 3. Any action number that did not happen to appear in the sections counted as an invented figure, which is why it only showed on reports with little in them. The check now reads only what the model wrote.

**24. A tracing gap that was not one.** This page used to list failed agent tool calls showing as successful steps in LangSmith, on the reasoning that the agent catches the error before the trace sees it. Checking the code showed the opposite order: each tool call is its own trace run, and the error passes through it before the agent's loop catches it, so the tool run ends as an error. The agent's run above it ends green, because it carried on, which is probably what was misread. A test now covers it.

**25. The full report missed the most dangerous sensor fault.** In the drift case the sensor's baseline correction hides real CO2: the true air is above 1,500 ppm on 7 days, the readings show 5. Asked about the sensors, the agent noticed; the weekly report, which comes from the fixed analyst, said nothing, so a manager reading it would think Room 3 was better than it is. The fixed analyst now warns when a room never airs out enough for the correction to work, and the warning is scored. See [Analysts](Analysts.md).

**26. Tool markup in the answer.** Re-reading the agent's answers for the scoring above turned up three, out of about 45, that ended in `</answer>` followed by `<parameter name="verdict">...`: the model had written its next submit argument into the answer's text. None of the three was a yes or no question, so no verdict was lost, but a manager would have seen the markup. The answer is now cut there, and a verdict found in the leaked text is used if the verdict field is empty.

## Still open

- The drift warning was written after seeing the drift case, and the healthy rooms are the only evidence that it stays quiet when it should. A real room occupied day and night could trip it.
