#!/usr/bin/env python3
"""Root-cause analysis: "Why does fill rate drop between 7-10 AM in some zones?"

Framework
  1. Where is it?        fill-rate heatmap (zone x hour)             -> localise
  2. What breaks?        failure-reason breakdown                    -> metric tree
  3. Why?                five hypotheses, each tested with data      -> demand / supply / dispatch / weather / skills
  4. Is it significant?  two-proportion test + binomial GLM; does supply "explain away" the gap?
  5. What to do?         what-if experiment on the simulator: re-roster Mid -> Early shifts
  6. What is it worth?   revenue / contribution at stake, plus the repeat-customer effect

Outputs: reports/rca_morning_fill_rate.md, reports/key_numbers.json, reports/figs/rca_*.png
"""
import json
import os
from decimal import ROUND_HALF_UP, Decimal
import sqlite3
import sys
import warnings

import numpy as np
import pandas as pd
import statsmodels.api as sm
import statsmodels.formula.api as smf
from scipy import stats

sys.path.insert(0, os.path.dirname(__file__))
import simulate as S  # noqa: E402
import style  # noqa: E402

warnings.filterwarnings("ignore")
style.apply()
import matplotlib.pyplot as plt  # noqa: E402

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
REP, FIG = os.path.join(ROOT, "reports"), os.path.join(ROOT, "reports", "figs")
con = sqlite3.connect(os.path.join(ROOT, "data", "snabbit_synthetic.db"))

o = pd.read_sql("SELECT o.*, z.zone_type, z.zone_name FROM orders o JOIN zones z USING(zone_id)", con)
cal = pd.read_sql("SELECT * FROM calendar", con)
wx = pd.read_sql("SELECT * FROM weather", con)
sup = pd.read_sql("SELECT * FROM pro_supply_hourly", con)
pros = pd.read_sql("SELECT p.*, z.zone_type FROM pros p JOIN zones z USING(zone_id)", con)
zones = pd.read_sql("SELECT * FROM zones", con)
normal_days = set(cal[cal.festival_phase.isin(["none", "holiday"])].date)
o["done"] = (o.status == "completed").astype(int)
o["morning"] = o.order_hour.between(7, 9)
o["outer"] = (o.zone_type == "outer").astype(int)
on = o[o.order_date.isin(normal_days)]
N = {}  # numbers that other deliverables reuse


def pct(x):
    return round(100 * float(x), 1)


# ------------------------------------------------------------------ 1. localise
fill_zh = on.pivot_table(index="zone_name", columns="order_hour", values="done", aggfunc="mean")
fill_zh = fill_zh.loc[zones.sort_values(["zone_type", "zone_id"]).zone_name]
fig, ax = plt.subplots(figsize=(9.5, 4.6))
failed = (1 - fill_zh) * 100
im = ax.imshow(failed.values, cmap="Blues", vmin=0, vmax=45, aspect="auto")
ax.set_xticks(range(failed.shape[1]))
ax.set_xticklabels([f"{h}" for h in failed.columns], fontsize=8)
ax.set_yticks(range(failed.shape[0]))
ax.set_yticklabels(failed.index, fontsize=8)
ax.grid(False)
for i in range(failed.shape[0]):
    for j in range(failed.shape[1]):
        v = failed.values[i, j]
        ax.text(j, i, f"{v:.0f}", ha="center", va="center", fontsize=6.5, color="white" if v > 25 else style.INK)
ax.set_xlabel("hour of day the order was placed")
ax.set_title("Share of orders NOT served (%), normal days   -   outer zones at the bottom")
ax.axhline(8.5, color=style.ORANGE, lw=1.2)
plt.colorbar(im, ax=ax, fraction=0.03, label="% orders not served")
plt.tight_layout()
plt.savefig(os.path.join(FIG, "rca_1_failed_heatmap.png"))
plt.close()

mc = on[on.morning & (on.zone_type == "core")]
mo = on[on.morning & (on.zone_type == "outer")]
N["morning_fill_core"], N["morning_fill_outer"] = pct(mc.done.mean()), pct(mo.done.mean())
N["gap_pp"] = round(N["morning_fill_core"] - N["morning_fill_outer"], 1)
worst = fill_zh.stack().sort_values().head(1)
N["worst_zone"], N["worst_hour"], N["worst_fill"] = worst.index[0][0], int(worst.index[0][1]), pct(worst.iloc[0])

