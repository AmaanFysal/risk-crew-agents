# RiskCrew wiki

RiskCrew writes a weekly indoor air quality report for a small UK care home. It is a LangGraph pipeline: a planner, three workers running in parallel (sensor analysis, guidance, outdoor air), a writer and a judge. Any worker can be made to time out, fail or return bad output, and the report still comes out with the gap or the fallback stated. That was the point of the project.

This wiki is the reference material: how each part works, the data it runs on, how it was evaluated, and the problems met along the way. The [README](../../README.md) has the summary, and [decisions.md](../decisions.md) records each decision as it was made. The paper on [Zenodo](https://doi.org/10.5281/zenodo.24784942) is the written-up version.

## Pages

- [Architecture](Architecture.md): the graph, one run end to end, modules, commands and files
- [Scenarios and data](Scenarios-and-data.md): the simulated care home week, the sensor faults, outdoor data, guidance and thresholds
- [Answer keys and scoring](Answer-keys-and-scoring.md): what each week really contains and how an answer is marked
- [Analysts](Analysts.md): the fixed analyst, the Claude agent, the figure check and how requests are routed
- [Planner, writer and judge](Planner-writer-and-judge.md): the other LLM nodes and the guidance researcher
- [Faults and recovery](Faults-and-recovery.md): every fault switch, what the pipeline does about it, and the recovery eval
- [Interfaces](Interfaces.md): command line, side-by-side view, HTTP API and LangSmith traces
- [Testing](Testing.md): the test suite and how changes were checked
- [Engineering problems](Issues-log.md): the problems worth knowing about, and how each was found
- [Results and limits](Results-and-limits.md): final numbers, costs, and how far they can be trusted

## In short

On full weekly reports a set of fixed rules finds almost every planted problem, so the Claude agent only answers questions, where it does clearly better: it stays on topic, answers yes/no questions and spots sensor faults the rules miss. All eleven fault runs in the recovery eval produce a report, and so did 27 runs during a real outage when the API credit ran out. The judge catches all 27 defects planted in otherwise good reports, but only after four rounds of fixes, made on the same cases it is scored on.
