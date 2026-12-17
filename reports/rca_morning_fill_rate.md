# Root-cause analysis: why does fill rate drop at 7-10 AM in some zones?

> **Synthetic data.** Every number below comes from a simulated marketplace (see `src/simulate.py`), not from Snabbit.
> The value is the method; it runs unchanged on real tables with the same columns.

## TL;DR
* In **outer zones** only 75.8% of 07-10 AM orders are served, against 91.4% in core zones: a **15.6 pp gap** (95% CI 14.9 to 16.2 pp, z = 56.1). The worst slot is **Whitefield at 8:00 (57.4% filled)**.
* It is a **supply-timing problem, not a demand problem**: demand shape is the same as in core zones, but only 41% of outer pros work morning-capable shifts (core: 55%), so outer zones run 1.12 orders per rostered pro-hour at 7-10 AM versus 0.86.
* Controlling for that supply ratio removes **64%** of the outer-morning effect in a binomial GLM (odds ratio 0.43 -> 0.74).
* 63% of the failed outer-morning orders end as "no pro free within 4 minutes".
* **What a re-roster can and cannot do (simulated).** Moving 16% of outer-zone pros from Mid to **Early** shifts lifts 07-10 AM fill by **7.2 pp** (range 4.9 to 9.1 over 5 reruns), i.e. about **46% of the gap**. It is not free: 12-17 fill changes by -3.3 pp, and the move only pays back if the bonus per re-rostered pro-day stays under about **Rs 111**.

## 1. Localise
![failed heatmap](figs/rca_1_failed_heatmap.png)

Failures concentrate in two places: the 07-10 AM block of the three outer zones, and the 17-20 evening peak everywhere (a smaller, different problem).

## 2. Metric tree
```
Fill rate = placed -> assigned -> completed
  unserved (outer, 07-10) = 24.2% of orders
    no pro free within 4 min    15.3%   <- supply
    customer cancelled (ETA)    6.9%   <- slow ETA, a symptom of thin supply
    pro no-show / no accept     rest
  (core, 07-10: no-supply 5.0%)
```

## 3. Hypotheses
| Hypothesis | Verdict | Evidence |
|---|---|---|
| H1 Demand is spiking in the morning | **Rejected** | 7-10 AM is 28.6% of outer-zone orders vs 28.6% in core zones - same shape. Outer morning demand grows 0.1% per week, in line with the rest of the business. |
| H2 Too few pros are online in the morning | **Confirmed** | Outer zones carry 1.12 orders per rostered pro-hour at 7-10 AM vs 0.86 in core zones. Only 41% of outer pros work morning-capable shifts (Early/Split) vs 55% in core. |
| H3 Pros decline / dispatch is slow | **Secondary** | Outright 'no pro accepted' is only 1.0% of outer morning orders. But thin supply stretches ETAs (p90 14.9 min vs 7.1 in core) and customers cancel (6.9% of orders). |
| H4 Rain is the culprit | **Minor** | Outer morning fill is 77.1% on dry days vs 71.7% on rainy days - a 5.4 pp effect, far smaller than the 16 pp core-vs-outer gap. |
| H5 It is a skill-mix (cooking) issue | **Partly: a second leak** | The outer-vs-core gap shows up in every category (83% vs 96% for non-cooking), so it is not skill mix. But cooking is under-supplied everywhere at 07-10 AM (74% core, 51% outer): only ~1 in 3 pros can cook. That is a separate, worth-its-own-analysis problem. |

![supply evidence](figs/rca_2_supply_evidence.png)

## 4. Is it statistically real?
* Two-proportion z-test, core vs outer 07-10 AM fill: z = 56.1, p < 0.001, gap = 15.6 pp.
* Binomial GLM on zone-hour-days (normal days), `fill ~ outer*morning + weekend + rain`: the outer x morning interaction has odds ratio **0.43**. Adding `log(orders per rostered pro-hour)` moves it to **0.74** (supply explains 64% of it); the log-supply coefficient is -1.63.

Caveat: that is an association on observational data. The what-if below is the causal test, and in this project it runs on the simulator.

