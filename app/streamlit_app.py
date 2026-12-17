"""Streamlit version of the dashboard (reads the SQLite warehouse directly).

    pip install -r requirements.txt
    python3 src/simulate.py            # once, to create data/snabbit_synthetic.db
    streamlit run app/streamlit_app.py
"""
import os
import sqlite3

import pandas as pd
import streamlit as st

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
DB = os.path.join(ROOT, "data", "snabbit_synthetic.db")
REP = os.path.join(ROOT, "reports")

st.set_page_config(page_title="Quick-service demand monitor", layout="wide")
st.title("Quick-service demand monitor")
st.warning("Simulated data. Nothing here is real company data.")


@st.cache_data
def load():
    con = sqlite3.connect(DB)
    o = pd.read_sql("SELECT order_date, order_hour, zone_id, city, status, eta_min, net_revenue FROM orders", con)
    z = pd.read_sql("SELECT zone_id, zone_name, zone_type FROM zones", con)
    return o.merge(z, on="zone_id")


o = load()
city = st.sidebar.radio("City", ["All"] + sorted(o.city.unique()))
if city != "All":
    o = o[o.city == city]
o["done"] = (o.status == "completed").astype(int)
o["kept"] = ((o.status == "completed") & (o.eta_min <= 10)).astype(int)
o["week"] = pd.to_datetime(o.order_date).dt.to_period("W-SUN").dt.start_time

c = st.columns(3)
c[0].metric("Orders placed", f"{len(o):,}")
c[1].metric("Fill rate", f"{o.done.mean():.1%}")
c[2].metric("10-minute promise kept", f"{o.kept.mean():.1%}")

wk = o.groupby("week").agg(orders=("done", "size"), fill=("done", "mean"), promise_kept=("kept", "mean"))
a, b = st.columns(2)
a.subheader("Orders per week")
a.bar_chart(wk["orders"])
b.subheader("Fill rate and promise kept")
b.line_chart(wk[["fill", "promise_kept"]])

st.subheader("Share of orders not served, by zone and hour")
heat = (1 - o.pivot_table(index="zone_name", columns="order_hour", values="done", aggfunc="mean")) * 100
st.dataframe(heat.round(0).style.background_gradient(cmap="Blues", axis=None), width='stretch')

st.subheader("Forecast backtest and next-week staffing")
acc = os.path.join(REP, "forecast_accuracy_summary.csv")
if os.path.exists(acc):
    st.dataframe(pd.read_csv(acc), width='stretch')
fig = os.path.join(REP, "figs", "staffing_gap_heatmap.png")
if os.path.exists(fig):
    st.image(fig, caption="Rostered pros needed minus current roster, coming week")
