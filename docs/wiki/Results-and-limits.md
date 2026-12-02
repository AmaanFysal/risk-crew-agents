# Results and limits

[Home](Home.md)

## Final pipeline

A Claude Haiku planner; the fixed analyst for full reports and a Claude Haiku agent with nine tools for questions; GuideSearch for guidance; Open-Meteo for outdoor air with a cache; a Claude Haiku writer for the summary and actions; a Claude Sonnet judge with code checks for figures and completeness; per-worker time limits, retries, fallbacks and SQLite checkpoints throughout.

## Analysts

Phase 4, before the LLM planner, writer and judge (a cheap routing call did the planner's job). One run each.

| Request | Fixed analyst | Agent | Routed |
| --- | --- | --- | --- |
| Full weekly report, 6 cases | recall 0.80 to 1.00 | recall 0.20 to 0.80 | recall 0.80 to 1.00 |
| Lounge at lunchtime, 2 cases | precision 0.40 to 0.67 | recall 1.00, precision 1.00 | recall 1.00, precision 1.00 |
| Sensor problems, 5 cases | finds 3 of 5 | finds 5 of 5 | finds 5 of 5 |
| Open the windows now? | no answer | right | right |
| Bedrooms overnight | precision 0.20 | precision 0.50 | precision 0.57 |

The fixed analyst's full reports, case by case:

| Case | Issues found | False alarms | Day recall | Gap declared |
| --- | --- | --- | --- | --- |
| clean | 5 of 5 | 0 | 1.00 | n/a |
| Room 2 offline 20 hours | 5 of 5 | 0 | 1.00 | yes |
| Lounge module swap | 5 of 5 | 0 | 0.93 | n/a |
| Room 1 outliers | 5 of 5 | 0 | 1.00 | n/a |
| Room 3 CO2 drifting low | 7 of 7 | 0 | 0.98 | n/a |
| Lounge offline over Thursday lunch | 4 of 5 | 0 | 0.93 | yes |

The one miss is the Lounge's Thursday PM2.5, which was lost with the data. The day-recall dips are the Lounge's supper CO2 after the module swap, which only just passes 800 ppm, and two evenings read just under it.

## Recovery

All 12 fault runs produced a report and recovered as designed, and all 27 runs during the credit outage produced one too. Details in [Faults and recovery](Faults-and-recovery.md).

## Planner and judge

Planner right 15 of 15 times. Judge: all 6 clean reports approved and all 27 planted defects rejected, in the fourth round. See [Planner, writer and judge](Planner-writer-and-judge.md).

## Costs

All on Claude, from the runs made before the credit ran out:

| | Cost |
| --- | --- |
| A full report (planner, four GuideSearch questions, writer, Sonnet judge) | about $0.07 |
| A question | $0.05 to $0.07 |
| The agent alone on a question | $0.002 to $0.008 |
| The phase 4 agent eval, 15 requests | about $0.09 |
| One round of the judge check, 33 Sonnet calls | about $0.52 |
| Everything, over the whole project | about $3 |

The Sonnet judge is most of the cost of a report. LangSmith tracing was within the free tier.

## What the results support

The recovery results are solid: every fault produced a report with the problem declared, both when switched on deliberately and in a real outage. That the agent beats fixed rules on focused questions and loses on the full report is also clear, and holds across the cases, though each number is one run.

## Limits

- **One run each.** The agent's answers vary between runs; on several requests a second run differed from the first. A difference of one issue is within that noise.
- **Tuned on the test.** The agent's prompt, the figure check and the judge were all adjusted on the same cases they are scored on. The final figures are best cases.
- **Close to circular for the rules.** The answer keys use the same rules as the fixed analyst, so its near-perfect detection mostly measures the simulated sensor's error, which is small.
- **Synthetic indoor data.** The scenarios are plausible but simulated, and the faults are the ones the simulator models. Real sensors fail in other ways too.
- **Not measured on the full pipeline.** The analyst and recovery evals ran before the LLM planner, writer and judge. Re-running them was cut short by the outage and could not be repeated.
- **The judge-scored parts of the analyst eval were never built.** Whether the agent warns about drifting readings, or says Thursday's lunch is unknown, is not scored. The second was seen in one answer read by hand; the first was not checked.
- **Small sets.** Six cases, five requests, 33 judged reports.