# ------------------------------------------------------------------ 2. what breaks
reasons = (on[on.morning].groupby("zone_type").status.value_counts(normalize=True).unstack().fillna(0) * 100).round(1)
reasons.to_csv(os.path.join(REP, "rca_failure_reasons_morning.csv"))
N["outer_morning_no_supply_pct"] = float(reasons.loc["outer", "unfilled_no_supply"])
N["outer_morning_cancel_pct"] = float(reasons.loc["outer", "cancelled_by_customer"])
N["core_morning_no_supply_pct"] = float(reasons.loc["core", "unfilled_no_supply"])
share_no_supply = N["outer_morning_no_supply_pct"] / (100 - N["morning_fill_outer"])

# ------------------------------------------------------------------ 3. hypotheses
H = []
# H1 demand spike?
share = on.assign(m=on.morning).groupby(["zone_type"]).apply(lambda d: d[d.m].shape[0] / d.shape[0])
dpz = on.groupby(["zone_type", "order_date", "zone_id"]).size().groupby("zone_type").mean()
wk = o.assign(w=(pd.to_datetime(o.order_date) - pd.Timestamp("2026-08-03")).dt.days // 7)
wk = wk[wk.morning & (wk.zone_type == "outer") & wk.order_date.isin(normal_days)].groupby("w").size()
trend = np.polyfit(wk.index, wk.values, 1)[0] / wk.mean()
H.append(("H1 Demand is spiking in the morning", "Rejected",
          f"7-10 AM is {pct(share['outer'])}% of outer-zone orders vs {pct(share['core'])}% in core zones - same shape. "
          f"Outer morning demand grows {100 * trend:.1f}% per week, in line with the rest of the business."))

# H2 supply gap
s = sup[sup.date.isin(normal_days)].merge(zones[["zone_id", "zone_type"]], on="zone_id")
dem = on.groupby(["order_date", "zone_id", "order_hour"]).agg(placed=("done", "size"), done=("done", "sum")).reset_index()
dem = dem.rename(columns={"order_date": "date", "order_hour": "hour"})
zh = s.merge(dem, on=["date", "zone_id", "hour"], how="left").fillna({"placed": 0, "done": 0})
zh = zh[zh.placed > 0].copy()
zh["x"] = zh.placed / zh.rostered_pro_hours.clip(lower=0.5)
zh["morning"] = zh.hour.between(7, 9).astype(int)
zh["outer"] = (zh.zone_type == "outer").astype(int)
zh["weekend"] = pd.to_datetime(zh.date).dt.dayofweek.ge(5).astype(int)
zh = zh.merge(zones[["zone_id", "city"]], on="zone_id").merge(wx, left_on=["date", "city"], right_on=["date", "city"])
zh["fill_rate"] = zh.done / zh.placed
xm = zh[zh.morning == 1].groupby("zone_type").apply(lambda d: d.placed.sum() / d.rostered_pro_hours.sum())
N["x_core_morning"], N["x_outer_morning"] = round(float(xm["core"]), 2), round(float(xm["outer"]), 2)
mix = pros[pd.to_datetime(pros.joined_date) <= pd.Timestamp("2026-08-03")]
mix = mix.groupby("zone_type").shift_type.value_counts(normalize=True).unstack().fillna(0)
early_split = (mix["Early"] + mix["Split"]) * 100
N["morning_shift_share_core"], N["morning_shift_share_outer"] = pct(early_split["core"] / 100), pct(early_split["outer"] / 100)
H.append(("H2 Too few pros are online in the morning", "Confirmed",
          f"Outer zones carry {xm['outer']:.2f} orders per rostered pro-hour at 7-10 AM vs {xm['core']:.2f} in core zones. "
          f"Only {early_split['outer']:.0f}% of outer pros work morning-capable shifts (Early/Split) vs {early_split['core']:.0f}% in core."))

# H3 dispatch / acceptance / ETA
c = on[(on.status == "completed") & on.morning]
p90 = c.groupby("zone_type").eta_min.quantile(0.9)
no_acc = on[on.morning].groupby("zone_type").apply(lambda d: (d.status == "unfilled_no_acceptance").mean() * 100)
N["eta_p90_core"], N["eta_p90_outer"] = round(float(p90["core"]), 1), round(float(p90["outer"]), 1)
H.append(("H3 Pros decline / dispatch is slow", "Secondary",
          f"Outright 'no pro accepted' is only {no_acc['outer']:.1f}% of outer morning orders. But thin supply stretches ETAs "
          f"(p90 {p90['outer']:.1f} min vs {p90['core']:.1f} in core) and customers cancel "
          f"({N['outer_morning_cancel_pct']:.1f}% of orders)."))

# H4 weather
rain = on.merge(wx, left_on=["order_date", "city"], right_on=["date", "city"])
rm = rain[rain.morning & (rain.zone_type == "outer")].groupby("rain_flag").done.mean() * 100
H.append(("H4 Rain is the culprit", "Minor",
          f"Outer morning fill is {rm[0]:.1f}% on dry days vs {rm[1]:.1f}% on rainy days - a {rm[0] - rm[1]:.1f} pp effect, "
          f"far smaller than the {N['gap_pp']:.0f} pp core-vs-outer gap."))

# H5 category / skill
cc = on[on.morning].pivot_table(index="category", columns="zone_type", values="done", aggfunc="mean") * 100
N["cook_morning_core"], N["cook_morning_outer"] = round(float(cc.loc["Cooking", "core"]), 1), round(float(cc.loc["Cooking", "outer"]), 1)
others = cc.drop("Cooking")
N["other_morning_core"], N["other_morning_outer"] = round(float(others["core"].mean()), 1), round(float(others["outer"].mean()), 1)
H.append(("H5 It is a skill-mix (cooking) issue", "Partly: a second leak",
          f"The outer-vs-core gap shows up in every category ({N['other_morning_outer']:.0f}% vs {N['other_morning_core']:.0f}% for non-cooking), so it is not skill mix. "
          f"But cooking is under-supplied everywhere at 07-10 AM ({N['cook_morning_core']:.0f}% core, {N['cook_morning_outer']:.0f}% outer): only ~1 in 3 pros can cook. "
          "That is a separate, worth-its-own-analysis problem."))

# ------------------------------------------------------------------ 4. statistics
a, b = int(mc.done.sum()), len(mc)
c_, d_ = int(mo.done.sum()), len(mo)
z, pval = None, None
p_pool = (a + c_) / (b + d_)
z = (a / b - c_ / d_) / np.sqrt(p_pool * (1 - p_pool) * (1 / b + 1 / d_))
pval = 2 * (1 - stats.norm.cdf(abs(z)))
se = np.sqrt(a / b * (1 - a / b) / b + c_ / d_ * (1 - c_ / d_) / d_)
ci = ((a / b - c_ / d_) - 1.96 * se, (a / b - c_ / d_) + 1.96 * se)
N["gap_ci_low"], N["gap_ci_high"] = round(100 * ci[0], 1), round(100 * ci[1], 1)
N["z"] = round(float(z), 1)

m1 = smf.glm("fill_rate ~ outer * morning + weekend + rain_flag", data=zh, family=sm.families.Binomial(), freq_weights=zh.placed).fit()
m2 = smf.glm("fill_rate ~ outer * morning + weekend + rain_flag + np.log(x)", data=zh, family=sm.families.Binomial(), freq_weights=zh.placed).fit()
b1, b2 = m1.params["outer:morning"], m2.params["outer:morning"]
N["glm_beta_before"], N["glm_beta_after"] = round(float(b1), 3), round(float(b2), 3)
N["glm_or_before"], N["glm_or_after"] = round(float(np.exp(b1)), 2), round(float(np.exp(b2)), 2)
N["supply_explains_pct"] = round(100 * (1 - abs(b2) / abs(b1)), 0)
N["glm_logx_coef"] = round(float(m2.params["np.log(x)"]), 2)
pd.DataFrame({"model": ["without supply ratio", "with supply ratio"],
              "outer_x_morning_log_odds": [b1, b2], "odds_ratio": [np.exp(b1), np.exp(b2)],
              "p_value": [m1.pvalues["outer:morning"], m2.pvalues["outer:morning"]]}).to_csv(os.path.join(REP, "rca_glm.csv"), index=False)

# ------------------------------------------------------------------ evidence figure
fig, ax = plt.subplots(1, 2, figsize=(11, 3.8), gridspec_kw={"width_ratios": [1.6, 1]})
hx = zh.groupby(["zone_type", "hour"]).apply(lambda d: d.placed.sum() / d.rostered_pro_hours.sum()).unstack(0)
ax[0].plot(hx.index, hx["core"], color=style.BLUE, label="core zones")
ax[0].plot(hx.index, hx["outer"], color=style.ORANGE, label="outer zones")
ax[0].axvspan(6.6, 9.4, color="#f0f0f0", zorder=0)
ax[0].set_xlabel("hour of day")
ax[0].set_ylabel("orders per rostered pro-hour")
ax[0].set_title("Outer zones are stretched exactly at 7-10 AM")
ax[0].legend(fontsize=8, loc="upper right")
bottoms = np.zeros(2)
for shift, col in zip(["Early", "Split", "Mid", "Late"], [style.BLUE, style.AQUA, style.YELLOW, style.ORANGE]):
    vals = np.array([mix.loc["core", shift], mix.loc["outer", shift]]) * 100
    ax[1].bar(["core", "outer"], vals, 0.55, bottom=bottoms, color=col, label=shift, edgecolor="white", linewidth=1.5)
    for i, v in enumerate(vals):
        ax[1].text(i, bottoms[i] + v / 2, f"{v:.0f}%", ha="center", va="center", fontsize=8, color="white" if col != style.YELLOW else style.INK)
    bottoms += vals
ax[1].set_title("Shift mix of the roster")
ax[1].legend(fontsize=8, bbox_to_anchor=(1.0, 1.0))
ax[1].grid(False)
plt.tight_layout()
plt.savefig(os.path.join(FIG, "rca_2_supply_evidence.png"))
plt.close()

# ------------------------------------------------------------------ 5. what-if experiment (simulated)
START_DAY = 56
ALL_ZONES = S.ZONES
outer_zones = S.ZONES[S.ZONES.zone_type == "outer"].reset_index(drop=True)
base_cm = lambda t: (t["net_revenue"] - t["pro_payout"] - t["pg_fee"] - t["ops_cost"]).sum()  # noqa: E731


def window_metrics(tab):
    """Metrics for the 3 outer zones from 2026-09-28 (4 weeks after the roster change) to the end of data."""
    od, pdays = tab["orders"], tab["pro_days"]
    od = od[od.order_date >= "2026-09-28"]
    pdays = pdays[pdays.date >= "2026-09-28"]
    n_days = od.order_date.nunique()
    fill = lambda m: 100 * (m.status == "completed").mean()  # noqa: E731
    return dict(
        morning_fill=fill(od[od.order_hour.between(7, 9)]),
        midday_fill=fill(od[od.order_hour.between(12, 16)]),
        evening_fill=fill(od[od.order_hour >= 17]),
        completed_per_day=(od.status == "completed").sum() / n_days,
        cm_before_bonus_per_day=(base_cm(od) - pdays.topup.sum()) / n_days,
        bonus_pro_days_per_day=(pdays.incentive.sum() / S.EARLY_BONUS) / n_days,
    )


SEEDS = [20261215, 101, 202, 303, 404]
CONVS = [0.08, 0.16, 0.24]
DESTS = ["Early", "Split"]
rows = []
S.ZONES = outer_zones
orig_seed = S.SEED
print("running what-if simulations (outer zones only) ...", flush=True)
for seed in SEEDS:
    S.SEED = seed
    base = window_metrics(S.simulate("baseline", START_DAY, verbose=False))
    for dest in DESTS:
        S.CONV_TO = dest
        for cv in CONVS:
            S.CONV_SHARE = cv
            sc = window_metrics(S.simulate("reroster_outer", START_DAY, verbose=False))
            r = dict(seed=seed, dest=dest, conv_share=cv)
            for k in base:
                r["base_" + k], r["scn_" + k], r["d_" + k] = base[k], sc[k], sc[k] - base[k]
            rows.append(r)
S.SEED, S.ZONES, S.CONV_SHARE, S.CONV_TO = orig_seed, ALL_ZONES, 0.16, "Early"
ex = pd.DataFrame(rows)
ex.to_csv(os.path.join(REP, "rca_whatif_runs.csv"), index=False)
g = ex.groupby(["dest", "conv_share"])
summ = g.agg(
    base_morning_fill=("base_morning_fill", "mean"), d_morning_fill=("d_morning_fill", "mean"),
    d_morning_min=("d_morning_fill", "min"), d_morning_max=("d_morning_fill", "max"),
    d_midday_fill=("d_midday_fill", "mean"), d_evening_fill=("d_evening_fill", "mean"),
    d_completed_per_day=("d_completed_per_day", "mean"), d_cm_before_bonus=("d_cm_before_bonus_per_day", "mean"),
    bonus_pro_days_per_day=("scn_bonus_pro_days_per_day", "mean"),
).reset_index()
summ["breakeven_bonus_rs"] = (summ.d_cm_before_bonus / summ.bonus_pro_days_per_day).round(0)
for bonus in (0, 50, 100):
    summ[f"d_cm_at_bonus_{bonus}"] = (summ.d_cm_before_bonus - bonus * summ.bonus_pro_days_per_day).round(0)
summ = summ.round(2)
summ.to_csv(os.path.join(REP, "rca_whatif_summary.csv"), index=False)
print(summ.to_string(index=False))
BONUS_PLAN = 50
best = summ.loc[summ[f"d_cm_at_bonus_{BONUS_PLAN}"].idxmax()]
N["wi_dest"], N["wi_conv"], N["wi_bonus"] = best.dest, float(best.conv_share), BONUS_PLAN
for k in ["base_morning_fill", "d_morning_fill", "d_morning_min", "d_morning_max", "d_midday_fill", "d_evening_fill", "d_completed_per_day",
          "d_cm_before_bonus", "breakeven_bonus_rs", f"d_cm_at_bonus_{BONUS_PLAN}"]:
    N["wi_" + k] = float(Decimal(str(round(float(best[k]), 4))).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP))
