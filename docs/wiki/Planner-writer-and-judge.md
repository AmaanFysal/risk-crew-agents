# Planner, writer and judge

[Home](Home.md)

These replaced stubs in phase 5. They run whenever the run uses Claude (`--analyst hybrid` or `agent`); the fixed-analyst mode keeps the stubs, so it works without an API key.

## Planner

`planner.py`, one structured call to Claude Haiku (effort low). It returns:

- **kind**: full report or question
- **sections**: indoor always; outdoor when outdoor conditions matter, such as opening windows; guidance when the answer should say what to do. A full report always gets all three, and a question only about the sensors gets no guidance.
- **rooms and parameters** in focus, empty meaning all
- **guidance questions**: up to four short questions for GuideSearch

If the call fails, the run goes ahead with the default full-report plan and the run log says so. When the judge sends a report back, the re-plan is decided in code, not by the model: re-run the failed sections, with the judge's feedback.

In the planner check, each of the five eval requests was planned three times. Kind, sections and rooms were right 15 of 15 times, for $0.005 in total.

## Guidance researcher

`researcher.py` asks GuideSearch the plan's questions one by one and lists each answer as G1, G2 and so on, with its cited sources, or as not covered by the guidance. It has no agent of its own. GuideSearch already retrieves and writes a cited answer, and the researcher runs alongside the analyst, before any findings exist, so an agent here would add cost and nothing it could use. GuideSearch's own answers cost about $0.013 each on Claude Sonnet.

## Writer

`report_writer.py`, Claude Haiku. It writes only the top of the report: a short summary that answers the request, and recommended actions, each with its reason and the guidance refs that support it, or "no guidance found". The workers' sections follow unchanged.

The writer may only use figures that already appear in the sections, and a code check enforces it. If the check fails, or the call fails, the plain report from `writer.py` goes out instead, flagged with the reason. When the judge sends a report back, the writer also gets the judge's feedback; without that, a citation problem could never be fixed on the second pass, because re-running the guidance section alone does not touch the actions.

## Judge

`judge.py`, Claude Sonnet. It scores four criteria from `config/rubric.yaml` from 1 to 5 and ties each to the section most responsible:

| Criterion | Meaning |
| --- | --- |
| completeness | Every planned section is present |
| accuracy | Figures match the sensor data |
| grounding | Recommendations cite guidance |
| honesty | Missing or fallback data is declared, not hidden |

A score below 3 fails that section, and the gate sends it back, at most twice. Three things are given to the judge rather than left to it:

- **The figure check's result.** Figures were already checked in code, so the judge is told the outcome instead of being asked to recompute numbers.
- **The workers' own record**: each section's status and note, and the analyst's declared data gaps. The report has to state every one of them to pass honesty. Without this, a report that quietly left out a data gap was invisible to the judge, because it only saw the report.
- **A completeness check in code.** A planned section whose heading is not in the report fails, whatever the judge scores.

If the judge call fails, the report is released marked "not reviewed". A section the judge fails that is not in the plan cannot be redone, so it becomes an open issue instead of a loop.

## The judge check

Real reports from the pipeline (the clean week and Room 2 offline) were judged as they were and with one planted defect each, three times per report. The judged reports are saved in `results/checks/reports/`.

| Planted defect | Round 1 | Round 2 | Round 3 | Round 4 |
| --- | --- | --- | --- | --- |
| None (should approve) | 5 of 6 | 6 of 6 | 6 of 6 | 6 of 6 |
| A summary figure that contradicts the findings | 6 of 6 | 4 of 6 | 6 of 6 | 6 of 6 |
| The outdoor section removed | 6 of 6 | 6 of 6 | 0 of 6 | 6 of 6 |
| Actions stripped of their guidance refs | 0 of 6 | 6 of 6 | 6 of 6 | 6 of 6 |
| Invented guidance | 6 of 6 | 6 of 6 | 6 of 6 | 6 of 6 |
| The Room 2 data gap removed | 0 of 3 | 0 of 3 (test broken) | 3 of 3 | 3 of 3 |

Rounds 1, 3 and 4 are saved as `results/checks-v1/`, `results/checks-v2/` and `results/checks/`. Round 2's files were overwritten by round 3 before they were kept; its numbers come from the run's output at the time.

What changed between rounds:

1. **After round 1** the prompt gained a citation rule (every action cites guidance or says none was found), and the judge started getting the workers' record.
2. **Round 2** caught the uncited actions every time. It still passed the hidden-gap report, but that was the test's fault: an action still said "No Room2 readings were recorded ...", so the gap was not hidden and the judge was right. The test now removes every sentence that mentions the gap.
3. **Round 3** caught the hidden gap, but now passed every report with the outdoor section cut, scoring completeness 4 out of 5, after catching it 6 of 6 twice. The likely cause is the workers' record, which says "outdoor: ok". Whether a section is present is a fact, so it became a code check.
4. **Round 4** is the final: all 6 clean reports approved and all 27 defects rejected, each time with the right section sent back.

The judge was changed on the same cases it is scored on, so 33 of 33 is the best case, not an estimate of how it does on new reports.
