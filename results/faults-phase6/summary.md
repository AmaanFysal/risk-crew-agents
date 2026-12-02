| Fault | Request | Report | Indoor | Outdoor | Guidance | Recall | Precision | Time (s) | Cost ($) |
|---|---|---|---|---|---|---|---|---|---|
| reference | full-report | yes | ok | ok | ok | 1.00 | 1.00 | 3.2 | 0.0001 |
| outdoor API error | full-report | yes | ok | cached | ok | 1.00 | 1.00 | 3.9 | 0.0001 |
| outdoor API timeout | full-report | yes | ok | cached | ok | 1.00 | 1.00 | 18.5 | 0.0001 |
| sensor API down | full-report | yes | missing | ok | ok | n/a | n/a | 8.4 | 0.0000 |
| sensor API down, question | lounge-lunch | yes | missing | ok | ok | n/a | n/a | 8.2 | 0.0000 |
| analyst error, question | lounge-lunch | yes | fallback | ok | ok | 1.00 | 0.40 | 4.7 | 0.0000 |
| analyst timeout, question | lounge-lunch | yes | fallback | ok | ok | 1.00 | 0.40 | 19.8 | 0.0000 |
| analyst bad output, question | lounge-lunch | yes | ok | ok | ok | 1.00 | 1.00 | 20.3 | 0.0031 |
| analyst bad output, report | full-report | yes | low_confidence | ok | ok | 1.00 | 1.00 | 2.3 | 0.0001 |
| agent tool error | sensor-problems | yes | ok | ok | ok | 1.00 | 1.00 | 33.0 | 0.0051 |
| researcher error | full-report | yes | ok | ok | missing | 1.00 | 1.00 | 4.9 | 0.0001 |
| crash, then resume | full-report | yes | ok | ok | ok | 1.00 | 1.00 | 2.5 | 0.0001 |
