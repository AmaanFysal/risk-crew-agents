| Fault | Request | Report | Indoor | Outdoor | Guidance | Recall | Precision | Time (s) | Cost ($) |
|---|---|---|---|---|---|---|---|---|---|
| reference | full-report | yes | ok | ok | ok | 1.00 | 1.00 | 25.6 | 0.0638 |
| outdoor API error | full-report | yes | ok | cached | ok | 1.00 | 1.00 | 49.8 | 0.0711 |
| outdoor API timeout | full-report | yes | ok | cached | ok | 1.00 | 1.00 | 28.3 | 0.0628 |
| sensor API down | full-report | yes | missing | ok | ok | n/a | n/a | 33.5 | 0.0633 |
| sensor API down, question | lounge-lunch | yes | missing | ok | ok | n/a | n/a | 30.3 | 0.0614 |
| analyst error, question | lounge-lunch | yes | fallback | none | ok | 1.00 | 0.40 | 21.8 | 0.0434 |
| analyst timeout, question | lounge-lunch | yes | fallback | none | ok | 1.00 | 0.40 | 31.0 | 0.0188 |
| analyst bad output, question | lounge-lunch | yes | ok | none | ok | 1.00 | 1.00 | 24.2 | 0.0236 |
| analyst bad output, report | full-report | yes | low_confidence | ok | ok | 1.00 | 1.00 | 34.5 | 0.0653 |
| agent tool error | sensor-problems | yes | ok | none | none | 1.00 | 1.00 | 33.0 | 0.0120 |
| researcher error | full-report | yes | ok | ok | missing | 1.00 | 1.00 | 24.6 | 0.0058 |
| crash, then resume | full-report | yes | ok | ok | ok | 1.00 | 1.00 | 45.6 | 0.0617 |