## 5. What to do: simulated experiment
Move a share of outer-zone pros from **Mid (09:30-16:30)** to either **Early (06:45-13:30)** or **Split (07-11 and 17:30-22)**, starting 2026-09-28, and measure from 2026-09-28 to 2026-12-13. Five paired reruns (same seeds, only the roster differs). `d_` columns are changes versus baseline; `d_cm_at_bonus_X` is the change in contribution per day (3 outer zones, after top-ups) if each re-rostered pro-day costs Rs X.

| dest   |   conv_share |   base_morning_fill |   d_morning_fill |   d_morning_min |   d_morning_max |   d_midday_fill |   d_evening_fill |   d_completed_per_day |   d_cm_before_bonus |   bonus_pro_days_per_day |   breakeven_bonus_rs |   d_cm_at_bonus_0 |   d_cm_at_bonus_50 |   d_cm_at_bonus_100 |
|:-------|-------------:|--------------------:|-----------------:|----------------:|----------------:|----------------:|-----------------:|----------------------:|--------------------:|-------------------------:|---------------------:|------------------:|-------------------:|--------------------:|
| Early  |         0.08 |               71.36 |             3.88 |            2.33 |            5.52 |           -1.66 |            -0.4  |                  7.67 |              610.68 |                     5.04 |                  121 |               611 |                359 |                 107 |
| Early  |         0.16 |               71.36 |             7.24 |            4.88 |            9.12 |           -3.25 |            -0.29 |                 12.35 |             1094.4  |                     9.87 |                  111 |              1094 |                601 |                 107 |
| Early  |         0.24 |               71.36 |            11.07 |            9.12 |           13.6  |           -5.85 |            -0.45 |                 12.97 |             1303.61 |                    15.55 |                   84 |              1304 |                526 |                -251 |
| Split  |         0.08 |               71.36 |             3.95 |            2.62 |            5.08 |           -3.2  |             2.1  |                  6.91 |              239.6  |                     5.04 |                   48 |               240 |                -12 |                -264 |
| Split  |         0.16 |               71.36 |             7.5  |            5.9  |            9.04 |           -7.25 |             3.54 |                  5.24 |             -121.01 |                     9.87 |                  -12 |              -121 |               -615 |               -1108 |
| Split  |         0.24 |               71.36 |            10.61 |            8.53 |           12.67 |          -13.43 |             4.82 |                 -0.1  |             -853.14 |                    15.55 |                  -55 |              -853 |              -1631 |               -2408 |

![what-if](figs/rca_3_whatif.png)

How to read it:
* The morning gain is real and grows with the share moved, but **every option takes capacity out of midday**, so total fill gains are smaller than the morning gain suggests (completed orders per day change by only 12.4 at the best setting).
* **Split** helps evening as well (it covers the 17-22 peak) but hurts midday more; **Early** is the gentler move.
* Contribution is the binding constraint: at the best setting (16% to Early) the change is Rs 1,094/day before any bonus, Rs 601/day at a Rs 50 bonus, and it breaks even at about Rs 111 per pro-day. A flat Rs 150 bonus would destroy value.

## 6. What is it worth?
* Outer-morning unserved orders: about **246 per week**, roughly **Rs 42,313** of net revenue and **Rs 9,681** of contribution (at Rs 39.4/order before top-ups) per week.
* A failed first order cuts 30-day repeat from **47.1%** (on time) to **30.0%** (gap 17.1 pp, 95% CI 15.9 to 18.3). That is about **10 repeat customers lost per week** from outer-morning first orders alone. This is not counted in the contribution figure above, so the case is conservative.

## Recommendation
1. **Pilot, don't roll out.** In one outer zone, move about 16% of Mid pros to Early shifts with a small bonus (well under the Rs 111 break-even), and run a zone-pair test against a matched control. Expect roughly 7.2 pp at 07-10 AM, not the full 15.6 pp gap.
2. **The rest of the gap needs more morning-capable supply, not just reshuffling**: targeted hiring or incentives for early slots in the three outer zones. Size it with the capacity curves in `forecast.py` (about 0.86 orders per rostered pro-hour is what core zones sustain).
3. Track **orders per rostered pro-hour by zone x hour** daily, with alerts from the capacity curves.
4. Separately, look at **cook-capable pro supply**: cooking fills at 74% even in core zones at 07-10 AM.

## Limits
Simulated world; the planted mechanism is the one found. Real data will be messier: pro acceptance logs, actual distances, and multiple causes at once. The reusable part is the sequence: localise, decompose, test hypotheses, quantify, then experiment.
