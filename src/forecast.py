#!/usr/bin/env python3
"""Hourly demand forecast per zone + conversion into a staffing plan.

Target   : orders PLACED per zone x hour (demand, not completions - completions are censored by supply).
Horizon  : 7 days ahead. Every feature uses data at least 7 days old, so a forecast made on Sunday
           for Mon..Sun never peeks at the future.
Models   : seasonal-naive (same hour last week), 4-week seasonal average, LightGBM (Poisson).
Backtest : rolling origin, 6 weekly origins (the last 6 weeks, which include Diwali).
Output   : reports/forecast_*.csv, reports/figs/forecast_*.png, staffing gap for the coming week.
"""
import os
import sqlite3
import warnings

import lightgbm as lgb
import numpy as np
import pandas as pd

import style

warnings.filterwarnings("ignore")
style.apply()
import matplotlib.pyplot as plt  # noqa: E402

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
con = sqlite3.connect(os.path.join(ROOT, "data", "snabbit_synthetic.db"))
REP = os.path.join(ROOT, "reports")
FIG = os.path.join(REP, "figs")
HOURS = list(range(7, 22))
HORIZON = 7

# ----------------------------------------------------------------------------- data
orders = pd.read_sql("SELECT order_date date, zone_id, order_hour hour, COUNT(*) y FROM orders GROUP BY 1,2,3", con)
cal = pd.read_sql("SELECT * FROM calendar", con, parse_dates=["date"])
zones = pd.read_sql("SELECT * FROM zones", con)
sup = pd.read_sql("SELECT * FROM pro_supply_hourly", con, parse_dates=["date"])
orders["date"] = pd.to_datetime(orders["date"])

last = cal["date"].max()
future_dates = pd.date_range(last + pd.Timedelta(days=1), periods=HORIZON)
all_dates = pd.date_range(cal["date"].min(), future_dates[-1])

grid = pd.MultiIndex.from_product([all_dates, zones.zone_id, HOURS], names=["date", "zone_id", "hour"]).to_frame(index=False)
grid = grid.merge(orders, how="left", on=["date", "zone_id", "hour"])
grid.loc[grid.date <= last, "y"] = grid.loc[grid.date <= last, "y"].fillna(0)  # no orders = 0 demand
grid = grid.merge(zones[["zone_id", "city", "zone_type"]], on="zone_id")

# calendar incl. future days (no known festival / promo after the data ends)
fut = pd.DataFrame({"date": future_dates})
fut["dow"] = fut.date.dt.dayofweek
fut["is_weekend"] = (fut.dow >= 5).astype(int)
fut["festival_phase"] = "none"
fut["promo_city"] = None
cal_all = pd.concat([cal[["date", "dow", "is_weekend", "festival_phase", "promo_city"]], fut], ignore_index=True)
grid = grid.merge(cal_all, on="date")
grid["day_idx"] = (grid.date - all_dates[0]).dt.days
grid["promo"] = (grid.promo_city == grid.city).astype(int)
phase_code = {"none": 0, "holiday": 1, "pre_diwali": 2, "diwali": 3, "post_diwali": 4}
grid["phase"] = grid.festival_phase.map(phase_code)
grid["zone_code"] = grid.zone_id.astype("category").cat.codes
grid["outer"] = (grid.zone_type == "outer").astype(int)
grid = grid.sort_values(["zone_id", "hour", "date"]).reset_index(drop=True)

# lag features - all >= 7 days
g = grid.groupby(["zone_id", "hour"])["y"]
for k in (7, 14, 21, 28):
    grid[f"lag{k}"] = g.shift(k)
grid["avg4"] = grid[["lag7", "lag14", "lag21", "lag28"]].mean(axis=1)
daily = grid.groupby(["zone_id", "date"], as_index=False)["y"].sum().sort_values(["zone_id", "date"])
daily["lvl7"] = daily.groupby("zone_id")["y"].transform(lambda s: s.rolling(7, min_periods=7).mean().shift(7))
daily["lvl28"] = daily.groupby("zone_id")["y"].transform(lambda s: s.rolling(28, min_periods=14).mean().shift(7))
grid = grid.merge(daily[["zone_id", "date", "lvl7", "lvl28"]], on=["zone_id", "date"])
grid["momentum"] = grid.lvl7 / grid.lvl28
FEATS = ["zone_code", "outer", "hour", "dow", "is_weekend", "phase", "promo", "day_idx",
         "lag7", "lag14", "lag21", "lag28", "avg4", "lvl7", "lvl28", "momentum"]

PARAMS = dict(objective="poisson", learning_rate=0.05, num_leaves=31, min_data_in_leaf=40,
              feature_fraction=0.9, bagging_fraction=0.9, bagging_freq=1, verbose=-1, seed=7)
