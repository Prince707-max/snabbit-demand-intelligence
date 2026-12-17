# Three things I'd look at in my first 30 days

I built a simulated 10-minute home-services marketplace to practise this role's work: forecast demand, find where the promise breaks, and size a fix. The data is synthetic, so the figures below show my method, not your performance. These are the three things I would test on real data in my first 30 days.

## 1. Morning supply in the outer zones
In the simulation, outer zones serve 75.8% of 7 to 10 AM orders against 91.4% in core zones, with the same demand shape in both. Supply explains 64% of that gap in a regression: only 41% of outer pros work morning-capable shifts, against 55% in core.

Moving 16% of outer pros from mid-day to early shifts closed about 46% of the gap (+7.2 points). It cost 3.3 points of midday fill and breaks even at roughly Rs 111 of bonus per pro-day, so the rest needs new morning supply.

**First test on real data:** orders per rostered pro-hour by zone and hour, and each zone's shift mix.

## 2. What a failed first order costs
In the simulation, 47.1% of customers whose first order arrived on time ordered again within 30 days. After a late first order it was 38.5%, and after a failed one 30.0%. I built that behaviour into the simulator, so the real size is what needs measuring.

If real data shows a similar gap, a first-order reliability target is worth more than the lost order itself. It would justify supply spend in new zones before demand is pushed there.

**First test on real data:** 30-day repeat rate by first-order outcome, cut by zone and hour.

## 3. Festival weeks are a supply shock
In the simulation, orders on Diwali day fell 27% below a normal day, yet fill rate dropped from about 91% to 72% at its worst. I assumed pro attendance falls from 89% to as low as 41%, so the shortfall is on the supply side. Staffing should follow a forecast of attendance as well as demand.

On forecasting itself, LightGBM misses by 21.1% per zone-hour in normal weeks against 28.2% for "same hour last week". About 19% of that is randomness no model can remove. At zone-day level it only ties a 4-week average (7.7% against 7.6%), so the gain is in the roster, not in a fancier model.

**First test on real data:** pro attendance around the last two festivals, and whether rosters were sized to it.

## What I built
- Interactive dashboard: weekly fill rate, zone-by-hour failures, the forecast backtest and next week's staffing gaps
- 11 SQL queries, a LightGBM forecast, a root-cause analysis and the data generator: [add GitHub link]

I would value 10 minutes to hear which of these three your real data already answers.
