#!/usr/bin/env python3
"""Aggregate the SQLite database + model outputs into one small JSON file for the static dashboard."""
import json
import os
import sqlite3

import numpy as np
import pandas as pd

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
REP = os.path.join(ROOT, "reports")
con = sqlite3.connect(os.path.join(ROOT, "data", "snabbit_synthetic.db"))
q = lambda s: pd.read_sql(s, con)  # noqa: E731

zones = q("SELECT zone_id id, zone_name name, city, zone_type type FROM zones")
zid = {z: i for i, z in enumerate(zones.id)}

weekly = q("""
SELECT zone_id, CAST((julianday(order_date)-julianday('2026-08-03'))/7 AS INT) w,
       COUNT(*) placed, SUM(status='completed') done,
       SUM(status='completed' AND eta_min<=10) kept,
       SUM(net_revenue) rev,
       SUM(net_revenue-pro_payout-pg_fee-ops_cost) cm_pre
FROM orders GROUP BY 1,2""")
top = q("""SELECT zone_id, CAST((julianday(date)-julianday('2026-08-03'))/7 AS INT) w, SUM(topup) topup, SUM(incentive) inc
FROM pro_days GROUP BY 1,2""")
weekly = weekly.merge(top, on=["zone_id", "w"], how="left").fillna(0)
weekly["z"] = weekly.zone_id.map(zid)

zh = q("""
WITH n AS (SELECT date FROM calendar WHERE festival_phase IN ('none','holiday')),
d AS (SELECT order_date date, zone_id, order_hour hour, COUNT(*) placed, SUM(status='completed') done,
      SUM(status='completed' AND eta_min<=10) kept FROM orders GROUP BY 1,2,3)
SELECT s.zone_id, s.hour, SUM(COALESCE(d.placed,0)) placed, SUM(COALESCE(d.done,0)) done, SUM(COALESCE(d.kept,0)) kept,
       ROUND(SUM(s.rostered_pro_hours),1) rostered_ph, ROUND(SUM(s.online_pro_hours),1) online_ph, ROUND(SUM(s.busy_pro_hours),1) busy_ph
FROM pro_supply_hourly s JOIN n ON n.date=s.date LEFT JOIN d ON d.date=s.date AND d.zone_id=s.zone_id AND d.hour=s.hour
GROUP BY 1,2""")
zh["z"] = zh.zone_id.map(zid)

bt = pd.read_csv(os.path.join(REP, "forecast_backtest_predictions.csv"))
btd = bt.groupby(["date", "zone_id"], as_index=False)[["y", "naive_lag7", "avg4_baseline", "lgbm"]].sum()
btd["z"] = btd.zone_id.map(zid)

st = pd.read_csv(os.path.join(REP, "forecast_next_week_staffing.csv"))
st["dow"] = pd.to_datetime(st.date).dt.dayofweek
stz = st.groupby(["zone_id", "hour"], as_index=False)[["forecast", "required_rostered_pros", "current_rostered_pros", "gap_pros"]].mean()
stz["z"] = stz.zone_id.map(zid)
stday = st.groupby("date", as_index=False)[["forecast"]].sum()

cal = q("SELECT date, festival_name, festival_phase FROM calendar WHERE festival_phase<>'none'")
acc = pd.read_csv(os.path.join(REP, "forecast_accuracy_summary.csv"))
acc_w = pd.read_csv(os.path.join(REP, "forecast_accuracy_by_week.csv"))
whatif = pd.read_csv(os.path.join(REP, "rca_whatif_summary.csv"))
bench = pd.read_csv(os.path.join(REP, "capacity_benchmark.csv"))
keys = json.load(open(os.path.join(REP, "key_numbers.json")))
floor = float(pd.read_csv(os.path.join(REP, "forecast_noise_floor.csv")).iloc[0, 0])
curve = pd.read_csv(os.path.join(REP, "utilisation_vs_fill_curve.csv"))
repeat = pd.read_csv(os.path.join(REP, "sql_results", "05_first_order_experience_vs_repeat.csv"))


def rows(df, cols, nd=2):
    out = []
    for r in df[cols].itertuples(index=False):
        out.append([None if (isinstance(v, float) and np.isnan(v)) else (round(float(v), nd) if isinstance(v, (float, np.floating)) else (int(v) if isinstance(v, (np.integer,)) else v)) for v in r])
    return out


data = dict(
    generated="2026-12-15",
    zones=zones.to_dict("records"),
    weekly=dict(cols=["z", "w", "placed", "done", "kept", "rev", "cm_pre", "topup", "inc"], rows=rows(weekly, ["z", "w", "placed", "done", "kept", "rev", "cm_pre", "topup", "inc"], 0)),
    zh=dict(cols=["z", "hour", "placed", "done", "kept", "rostered_ph", "online_ph", "busy_ph"], rows=rows(zh, ["z", "hour", "placed", "done", "kept", "rostered_ph", "online_ph", "busy_ph"], 1)),
    bt=dict(cols=["date", "z", "y", "naive", "avg4", "lgbm"], rows=rows(btd, ["date", "z", "y", "naive_lag7", "avg4_baseline", "lgbm"], 1)),
    staffing=dict(cols=["z", "hour", "forecast", "required", "current", "gap"], rows=rows(stz, ["z", "hour", "forecast", "required_rostered_pros", "current_rostered_pros", "gap_pros"], 2)),
    next_week_orders=rows(stday, ["date", "forecast"], 0),
    events=cal.to_dict("records"),
    accuracy=acc.round(4).to_dict("records"),
    accuracy_weekly=acc_w.round(4).to_dict("records"),
    noise_floor=floor,
    whatif=whatif.to_dict("records"),
    bench=bench.to_dict("records"),
    util_curve=curve.to_dict("records"),
    repeat=repeat.to_dict("records"),
    keys=keys,
)
os.makedirs(os.path.join(ROOT, "dashboard"), exist_ok=True)
p = os.path.join(ROOT, "dashboard", "data.json")
json.dump(data, open(p, "w"), separators=(",", ":"), default=lambda o: None if o is None else str(o))
print("wrote", p, round(os.path.getsize(p) / 1024), "KB")