N["wi_closes_pct_of_gap"] = round(100 * N["wi_d_morning_fill"] / N["gap_pp"])

fig, ax = plt.subplots(1, 3, figsize=(11.5, 3.6))
w = 0.38
xs = np.arange(len(CONVS))
for j, (dest, col) in enumerate([("Early", style.BLUE), ("Split", style.ORANGE)]):
    d = summ[summ.dest == dest].set_index("conv_share").loc[CONVS]
    for a_, key, ttl in [(ax[0], "d_morning_fill", "07-10 fill (pp)"), (ax[1], "d_midday_fill", "12-17 fill (pp)")]:
        a_.bar(xs + (j - 0.5) * w, d[key], w, color=col, label=f"Mid -> {dest}")
    ax[2].bar(xs + (j - 0.5) * w, d[f"d_cm_at_bonus_{BONUS_PLAN}"], w, color=col, label=f"Mid -> {dest}")
for a_, ttl in zip(ax, ["Change in 07-10 AM fill (pp)", "Change in 12-17 fill (pp)", f"Contribution change, Rs/day (Rs {BONUS_PLAN} bonus)"]):
    a_.set_xticks(xs)
    a_.set_xticklabels([f"{int(c * 100)}% of pros" for c in CONVS], fontsize=8)
    a_.set_title(ttl, fontsize=10)
    a_.axhline(0, color=style.MUTED, lw=0.8)
