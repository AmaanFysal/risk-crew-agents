# Recorded responses

Real responses saved on 2026-12-02 for the client tests. Nothing here is hand-written except where noted in a test.

| Directory | Source | How |
|---|---|---|
| `kaiterra/` | virtual-kaiterra-sensor `main` (2333160), `vks serve --key demo` with `care-week-lounge`, `care-week-room1` and `care-week-room2-offline` from `data/scenarios/` | `GET /` (the simulator's device index), `GET /v1/devices/{id}`, `GET /v1/devices/{id}/history` for the week with `group_by=1h`, and 1-minute history for Wednesday's lunch |
| `guidesearch/` | GuideSearch (project 01) running locally, Claude Sonnet 5.5 answering | `GET /health`; `POST /ask` with a question the guidance answers (CO2) and one it does not (indoor PM2.5) |
| `open_meteo/` | Open-Meteo, London (51.5072, -0.1276), 2026-11-02 to 2026-11-08, GMT | Air quality API (`pm2_5`, `pm10`, `carbon_dioxide`, `nitrogen_dioxide`, `ozone`) and forecast API (`temperature_2m`, `relative_humidity_2m`, `wind_speed_10m`, `precipitation`). Data: CAMS via Open-Meteo, CC BY 4.0 |

Error bodies used in the tests (401, 404, 400, 422) were taken from the same services; the pagination test uses small hand-built pages in the simulator's format, since a recorded raw week is several hundred kilobytes.