QPARAMS = dict(PARAMS, objective="quantile", alpha=0.9)


def fit_predict(train, test):
    m = lgb.train(PARAMS, lgb.Dataset(train[FEATS], train.y), num_boost_round=350)
    q = lgb.train(QPARAMS, lgb.Dataset(train[FEATS], train.y), num_boost_round=250)
    return m.predict(test[FEATS]), q.predict(test[FEATS]), m


# ----------------------------------------------------------------------------- rolling-origin backtest
N_ORIGINS = 6
origins = [last - pd.Timedelta(days=7 * k) for k in range(N_ORIGINS, 0, -1)]  # a Sunday each
preds = []
for o in origins:
    train = grid[(grid.date <= o) & (grid.day_idx >= 28)]
    test = grid[(grid.date > o) & (grid.date <= o + pd.Timedelta(days=HORIZON))].copy()
    test["naive_lag7"] = test.lag7
    test["avg4_baseline"] = test.avg4
    test["lgbm"], test["lgbm_p90"], _ = fit_predict(train, test)
    test["origin"] = o
    preds.append(test)
bt = pd.concat(preds, ignore_index=True)
bt["week_start"] = bt.origin + pd.Timedelta(days=1)
MODELS = ["naive_lag7", "avg4_baseline", "lgbm"]


def wape(y, p):
    return np.abs(y - p).sum() / y.sum()


rows = []
for (wk), d in bt.groupby("week_start"):
    ph = d.festival_phase.unique()
    event = bool(set(ph) & {"pre_diwali", "diwali", "post_diwali"})
    for m in MODELS:
        dd = d.dropna(subset=[m])
        zd = dd.groupby(["zone_id", "date"])[["y", m]].sum()
        rows.append(dict(week_start=wk.date(), event_week=event, model=m,
                         wape_zone_hour=wape(dd.y, dd[m]), wape_zone_day=wape(zd.y, zd[m]),
                         bias_pct=100 * (dd[m].sum() / dd.y.sum() - 1)))
acc = pd.DataFrame(rows)
acc.to_csv(os.path.join(REP, "forecast_accuracy_by_week.csv"), index=False)
summ = (acc.assign(scope=np.where(acc.event_week, "Diwali weeks", "normal weeks"))
        .groupby(["scope", "model"])[["wape_zone_hour", "wape_zone_day", "bias_pct"]].mean().round(4).reset_index())
allw = acc.groupby("model")[["wape_zone_hour", "wape_zone_day", "bias_pct"]].mean().round(4).reset_index().assign(scope="all 6 weeks")
summ = pd.concat([summ, allw], ignore_index=True)
summ.to_csv(os.path.join(REP, "forecast_accuracy_summary.csv"), index=False)
print(summ.to_string(index=False))
from scipy.special import gammaln
def poisson_mad(mu):
    mu = np.maximum(mu, 1e-6)
    k = np.floor(mu)
    return 2 * np.exp(-mu + (k + 1) * np.log(mu) - gammaln(k + 1))
nf = bt[bt.festival_phase == "none"]
floor = float(poisson_mad(nf.lgbm).sum() / nf.lgbm.sum())
print(f"\nPoisson noise floor on zone-hour WAPE (if the forecast were the true mean): {floor:.3f}")
pd.DataFrame({"noise_floor_wape_zone_hour": [floor]}).to_csv(os.path.join(REP, "forecast_noise_floor.csv"), index=False)
cover = float((bt.y <= bt.lgbm_p90).mean())
normal_cover = float((bt[bt.festival_phase == "none"].y <= bt[bt.festival_phase == "none"].lgbm_p90).mean())
print(f"\nP90 coverage: all {cover:.3f}  non-event days {normal_cover:.3f}")
bt[["date", "zone_id", "hour", "y", "naive_lag7", "avg4_baseline", "lgbm", "lgbm_p90", "festival_phase"]].to_csv(
    os.path.join(REP, "forecast_backtest_predictions.csv"), index=False)

# ----------------------------------------------------------------------------- figures
fig, ax = plt.subplots(1, 2, figsize=(11, 3.8), gridspec_kw={"width_ratios": [1.15, 1]})
w = acc.pivot(index="week_start", columns="model", values="wape_zone_hour")[MODELS]
x = np.arange(len(w))
for i, (m, c, lab) in enumerate(zip(MODELS, ["#b3b3b3", style.ORANGE, style.BLUE], ["Same hour last week", "4-week average", "LightGBM"])):
    ax[0].bar(x + (i - 1) * 0.27, w[m] * 100, 0.25, color=c, label=lab)
