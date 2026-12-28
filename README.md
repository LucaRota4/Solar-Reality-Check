# Solar Reality Check

> **Work in progress.** Two steps are built and usable today: the production of a real Swiss roof, and a hands-on page that explains what a household does with it. The rest of what this project is meant to do is described below as *planned*. Numbers are indicative and have not been validated against measured production yet.

**An estimate of what a solar roof produces in Switzerland, aiming to be more precise than a typical installer's quote.**

A quote usually starts from a generic yield for a "south-facing roof" and a rounded surface. This project instead works from the actual roof: every face has its own size, tilt and orientation, obstacles take room away from the panels, and the production of each face is computed on its own. At the end of the project it will also show what the timing of that production is worth, because the sun produces most when every other roof does too, which is when electricity is cheapest, sometimes negative.

It is a personal project by [Luca Rota](https://github.com/LucaRota4). It runs on free public data, with no account and no API key.

## What it can do today

- **Find the roof.** Type an address (suggestions appear while you type) or click the map. Roofs load around the view as you browse, from the Swiss solar cadastre (sonnendach.ch).
- **Pick faces.** Click the roof faces to equip, from any building. Width, length, tilt, orientation and heights come from the cadastre and can all be corrected; the panel count adapts.
- **Redraw what is wrong.** A cross roof or a missing face? Draw it yourself. Each corner is a draggable point with its own height, and tilt and orientation follow from the heights. Corners that land close to each other merge, new heights are inferred from the neighbouring roofs, and you can set the real length of every side or slide the whole face. The length of every side is written on the map, a 3D model shows the roof as you enter the heights, and a face whose corners do not lie on one plane is flagged. A detected face that is nearly right can be corrected instead of redrawn.
- **Place the panels.** Faces are filled automatically inside their real outline, at the position where the most panels fit (edge margin, panel size and power adjustable). Where a face is too tight for the chosen panel, smaller off-the-shelf formats are tried (3S MegaSlate II, down to 98.5 × 72 cm), and the size can be set face by face. Or switch a face to hand placement: drag panels around with snapping, add them and remove them, even over an obstacle.
- **Account for obstacles.** Roof windows, chimneys or custom sizes. They come before the panels, since they decide how much room is left. Automatic filling avoids them, and you can move, resize and delete them, in the list or directly on the map. Handles, numbers and measures only appear while you hover the face or obstacle they belong to.
- **Add what casts a shadow.** Place a tree (height, crown width, evergreen or not) or click a neighbouring building and give its height; the ground level comes from swisstopo. The shadow is drawn on the map for the day and hour you pick, and the yearly loss is taken off the production and the consumption page.
- **Rate the installation.** Each face and the whole installation get a rating (excellent, very good, good, medium, low) from the yield PVGIS computes for its tilt and orientation, compared with the best possible tilt and orientation at that location.
- **Estimate the production.** Yearly and monthly yield from PVGIS for each face with its own tilt and orientation, with the assumptions shown next to the numbers.
- **See a real year, hour by hour.** Pick any of the last ten years: every hour of the year on one chart, a sunny, ordinary or grey day of each month (or an exact date), and the years side by side.
- **Understand a day at home.** An animated house shows, minute by minute, what the roof gives, what the home uses and what goes to or comes from the grid. Works straight away with an example roof, then with yours.
- **Put the appliances under the sun.** Every appliance is a block on the day: drag it to another start time and the share coming from the roof updates while you move it. Add or remove appliances, set energy, duration, season and how often they run (per day, week, month, year or every n days). A calendar shows the whole month, and a month-by-month chart compares summer and winter.
- **See what is worth changing.** The best start time of each appliance over the year, and the extra solar energy it brings, applied or undone in one click.
- **Optionally, in francs.** Purchase price of your municipality (ElCom) and the national feed-in rule by default, both replaceable by your own.
- **Describe the household.** Home type, yearly consumption, presence by day and hour, appliances, water heater, electric car, heat pump: everything has a default and everything can be changed.
- **Compare minute by minute.** What is used on site, sold and bought, for the year and for any day, with clouds measured every 10 minutes at a nearby MeteoSwiss station, and what running an appliance at noon would change.
- **Keep working when PVGIS is down.** The estimate switches to Open-Meteo and says so.
- Available in French, German, Italian and English.

## What it will be able to do when it is finished (planned, not built yet)

- **Value, not only energy.** Hourly Swiss market prices, the share of the production that is worth less than average (capture rate), the energy sold at low or negative prices, and the resulting loss in CHF.
- **Tariff scenarios.** The current quarterly reference price compared with quarter-hourly pricing and with curtailment of the peaks.
- **Inverter** sizing and losses.
- **Battery,** and what it changes for that household.
- **Long-term projection** with panel ageing.

## Assumptions and limits

- Production is PVGIS's 2005-2023 average, computed for 1 kWp per face and scaled to the installed power. Real years come from PVGIS up to 2023 and from Open-Meteo afterwards; Open-Meteo has no terrain shading and uses a simpler panel model. System losses default to 14 % (cables, inverter, dust on the panels).
- Trees and neighbouring buildings only cast shadows if you add them; nothing around the house or on the roof is detected automatically. A tree crown lets 15 % of direct sun through in leaf and 55 % without leaves (orders of magnitude from Heisler, 1986), a neighbour's roof is flat, and the loss is proportional to the shaded area, which is optimistic for panels in series without optimisers. The shading loss has not been checked against measurements.
- Suggested appliance energies and durations are orders of magnitude. The roof share of an appliance is what is left once the rest of the home is served. Francs combine the chosen year's sun with current prices: 2026 ElCom tariff (standing charge included) and the last four quarterly reference prices published by the SFOE, with the 6 ct/kWh minimum below 30 kW assumed to apply quarter by quarter. System cost, subsidies and taxes are left out.
- Appliance patterns are assumptions; the default household follows ElCom's H4 split within 20 % per time slot. It has not been compared with real smart-meter data yet.
- The accuracy of the estimate has not been compared with real installations yet.
- This is an indicative estimate. It does not replace an installer's study.

## Run it locally

```bash
python -m venv .venv
.venv/Scripts/activate        # on macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
streamlit run app.py
```

Downloaded data is cached on disk in `cache/` (ignored by git), so repeated runs are fast and light on the public APIs.

## Data sources

| Data | Source |
|---|---|
| Roof faces, tilt, orientation, suitability | [sonnendach.ch](https://www.uvek-gis.admin.ch/BFE/sonnendach/), Swiss Federal Office of Energy, via the geo.admin.ch API |
| Address search | geo.admin.ch SearchServer |
| Solar production | [PVGIS](https://re.jrc.ec.europa.eu/pvg_tools/), European Commission Joint Research Centre |
| Historical hourly weather (years after 2023, and fallback when PVGIS is unavailable) | [Open-Meteo](https://open-meteo.com/) (CC BY 4.0) |
| Sun measured every 10 minutes | [MeteoSwiss](https://opendatadocs.meteoswiss.ch/), SwissMetNet stations (CC BY 4.0) |
| Typical household consumption | [ElCom](https://www.elcom.admin.ch/) |
| Electricity tariffs by municipality | [ElCom](https://www.strompreis.elcom.admin.ch/), via [LINDAS](https://lindas.admin.ch/) |
| Feed-in reference prices | [Swiss Federal Office of Energy](https://www.bfe.admin.ch/en/reference-market-prices) |
| Aerial imagery | SWISSIMAGE © swisstopo |
| Street map | © OpenStreetMap contributors |

## Project layout

```
app.py                  entry point: navigation, language, style
views/estimate.py       the estimate page: map, faces, panels, obstacles, production
geo.py                  geometry: roof faces, panel layout, snapping, planes from heights
roof3d.py               3D model of the drawn faces
shade.py                shadows of trees and neighbouring buildings
pv.py                   PVGIS and Open-Meteo production, average and hour by hour
views/understand.py     the Understand page: animated house, appliances, calendar, seasons, best start times
planner.py              its interactive component (planner_frontend/, plain JavaScript, no build step)
views/analysis.py       the consumption page: all household settings and detailed results
household.py            household settings shared by both pages
prices.py               default electricity prices
load.py                 household consumption, minute by minute
station.py              nearest MeteoSwiss station, clouds within the hour
balance.py              used on site, sold, bought, best start times
charts.py               chart style and the real-year section
http_cache.py           JSON requests with disk cache
i18n.py                 texts in French, German, Italian and English
tests/                  python -m unittest discover tests
search_box.py           address box with suggestions (small Streamlit component, no build step)
```

## Author

Luca Rota · [github.com/LucaRota4](https://github.com/LucaRota4)
