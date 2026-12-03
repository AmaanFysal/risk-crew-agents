# Scenarios and data

[Home](Home.md)

## Why the indoor data is simulated

Real sensor data from care homes is not public, and even with access it would come without an answer key: nobody could say for sure which hours were badly ventilated. So the indoor data comes from a [virtual Kaiterra Sensedge Mini](https://github.com/AmaanFysal/virtual-kaiterra-sensor), a simulator written earlier for the [virtual care home](https://github.com/AmaanFysal/virtual-care-home). It takes the true air in a room and reports what a real Sensedge Mini would, through a Kaiterra-compatible API, with the device's lag, error, dropouts and offline buffering. It also keeps the true values on the side, which is what makes scoring possible.

RiskCrew uses the simulator unchanged. `vks serve --scenario` takes a scenario file by path, so the scenarios live in this repo (`data/scenarios/`) and the simulator just serves them.

## The care home week

All scenarios cover Mon 2 Nov 2026 00:00 to Mon 9 Nov 00:00, one sample a minute, using the rooms of the virtual care home's floorplan and its meal times. There is no dining room: the Lounge is the day room and the dining room, with a table for six. Residents go there for lunch from 11:50 and lunch is served from 12:15 to 13:30.

| Scenario | Room | What is in the air |
| --- | --- | --- |
| `care-week-lounge` | Lounge | Six residents, two staff and a relative helping at lunch, with the door shut from 11:50. CO2 passes 1,500 ppm at every lunch and at no other time. Toast at afternoon tea gives short PM2.5 spikes, and a 30-minute fry-up on Thursday is the week's PM2.5 peak |
| `care-week-room1` | Room 1 | The resident's door is shut overnight: CO2 above 1,000 ppm for hours every night |
| `care-week-room2` | Room 2 | The same routine with the door ajar: no problem. The control room |
| `care-week-ensuite1` | En-suite 1 | A shower every morning with the fan off, then the fan and the open door dry it |

The magnitudes were tuned until each planted problem held across six random seeds, not just one. A first Lounge draft with a base of 0.5 air changes an hour only just crossed 1,500 ppm on some days, so it went to 0.4 with the door shut from 11:50 and a relative helping. Across six seeds lunchtime CO2 is above 1,500 ppm for 21 to 55 minutes a day, and outside lunch it stays below 1,000 ppm (supper comes closest, at about 980). Room 1 runs at 0.25 air changes an hour and is above 1,000 ppm for 3 to 7.7 hours a night.

## Sensor faults

The simulator keeps a healthy sensor inside its accuracy envelope by design, so a sensor cannot drift into a false alarm. The faults it can produce are the ones used here, each switched on through the scenario's device settings:

| Scenario | Fault | What a reader of the API sees |
| --- | --- | --- |
| `care-week-room2-offline` | Network down for 20 hours from Thursday 06:00 | The device keeps its last hour, so 19 hours of readings are missing |
| `care-week-lounge-module-swap` | Power cut on Wednesday at 10:00, then both modules replaced | Readings settle over each warm-up; the device reports new modules |
| `care-week-room1-outliers` | Outliers on, at the default rate | About 70 to 80 single readings far outside the envelope in a week |
| `care-week-room3-drift` | CO2 automatic baseline correction, shortened from 8 days to 24 hours so it shows within a week | A resident who stays in Room 3 with the door shut: true CO2 sits around 1,300 to 1,800 ppm, and the correction pulls readings down about 50 ppm a day. True CO2 is above 1,500 ppm on 7 days for 3,108 minutes; the readings show 5 days and 962 minutes |
| `care-week-lounge-offline-lunch` | Lounge sensor offline on Thursday from 11:00 to 15:30 | Thursday's lunch is lost |

The flags the simulator keeps for outliers and warm-up never reach its API, so a client sees them as ordinary values. That is the point of those scenarios.

A fault version is its healthy scenario with only the device settings added. The simulator seeds its jitter with the scenario id, so the air follows the same routine but is not the same sample for sample; each case is scored against its own scenario's true air.

## Outdoor data

Hourly air quality (PM2.5, PM10, CO2, NO2, ozone) and weather (temperature, humidity, wind, rain) from [Open-Meteo](https://open-meteo.com/) for London, because the care home sim uses London weather. The air quality comes from the Copernicus Atmosphere Monitoring Service; both are CC BY 4.0, and every report carries the attribution. The free tier needs no key and is for non-commercial use. Every good response is saved with the time it was fetched, which is what the outdoor fallback uses.

## Guidance

From [GuideSearch](https://github.com/AmaanFysal/guide-search-rag), the first project: cited answers over 28 pages of HSE, UKHSA, DHSC and CQC guidance. It covers CO2 monitors and ventilation well. It has nothing on indoor PM2.5 or on humidity in bathrooms, so those come back as not covered, and the report has to say so.

## Thresholds

| Parameter | Threshold | Source |
| --- | --- | --- |
| CO2 | 800 ppm (well ventilated below this) | SAGE EMG and SPI-B, *Application of CO2 monitoring as an approach to managing ventilation to mitigate SARS-CoV-2 transmission* (27 May 2021) |
| CO2 | 1,500 ppm (act above this) | HSE, *Ventilation: using CO2 monitors* |
| PM2.5 | 15 µg/m³ as a daily mean | WHO global air quality guidelines (2021) |
| Relative humidity | 40 to 60% | CIBSE TM40:2020, the band for dwellings |

HSE's page gives only the 1,500 ppm figure; the 800 ppm figure comes from the government's SAGE paper on CO2 monitoring. TM40 is paywalled; its ranges were read through summaries that agree with each other. Two other sources were tried and dropped: an HSE note for inspectors (40 to 70% for workplaces) that has been withdrawn and could not be fetched from the archive, and a file of Approved Document F that turned out to be a 2021 consultation draft whose moisture rule is for offices. The minimum durations (15 minutes, an hour) are RiskCrew's own, not part of any source.