ax[0].set_xticks(x)
ax[0].set_xticklabels([str(s)[5:] for s in w.index])
ax[0].set_ylabel("WAPE, zone x hour (%)")
ax[0].set_title("Forecast error by week (week starting)")
ax[0].legend(fontsize=8)
for xi, s in enumerate(w.index):
    if acc[(acc.week_start == s)].event_week.iloc[0]:
        ax[0].annotate("Diwali", (xi, w.loc[s].max() * 100 + 1), ha="center", fontsize=8, color=style.MUTED)
daily_bt = bt.groupby("date")[["y", "naive_lag7", "lgbm"]].sum()
ax[1].plot(daily_bt.index, daily_bt.y, color=style.INK, label="Actual", lw=2)
ax[1].plot(daily_bt.index, daily_bt.lgbm, color=style.BLUE, label="LightGBM", lw=1.6)
ax[1].plot(daily_bt.index, daily_bt.naive_lag7, color="#b3b3b3", label="Last week", lw=1.2)
ax[1].set_title("All zones, daily orders (out-of-sample)")
ax[1].legend(fontsize=8)
ax[1].tick_params(axis="x", rotation=30)
plt.tight_layout()
plt.savefig(os.path.join(FIG, "forecast_backtest.png"))
plt.close()

# ----------------------------------------------------------------------------- staffing conversion
# Idea: translate forecast demand into rostered pros using the *empirical* capacity of a zone-hour:
# how many orders per rostered pro-hour can the system take while still filling >= 92% of orders?
# This is estimated per zone type x day-part with isotonic regression on normal days (no Diwali).
from sklearn.isotonic import IsotonicRegression

TARGET_FILL = 0.92
normal = cal[cal.festival_phase.isin(["none", "holiday"])].date
s = sup[sup.date.isin(normal)].merge(zones[["zone_id", "zone_type"]], on="zone_id")
s = s.merge(orders[["date", "zone_id", "hour", "y"]], on=["date", "zone_id", "hour"], how="left").fillna({"y": 0})
done = pd.read_sql("SELECT order_date date, zone_id, order_hour hour, SUM(status='completed') done FROM orders GROUP BY 1,2,3", con, parse_dates=["date"])
s = s.merge(done, on=["date", "zone_id", "hour"], how="left").fillna({"done": 0})
s["util"] = s.busy_pro_hours / s.online_pro_hours
attendance = float(s.online_pro_hours.sum() / s.rostered_pro_hours.sum())


def daypart(h):
    return "morning 07-10" if h <= 9 else ("daytime 10-17" if h <= 16 else "evening 17-22")


s["daypart"] = s.hour.map(daypart)
s["x"] = s.y / s.rostered_pro_hours.clip(lower=0.5)  # orders per rostered pro-hour
bench, curves = [], {}
for (zt, dp), d in s[s.y > 0].groupby(["zone_type", "daypart"]):
    iso = IsotonicRegression(increasing=False, out_of_bounds="clip").fit(d.x, d.done / d.y, sample_weight=d.y)
    xs = np.linspace(d.x.min(), d.x.quantile(0.99), 300)
    fit = iso.predict(xs)
    ok = xs[fit >= TARGET_FILL]
    xstar = float(ok.max()) if len(ok) else float(xs[np.argmax(fit)])
    curves[(zt, dp)] = (xs, fit, xstar)
    bench.append(dict(zone_type=zt, daypart=dp, orders_per_rostered_pro_hour_at_target=round(xstar, 3),
                      current_orders_per_rostered_pro_hour=round(float(d.y.sum() / d.rostered_pro_hours.sum()), 3),
                      current_fill=round(float(d.done.sum() / d.y.sum()), 4)))
bench = pd.DataFrame(bench)
bench.to_csv(os.path.join(REP, "capacity_benchmark.csv"), index=False)
print("\ncapacity benchmark (orders per rostered pro-hour that still gives 92% fill):\n", bench.to_string(index=False))
print("attendance (online/rostered hours):", round(attendance, 3))

# utilisation vs fill (insight chart)
s["ub"] = (s.util * 20).round() / 20
curve = s.groupby("ub").apply(lambda d: pd.Series({"fill": d.done.sum() / d.y.sum(), "zone_hours": len(d)}))
curve = curve[(curve.zone_hours >= 100) & (curve.index <= 1.0)]
pd.DataFrame({"util_bucket": curve.index, "fill_rate": curve.fill.round(4), "zone_hours": curve.zone_hours}).to_csv(
    os.path.join(REP, "utilisation_vs_fill_curve.csv"), index=False)
fig, ax = plt.subplots(figsize=(5.6, 3.6))
ax.plot(curve.index * 100, curve.fill * 100, color=style.BLUE, marker="o", ms=5)
ax.set_xlabel("Pro utilisation in the zone-hour (%)")
ax.set_ylabel("Fill rate (%)")
ax.set_title("Fill rate drops fast above ~70% utilisation")
plt.tight_layout()
plt.savefig(os.path.join(FIG, "utilisation_vs_fill.png"))
plt.close()

