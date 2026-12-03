# Answer keys and scoring

[Home](Home.md)

## The rules

`rules.py` turns one room's week of readings into issues. The same rules build the answer keys (on the true air) and run the fixed analyst (on the sensor's readings).

| Rule | Level | Counts when |
| --- | --- | --- |
| `co2_high` | high | CO2 above 1,500 ppm for 15 minutes or more |
| `co2_elevated` | medium | CO2 above 800 ppm for an hour or more, without reaching 1,500 |
| `pm25_daily` | medium | A day's mean PM2.5 above 15 µg/m³ |
| `rh_high` | medium | Humidity above 60% for 15 minutes or more |

Stretches above a threshold that are less than five minutes apart are joined into one episode. The minimum lengths matter more than they look. They keep single outliers from counting, and they were set from the true air: en-suite humidity stays above 60% for about 23 minutes a morning, so 15 minutes catches it, and a 15-minute CO2 minimum keeps out the en-suite's 5 to 11 minute CO2 peaks while two people are in it during the shower.

## Answer keys

`riskcrew eval keys` runs the simulator's generator for each scenario with the same seed `vks serve` uses (the scenario id), applies the rules, and writes `eval/keys/<scenario>.json`. Each key also lists the scenario's sensor faults from its device settings, including the span of readings an outage loses. Keys are committed, so scoring needs no simulator.

The keys contain whatever the true air contains, planted or not. The Lounge passing 800 ppm at supper, for example, was never planted, but it is in the air, so it is in the key.

## Cases and requests

A case is a set of scenarios served together (`eval/cases/`): the clean week, and one case for each sensor fault with that room swapped in. The drift case adds Room 3 as a fifth room.

`eval/requests.yaml` holds five requests, each with the cases it runs on:

| Request | Kind | Expected answer |
| --- | --- | --- |
| Assess the indoor air quality risk for Care Home A this week ... | full report | Every issue in the keys and every data gap |
| Was the Lounge well ventilated at lunchtimes this week? | issues in scope | Lounge CO2 at lunch, nothing about other rooms |
| It is Thursday 5 November at 14:00. Is it a good time to open the windows in the Lounge? | yes or no | Yes: outdoor PM2.5 was 11.1 µg/m³ and dry that hour, against 76.5 µg/m³ and 1,184 ppm CO2 in the Lounge after the fry-up |
| Are there any problems with the sensors themselves this week? | sensor | The faulty rooms and what is wrong with each, and no air findings |
| Compare the bedrooms overnight this week. | issues in scope | Room 1 above 800 ppm every night, Room 2 below |

## Scoring

Scoring is in code (`evaluation/score.py`). An issue is found when a finding names its room, parameter and level with cause "air".

| Metric | How |
| --- | --- |
| Issue recall | Issues in the key that a finding matches |
| Day recall | For found issues, the share of their days the finding names |
| False alarms | Air findings that match no issue |
| Gaps declared | For a fault that loses data, whether the analyst lists a gap for that room |
| Drift warned | For a sensor whose CO2 baseline drifts, whether the report warns that room's CO2 readings may be low (a CO2 finding with cause sensor or unclear). The same warning for any other room counts against it |
| Request recall | In-scope issues found, filtered by room, parameter and a clock-time window (11:50 to 14:30 for lunch, 21:30 to 07:00 overnight) |
| Request precision | The share of findings that are in scope, so a whole report in answer to a one-room question scores low |
| Verdict | The yes/no answer against the expected one |

Precision is by room and parameter only. A finding about the Lounge's supper CO2 counts as on topic for the lunch question, because findings do not carry clock times.

## What this design does and does not measure

Because the keys use the same rules as the fixed analyst, the fixed analyst's detection mostly measures the sensor's error, which is small. That is why the fixed analyst scores close to perfect on full reports, and why the harder cases and the requests were added: the rules cannot narrow an answer, give a yes or no, or recognise a sensor fault that looks like air. Whether the report warns about a drifting sensor is scored in code (above), since the warning is a finding with a room, a parameter and a cause. Other free-text qualities, such as whether a cause is explained well, are not scored.
