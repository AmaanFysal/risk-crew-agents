| Fault | Request | Report | Indoor | Outdoor | Guidance | Recall | Precision | Time (s) | Cost ($) |
|---|---|---|---|---|---|---|---|---|---|
| reference | full-report | yes | ok | ok | ok | 1.00 | 1.00 | 25.0 | 0.0639 |
| outdoor API error | full-report | yes | ok | cached | ok | 1.00 | 1.00 | 45.5 | 0.0662 |
| outdoor API timeout | full-report | yes | ok | cached | ok | 1.00 | 1.00 | 54.9 | 0.0677 |
| sensor API down | full-report | yes | missing | ok | ok | n/a | n/a | 31.0 | 0.0621 |
| sensor API down, question | lounge-lunch | yes | missing | ok | ok | n/a | n/a | 31.8 | 0.0644 |
| analyst error, question | lounge-lunch | yes | fallback | none | ok | 1.00 | 0.40 | 32.7 | 0.0451 |
| analyst timeout, question | lounge-lunch | yes | fallback | none | ok | 1.00 | 0.40 | 27.8 | 0.0189 |
| analyst bad output, question | lounge-lunch | yes | ok | none | ok | 1.00 | 1.00 | 28.7 | 0.0465 |
| analyst bad output, report | full-report | yes | low_confidence | ok | ok | 1.00 | 1.00 | 34.6 | 0.0657 |
| agent tool error | sensor-problems | yes | ok | none | none | 1.00 | 1.00 | 29.2 | 0.0104 |
| researcher error | full-report | yes | ok | ok | missing | 1.00 | 1.00 | 23.1 | 0.0078 |
| crash, then resume | full-report | yes | ok | ok | ok | 1.00 | 1.00 | 45.8 | 0.0617 |
