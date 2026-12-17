# Quick-service demand and supply intelligence

> **All data in this repository is simulated.** `src/simulate.py` generates 19 weeks of orders for 12 zones in 3 cities, with assumed prices, pro payouts, shift patterns, festival effects and customer behaviour. It is not data from any company. The project shows a method that can be pointed at real tables with the same columns.

**Question:** in a 10-minute home-services marketplace, where does the promise break, why, and what is the fix worth?

## What it finds (in the simulated world)

| Finding | Number |
|---|---|
| 07-10 AM fill rate, outer vs core zones | 75.8% vs 91.4% (gap 15.6 pp, 95% CI 14.9 to 16.2) |
| Cause | Supply timing. Demand shape is identical; only 41% of outer pros work morning-capable shifts (core 55%) |
| Share of the gap explained by supply (binomial GLM) | 64% (odds ratio 0.43 to 0.74 after controlling for orders per rostered pro-hour) |
| Re-roster 16% of outer pros Mid to Early | +7.2 pp morning fill (range 4.9 to 9.1 over 5 reruns), about 46% of the gap |
| Cost of that fix | -3.3 pp midday fill; break-even bonus about Rs 111 per pro-day; a flat Rs 150 bonus loses money |
| 30-day repeat by first-order outcome | 47.1% on time, 38.5% late, 30.0% failed |
| Forecast error, zone x hour, normal weeks | LightGBM 21.1%, 4-week average 22.3%, same hour last week 28.2%, noise floor about 19% |
| Forecast error, zone x day, normal weeks | LightGBM 7.7%, 4-week average 7.6% (a tie) |
| Diwali | Demand -27% on the day, but fill falls to about 72% because assumed pro attendance drops to 41% |

Read the full analysis in `reports/rca_morning_fill_rate.md`, and the one-page memo in `docs/ceo_memo.md`.

## Repository map

```
src/simulate.py              synthetic data generator (documents every assumption in its docstring)
src/run_sql.py               runs every query in sql/ and saves results to reports/sql_results/
sql/01..11_*.sql             scorecard, fill by zone x hour, supply vs demand, ETA percentiles,
                             repeat by first-order experience, unit economics, revenue at risk,
                             roster mix, cohorts, Diwali event study, zone-hour leak leaderboard
src/forecast.py              hourly demand forecast, rolling-origin backtest, capacity curves, staffing plan
src/rca.py                   root-cause analysis: hypotheses, GLM, re-roster experiment, report
src/build_dashboard_data.py  aggregates everything into dashboard/data.json
dashboard/index.html         static dashboard (Chart.js); open through a local web server
app/streamlit_app.py         Streamlit version reading the SQLite database
docs/                        CEO memo and outreach drafts
```

## Run it

```bash
pip install -r requirements.txt
./run_all.sh                          # about 5 minutes; everything is seeded and reproducible
python3 -m http.server -d dashboard   # then open http://localhost:8000
streamlit run app/streamlit_app.py    # optional
```

## Method in brief

* **Data model.** `orders`, `customers`, `pros`, `pro_days`, `pro_supply_hourly` (rostered, online and busy pro-hours per zone-hour), `zones`, `calendar`, `weather`. Fill rate = completed / placed; promise kept = completed and arrived within 10 minutes / placed.
* **Forecast.** Target is orders *placed* (demand), not completions, because completions are capped by supply. LightGBM with a Poisson objective, features at least 7 days old, tested on 6 weekly origins including Diwali. Compared with two naive baselines and a Poisson noise floor.
* **Staffing plan.** An isotonic fit of fill rate against orders per rostered pro-hour, by zone type and day-part, gives the load a pro-hour can absorb at 92% fill. Forecast demand divided by that load gives rostered pros needed.
* **Root cause.** Localise (zone x hour heatmap), decompose (metric tree), test five hypotheses, check significance, then run a counterfactual on the simulator.

## Limits

* The simulator contains the mechanisms the analysis finds (late shifts in outer zones, attendance drops at festivals, churn after failed orders). A hit here proves the pipeline works, not that the world behaves this way. Real data will have several overlapping causes.
* The what-if is a simulation, not an experiment. On real data I would run a matched zone-pair test.
* The staffing gaps for outer-zone mornings extrapolate beyond the staffing levels in the data. Use them for direction and ranking, not headcount.
* Prices, payouts and costs are assumptions chosen to look plausible.