ax[0].legend(fontsize=8)
plt.tight_layout()
plt.savefig(os.path.join(FIG, "rca_3_whatif.png"))
plt.close()

# ------------------------------------------------------------------ 6. size of the prize
cmo = (on[on.status == "completed"].net_revenue - on[on.status == "completed"].pro_payout - on[on.status == "completed"].pg_fee
       - on[on.status == "completed"].ops_cost).mean()
om = o[o.morning & (o.zone_type == "outer")]
weeks = o.order_date.nunique() / 7
failed_om = (om.status != "completed").sum()
N["outer_morning_failed_orders_per_week"] = round(failed_om / weeks)
N["outer_morning_failed_orders_total"] = int(failed_om)
N["outer_morning_rev_lost_per_week"] = round(float((om[om.status != "completed"].list_price - om[om.status != "completed"].discount).sum() / weeks))
N["cm_per_order_before_topup"] = round(float(cmo), 1)
N["outer_morning_cm_lost_per_week"] = round(N["outer_morning_failed_orders_per_week"] * cmo)
fo = o[(o.is_first_order == 1) & (o.order_date <= "2026-11-13")].copy()
later = o[(o.is_first_order == 0) & (o.status == "completed")][["customer_id", "order_ts"]].rename(columns={"order_ts": "t2"})
fo["exp"] = np.where(fo.status != "completed", "failed", np.where(fo.eta_min > 10, "late", "on_time"))
mm = fo.merge(later, on="customer_id", how="left")
mm["rep"] = (pd.to_datetime(mm.t2) > pd.to_datetime(mm.order_ts)) & (pd.to_datetime(mm.t2) <= pd.to_datetime(mm.order_ts) + pd.Timedelta(days=30))
r = mm.groupby("order_id").agg(exp=("exp", "first"), rep=("rep", "max"))
rep = r.groupby("exp").rep.agg(["mean", "size"])
N["repeat_on_time"], N["repeat_failed"], N["repeat_late"] = pct(rep.loc["on_time", "mean"]), pct(rep.loc["failed", "mean"]), pct(rep.loc["late", "mean"])
p1, n1, p2, n2 = rep.loc["on_time", "mean"], rep.loc["on_time", "size"], rep.loc["failed", "mean"], rep.loc["failed", "size"]
se2 = np.sqrt(p1 * (1 - p1) / n1 + p2 * (1 - p2) / n2)
N["repeat_gap_pp"] = round(100 * (p1 - p2), 1)
N["repeat_gap_ci"] = [round(100 * (p1 - p2 - 1.96 * se2), 1), round(100 * (p1 - p2 + 1.96 * se2), 1)]
new_fail_outer_morning = (om.is_first_order.eq(1) & om.status.ne("completed")).sum() / weeks
N["lost_repeat_customers_per_week"] = round(float(new_fail_outer_morning * (p1 - p2)))