fig, axs = plt.subplots(1, 3, figsize=(11, 3.4), sharey=True)
for a, dp in zip(axs, ["morning 07-10", "daytime 10-17", "evening 17-22"]):
    for zt, c in [("core", style.BLUE), ("outer", style.ORANGE)]:
        xs, fit, xstar = curves[(zt, dp)]
        a.plot(xs, fit * 100, color=c, label=f"{zt}")
    a.axhline(TARGET_FILL * 100, color=style.MUTED, lw=0.8, ls="--")
    a.set_title(dp, fontsize=10)
    a.set_xlabel("orders per rostered pro-hour")
axs[0].set_ylabel("fill rate (%)")
axs[0].legend(fontsize=8)
fig.suptitle("Capacity curves: how much demand a rostered pro-hour can absorb", x=0.01, ha="left", fontweight="bold", fontsize=12)
plt.tight_layout()
plt.savefig(os.path.join(FIG, "capacity_curves.png"))
plt.close()

# next-week forecast + staffing gap
train_all = grid[(grid.date <= last) & (grid.day_idx >= 28)]
nxt = grid[grid.date.isin(future_dates)].copy()
nxt["forecast"], nxt["forecast_p90"], model_full = fit_predict(train_all, nxt)
bm = bench.set_index(["zone_type", "daypart"]).orders_per_rostered_pro_hour_at_target
nxt["xstar"] = [bm[(zt, daypart(h))] for zt, h in zip(nxt.zone_type, nxt.hour)]
nxt["required_rostered_pros"] = nxt.forecast / nxt.xstar
nxt["required_rostered_pros_p90"] = nxt.forecast_p90 / nxt.xstar
cur = sup[sup.date > last - pd.Timedelta(days=28)].merge(cal[["date", "dow", "festival_phase"]], on="date")
cur = cur[cur.festival_phase.isin(["none", "holiday"])]
cur = cur.groupby(["zone_id", "dow", "hour"], as_index=False).rostered_pro_hours.mean().rename(columns={"rostered_pro_hours": "current_rostered_pros"})
nxt = nxt.merge(cur, on=["zone_id", "dow", "hour"], how="left")
nxt["gap_pros"] = nxt.required_rostered_pros - nxt.current_rostered_pros
out = nxt[["date", "zone_id", "zone_type", "hour", "forecast", "forecast_p90", "required_rostered_pros",
           "required_rostered_pros_p90", "current_rostered_pros", "gap_pros"]].round(2)
out.to_csv(os.path.join(REP, "forecast_next_week_staffing.csv"), index=False)
imp = pd.Series(model_full.feature_importance("gain"), index=FEATS).sort_values(ascending=False)
imp.round(0).to_csv(os.path.join(REP, "forecast_feature_importance.csv"), header=["gain"])

heat = out.merge(zones[["zone_id", "zone_name"]], on="zone_id").groupby(["zone_name", "zone_type", "hour"]).gap_pros.mean().reset_index()
heat.round(2).to_csv(os.path.join(REP, "staffing_gap_heatmap.csv"), index=False)
heat["daypart"] = heat.hour.map(daypart)
print("\navg gap in rostered pros by zone type x day-part (+ = short):")
print(heat.groupby(["zone_type", "daypart"]).gap_pros.mean().round(2).to_string())
tot = out.groupby("zone_type")[["required_rostered_pros", "current_rostered_pros"]].sum().round(0)
print(tot)

pv = heat.pivot_table(index="zone_name", columns="hour", values="gap_pros")
pv = pv.loc[zones.sort_values(["zone_type", "zone_id"]).zone_name.tolist()]
fig, ax = plt.subplots(figsize=(9, 4.4))
lim = float(np.nanmax(np.abs(pv.values)))
im = ax.imshow(pv.values, cmap="RdBu_r", vmin=-lim, vmax=lim, aspect="auto")
ax.set_xticks(range(len(pv.columns)))
ax.set_xticklabels([f"{h}:00" for h in pv.columns], fontsize=8, rotation=45)
ax.set_yticks(range(len(pv.index)))
ax.set_yticklabels(pv.index, fontsize=8)
ax.grid(False)
cb = plt.colorbar(im, ax=ax, fraction=0.03)
cb.set_label("pros short (+) / spare (-)")
ax.set_title("Coming week: rostered pros needed minus current roster")
plt.tight_layout()
plt.savefig(os.path.join(FIG, "staffing_gap_heatmap.png"))
plt.close()
print("\ntop features:\n", imp.head(6).round(0).to_string())