json.dump(N, open(os.path.join(REP, "key_numbers.json"), "w"), indent=2)

# ------------------------------------------------------------------ report
verdict_rows = "\n".join(f"| {h} | **{v}** | {e} |" for h, v, e in H)
md = f"""# Root-cause analysis: why does fill rate drop at 7-10 AM in some zones?

> **Synthetic data.** Every number below comes from a simulated marketplace (see `src/simulate.py`), not from Snabbit.
> The value is the method; it runs unchanged on real tables with the same columns.

## TL;DR
* In **outer zones** only {N['morning_fill_outer']}% of 07-10 AM orders are served, against {N['morning_fill_core']}% in core zones: a **{N['gap_pp']} pp gap** (95% CI {N['gap_ci_low']} to {N['gap_ci_high']} pp, z = {N['z']}). The worst slot is **{N['worst_zone']} at {N['worst_hour']}:00 ({N['worst_fill']}% filled)**.
* It is a **supply-timing problem, not a demand problem**: demand shape is the same as in core zones, but only {N['morning_shift_share_outer']:.0f}% of outer pros work morning-capable shifts (core: {N['morning_shift_share_core']:.0f}%), so outer zones run {N['x_outer_morning']} orders per rostered pro-hour at 7-10 AM versus {N['x_core_morning']}.
* Controlling for that supply ratio removes **{N['supply_explains_pct']:.0f}%** of the outer-morning effect in a binomial GLM (odds ratio {N['glm_or_before']} -> {N['glm_or_after']}).
* {share_no_supply:.0%} of the failed outer-morning orders end as "no pro free within 4 minutes".
* **What a re-roster can and cannot do (simulated).** Moving {int(N['wi_conv'] * 100)}% of outer-zone pros from Mid to **{N['wi_dest']}** shifts lifts 07-10 AM fill by **{N['wi_d_morning_fill']} pp** (range {N['wi_d_morning_min']} to {N['wi_d_morning_max']} over 5 reruns), i.e. about **{N['wi_closes_pct_of_gap']}% of the gap**. It is not free: 12-17 fill changes by {N['wi_d_midday_fill']} pp, and the move only pays back if the bonus per re-rostered pro-day stays under about **Rs {N['wi_breakeven_bonus_rs']:.0f}**.

## 1. Localise
![failed heatmap](figs/rca_1_failed_heatmap.png)

Failures concentrate in two places: the 07-10 AM block of the three outer zones, and the 17-20 evening peak everywhere (a smaller, different problem).

## 2. Metric tree
```
Fill rate = placed -> assigned -> completed
  unserved (outer, 07-10) = {100 - N['morning_fill_outer']:.1f}% of orders
    no pro free within 4 min    {N['outer_morning_no_supply_pct']:.1f}%   <- supply
    customer cancelled (ETA)    {N['outer_morning_cancel_pct']:.1f}%   <- slow ETA, a symptom of thin supply
    pro no-show / no accept     rest
  (core, 07-10: no-supply {N['core_morning_no_supply_pct']:.1f}%)
```

## 3. Hypotheses
| Hypothesis | Verdict | Evidence |
|---|---|---|
{verdict_rows}

![supply evidence](figs/rca_2_supply_evidence.png)

## 4. Is it statistically real?
* Two-proportion z-test, core vs outer 07-10 AM fill: z = {N['z']}, p < 0.001, gap = {N['gap_pp']} pp.
* Binomial GLM on zone-hour-days (normal days), `fill ~ outer*morning + weekend + rain`: the outer x morning interaction has odds ratio **{N['glm_or_before']}**. Adding `log(orders per rostered pro-hour)` moves it to **{N['glm_or_after']}** (supply explains {N['supply_explains_pct']:.0f}% of it); the log-supply coefficient is {N['glm_logx_coef']}.

Caveat: that is an association on observational data. The what-if below is the causal test, and in this project it runs on the simulator.

## 5. What to do: simulated experiment
Move a share of outer-zone pros from **Mid (09:30-16:30)** to either **Early (06:45-13:30)** or **Split (07-11 and 17:30-22)**, starting 2026-09-28, and measure from 2026-09-28 to 2026-12-13. Five paired reruns (same seeds, only the roster differs). `d_` columns are changes versus baseline; `d_cm_at_bonus_X` is the change in contribution per day (3 outer zones, after top-ups) if each re-rostered pro-day costs Rs X.

{summ.to_markdown(index=False)}

![what-if](figs/rca_3_whatif.png)

How to read it:
* The morning gain is real and grows with the share moved, but **every option takes capacity out of midday**, so total fill gains are smaller than the morning gain suggests (completed orders per day change by only {N['wi_d_completed_per_day']} at the best setting).
* **Split** helps evening as well (it covers the 17-22 peak) but hurts midday more; **Early** is the gentler move.
* Contribution is the binding constraint: at the best setting ({int(N['wi_conv'] * 100)}% to {N['wi_dest']}) the change is Rs {N['wi_d_cm_before_bonus']:,.0f}/day before any bonus, Rs {N['wi_d_cm_at_bonus_50']:,.0f}/day at a Rs {N['wi_bonus']} bonus, and it breaks even at about Rs {N['wi_breakeven_bonus_rs']:.0f} per pro-day. A flat Rs 150 bonus would destroy value.

## 6. What is it worth?
* Outer-morning unserved orders: about **{N['outer_morning_failed_orders_per_week']:,} per week**, roughly **Rs {N['outer_morning_rev_lost_per_week']:,}** of net revenue and **Rs {N['outer_morning_cm_lost_per_week']:,}** of contribution (at Rs {N['cm_per_order_before_topup']}/order before top-ups) per week.
* A failed first order cuts 30-day repeat from **{N['repeat_on_time']}%** (on time) to **{N['repeat_failed']}%** (gap {N['repeat_gap_pp']} pp, 95% CI {N['repeat_gap_ci'][0]} to {N['repeat_gap_ci'][1]}). That is about **{N['lost_repeat_customers_per_week']} repeat customers lost per week** from outer-morning first orders alone. This is not counted in the contribution figure above, so the case is conservative.

## Recommendation
1. **Pilot, don't roll out.** In one outer zone, move about {int(N['wi_conv'] * 100)}% of Mid pros to {N['wi_dest']} shifts with a small bonus (well under the Rs {N['wi_breakeven_bonus_rs']:.0f} break-even), and run a zone-pair test against a matched control. Expect roughly {N['wi_d_morning_fill']} pp at 07-10 AM, not the full {N['gap_pp']} pp gap.
2. **The rest of the gap needs more morning-capable supply, not just reshuffling**: targeted hiring or incentives for early slots in the three outer zones. Size it with the capacity curves in `forecast.py` (about {N['x_core_morning']} orders per rostered pro-hour is what core zones sustain).
3. Track **orders per rostered pro-hour by zone x hour** daily, with alerts from the capacity curves.
4. Separately, look at **cook-capable pro supply**: cooking fills at {N['cook_morning_core']:.0f}% even in core zones at 07-10 AM.

## Limits
Simulated world; the planted mechanism is the one found. Real data will be messier: pro acceptance logs, actual distances, and multiple causes at once. The reusable part is the sequence: localise, decompose, test hypotheses, quantify, then experiment.
"""
open(os.path.join(REP, "rca_morning_fill_rate.md"), "w").write(md)
print(md[:3500])
