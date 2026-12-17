#!/usr/bin/env python3
"""
simulate.py - SYNTHETIC order / supply data for a 10-minute home-services marketplace.

*** THIS IS NOT SNABBIT DATA. ***
Everything here is generated. Cities, zones, prices, pro payouts and every pattern
are assumptions chosen to look like a quick-service marketplace. The point of the
project is the METHOD (SQL, forecasting, root-cause analysis, dashboard) - it is
written so it can be pointed at real tables with the same column names.

What the simulator models
-------------------------
* 12 zones in 3 cities (9 "core" zones, 3 "outer" zones), 19 weeks: 2026-08-03 .. 2026-12-13.
* Customers: a pool per zone. Each customer has an order rate (heavy-tailed). New
  customers arrive daily. A bad experience (unfilled / late order) raises churn.
* Orders: hour-of-day profile per category, weekday/weekend, rain, festival
  (Diwali 2026-11-08 and the weeks around it), and a Mumbai promo week.
* Supply: pros with shift archetypes (Early / Mid / Late / Split), daily attendance
  (lower on weekends, rain, Diwali week), skills (only some can cook).
* Dispatch: orders are served in time order. More free pros nearby => shorter ETA
  (min of k exponential travel times). No free pro within 4 minutes => unfilled.
  Pros can decline; slow ETAs make customers cancel.
* Economics: list price, first-order / promo discount, pro payout, payment + ops
  cost, and an hourly earnings floor (top-up) paid to pros for idle online time.

Run:  python src/simulate.py            -> data/*.csv and data/snabbit_synthetic.db
      python src/simulate.py --scenario reroster_outer   (what-if, see rca.py)
"""
from __future__ import annotations

import argparse
import os
import sqlite3
import time
from datetime import date, timedelta

import numpy as np
import pandas as pd

SEED = 20261215
START = date(2026, 8, 3)  # a Monday
N_DAYS = 133  # 19 full weeks, ends Sunday 2026-12-13
H0, H1 = 7, 21  # service hours 07:00 - 21:59
NH = H1 - H0 + 1

CATS = ["Dishwashing", "Cleaning", "Cooking", "Laundry"]
CAT_MIX = np.array([0.38, 0.30, 0.20, 0.12])
CAT_MIN = np.array([22.0, 40.0, 55.0, 30.0])  # mean job minutes
CAT_PRICE = np.array([99, 179, 249, 129])  # INR, assumed
PAYOUT_RATE = 0.60
OUTER_BONUS = 8  # INR per job in outer zones (travel)
PG_FEE = 0.018
OPS_COST = 5.0  # INR per completed job (insurance, support)
HOURLY_FLOOR = 60.0  # INR per online hour guaranteed to pros
CONV_SHARE = 0.16  # what-if: share of an outer zone's pros moved from Mid to CONV_TO
CONV_TO = "Early"  # destination shift: "Early" or "Split"
EARLY_BONUS = 150.0  # INR per attended pro-day for re-rostered early-shift pros (scenario)

HOUR_PROFILE = np.array(
    [
        [.06, .10, .11, .08, .05, .04, .06, .06, .04, .05, .07, .09, .09, .07, .03],  # Dishwashing
        [.08, .13, .15, .13, .10, .07, .05, .05, .04, .04, .04, .04, .04, .03, .01],  # Cleaning
        [.12, .14, .08, .04, .03, .04, .04, .03, .03, .05, .10, .13, .11, .05, .01],  # Cooking
        [.03, .06, .10, .12, .11, .08, .06, .06, .07, .08, .09, .08, .04, .02, .00],  # Laundry
    ]
)
HOUR_PROFILE = HOUR_PROFILE / HOUR_PROFILE.sum(1, keepdims=True)
WEEKEND_HOUR_MULT = np.array([.6, .8, 1.0, 1.25, 1.3, 1.2, 1.05] + [1.0] * 8)
DOW_MULT = np.array([1.04, .96, .95, .96, 1.0, 1.10, 1.12])  # Mon..Sun

# shift archetypes in minutes from midnight: (start1, end1, start2, end2); -1 = none
SHIFTS = {
    "Early": (405, 810, -1, -1),  # 06:45 - 13:30
    "Mid": (570, 990, -1, -1),  # 09:30 - 16:30
    "Late": (870, 1335, -1, -1),  # 14:30 - 22:15
    "Split": (420, 660, 1050, 1320),  # 07:00-11:00 and 17:30-22:00
}
SHIFT_NAMES = ["Early", "Mid", "Late", "Split"]
SHIFT_MIX = {"core": [.28, .20, .25, .27], "outer": [.12, .34, .30, .24]}

ZONES = pd.DataFrame(
    [
        # zone_id, city, zone_name, zone_type, new_cust_per_day
        ("BLR-KOR", "Bengaluru", "Koramangala", "core", 62),
        ("BLR-HSR", "Bengaluru", "HSR Layout", "core", 58),
        ("BLR-IND", "Bengaluru", "Indiranagar", "core", 48),
        ("BLR-WHF", "Bengaluru", "Whitefield", "outer", 40),
        ("MUM-AND", "Mumbai", "Andheri West", "core", 64),
        ("MUM-POW", "Mumbai", "Powai", "core", 52),
        ("MUM-BAN", "Mumbai", "Bandra West", "core", 46),
        ("MUM-THN", "Mumbai", "Thane West", "outer", 38),
        ("GGN-DLF", "Gurugram", "DLF Phase 3", "core", 54),
        ("GGN-GCR", "Gurugram", "Golf Course Road", "core", 44),
        ("GGN-S56", "Gurugram", "Sector 56", "core", 42),
        ("GGN-SOH", "Gurugram", "Sohna Road", "outer", 34),
    ],
    columns=["zone_id", "city", "zone_name", "zone_type", "new_cust_per_day"],
)

LAM_MEAN = 0.030  # orders / customer / day (existing customers)
LAM_SIGMA = 0.9
BASE_CHURN = 0.008  # daily
PRO_TIGHTNESS = 1.22  # <1 = fewer pros
TRAVEL_MEAN = {"core": 9.0, "outer": 16.0}  # minutes (scale of the nearest-pro draw)

PROMO_CITY, PROMO_START, PROMO_END = "Mumbai", date(2026, 10, 12), date(2026, 10, 18)


# --------------------------------------------------------------------------- calendar
def build_calendar():
    rng = np.random.default_rng([SEED, 0])
    rain_p = {
        "Bengaluru": {8: .30, 9: .35, 10: .30, 11: .12, 12: .05},
        "Mumbai": {8: .45, 9: .35, 10: .10, 11: .03, 12: .01},
        "Gurugram": {8: .20, 9: .15, 10: .03, 11: .01, 12: .01},
    }
    # (demand multiplier, pro attendance multiplier, cleaning-share boost)
    events = {}
    name = {}
    phase = {}

    def setev(dt, lam, att, clean, nm, ph):
        events[dt] = (lam, att, clean)
        name[dt] = nm
        phase[dt] = ph

    setev(date(2026, 8, 15), 1.10, 0.92, 1.0, "Independence Day", "holiday")
    setev(date(2026, 9, 14), 1.00, 0.88, 1.0, "Ganesh Chaturthi", "holiday")
    setev(date(2026, 10, 20), 1.05, 0.92, 1.0, "Dussehra", "holiday")
    for dt, (lam, att, cl) in {
        date(2026, 10, 30): (1.04, 1.00, 1.25),
        date(2026, 10, 31): (1.06, 1.00, 1.30),
        date(2026, 11, 1): (1.08, 0.99, 1.40),
        date(2026, 11, 2): (1.10, 0.97, 1.50),
        date(2026, 11, 3): (1.13, 0.95, 1.60),
        date(2026, 11, 4): (1.15, 0.93, 1.70),
        date(2026, 11, 5): (1.15, 0.90, 1.70),
        date(2026, 11, 6): (1.12, 0.85, 1.60),
        date(2026, 11, 7): (1.05, 0.80, 1.40),
    }.items():
        setev(dt, lam, att, cl, "Diwali run-up", "pre_diwali")
    setev(date(2026, 11, 8), 0.60, 0.55, 1.0, "Diwali", "diwali")
    for dt, (lam, att) in {
        date(2026, 11, 9): (0.70, 0.50),
        date(2026, 11, 10): (0.80, 0.50),
        date(2026, 11, 11): (0.90, 0.60),
        date(2026, 11, 12): (0.95, 0.70),
        date(2026, 11, 13): (1.00, 0.85),
        date(2026, 11, 14): (1.00, 0.92),
    }.items():
        setev(dt, lam, att, 1.0, "Post-Diwali", "post_diwali")

    cal, wx = [], []
    lam_m, att_m, clean_b = np.ones(N_DAYS), np.ones(N_DAYS), np.ones(N_DAYS)
    rain = {c: np.zeros(N_DAYS, bool) for c in rain_p}
    for d in range(N_DAYS):
        dt = START + timedelta(d)
        if dt in events:
            lam_m[d], att_m[d], clean_b[d] = events[dt]
        promo = PROMO_CITY if PROMO_START <= dt <= PROMO_END else None
        cal.append(
            dict(
                date=dt.isoformat(), day_idx=d, week_idx=d // 7, dow=dt.weekday(),
                is_weekend=int(dt.weekday() >= 5), festival_name=name.get(dt),
                festival_phase=phase.get(dt, "none"), promo_city=promo,
            )
        )
        for c, p in rain_p.items():
            r = bool(rng.random() < p[dt.month])
            rain[c][d] = r
            wx.append(dict(date=dt.isoformat(), city=c, rain_flag=int(r)))
    return pd.DataFrame(cal), pd.DataFrame(wx), lam_m, att_m, clean_b, rain


# --------------------------------------------------------------------------- dispatch
def dispatch(rng, t_arr, cat_arr, att, s1, e1m, s2, e2m, cook, m_travel, outer):
    """Serve orders in time order. Returns arrays aligned to t_arr."""
    n, npro = len(t_arr), len(att)
    free_at = np.zeros(npro)
    status = np.zeros(n, np.int8)  # 0 done,1 no supply,2 no accept,3 cust cancel,4 pro no-show
    pro_ix = np.full(n, -1, np.int32)
    tta = np.full(n, np.nan)
    eta = np.full(n, np.nan)
    svc = np.full(n, np.nan)
    trv = np.full(n, np.nan)
    start_busy = np.full(n, np.nan)
    end_busy = np.full(n, np.nan)
    U = rng.random((n, 8))
    E = rng.standard_exponential((n, 4))
    Z = rng.standard_normal(n)
    cat_min = CAT_MIN
    for i in range(n):
        t = t_arr[i]
        c = cat_arr[i]
        on = att & (((s1 <= t) & (t < e1m)) | ((s2 <= t) & (t < e2m)))
        if c == 2:
            on &= cook
        idx = np.flatnonzero(on & (free_at <= t))
        wait = 0.0
        if idx.size == 0:
            cand = np.flatnonzero(on & (free_at <= t + 4.0))
            if cand.size == 0:
                status[i] = 1
                continue
            j = cand[np.argmin(free_at[cand])]
            wait = free_at[j] - t
            k = 1
            pool = np.array([j])
        else:
            k = idx.size
            pool = idx
        accepted = False
        delay = 0.0
        trav = 0.0
        for a in range(3):
            kk = max(1, k - a)
            trav = 1.5 + E[i, a] * m_travel / kk
            p = 0.96 - 0.012 * max(0.0, trav - 5.0)
            if outer and t < 570:
                p -= 0.12
            p = min(0.97, max(0.4, p))
            if U[i, a] < p:
                accepted = True
                break
            delay += 0.8
        if not accepted:
            status[i] = 2
            continue
        pr = pool[int(U[i, 3] * pool.size)]
        tta_s = (8.0 + 27.0 * U[i, 4]) + delay * 60.0 + wait * 60.0
        eta_m = tta_s / 60.0 + trav
        pro_ix[i], tta[i], eta[i], trv[i] = pr, tta_s, eta_m, trav
        pc = 0.012 + (min(0.5, 0.05 * (eta_m - 12.0)) if eta_m > 12.0 else 0.0)
        if U[i, 5] < pc:
            status[i] = 3
            continue
        if U[i, 6] < 0.012:
            status[i] = 4
            free_at[pr] = t + eta_m + 5.0
            continue
        dur = max(8.0, cat_min[c] * (1.0 + 0.25 * Z[i]))
        ret = 2.0 + 0.25 * m_travel * E[i, 3]
        free_at[pr] = t + eta_m + dur + ret
        svc[i] = dur
        start_busy[i] = t + tta_s / 60.0
        end_busy[i] = free_at[pr]
    return status, pro_ix, tta, eta, svc, trv, start_busy, end_busy


# --------------------------------------------------------------------------- pros
def make_pros(zi, z, scenario):
    rng = np.random.default_rng([SEED, zi, 1])
    outer = z.zone_type == "outer"
    mix = SHIFT_MIX[z.zone_type]
    seed_pool = 0.71 * z.new_cust_per_day / BASE_CHURN
    est_orders = (seed_pool * LAM_MEAN + z.new_cust_per_day) * 1.12
    n0 = int(round(PRO_TIGHTNESS * est_orders * (43.5 / 60.0) / (0.64 * 6.5) * (0.95 if outer else 1.0)))
    hire_rate = 0.012 * n0
    join = list(-rng.integers(30, 500, n0))
    for w in range(1, 17):
        for _ in range(rng.poisson(hire_rate)):
            join.append(7 * w + int(rng.integers(0, 7)))
    join = np.array(join)
    n = len(join)
    shift = rng.choice(4, size=n, p=mix)
    off = rng.integers(-60, 61, size=n)
    stretch = rng.integers(-45, 46, size=n)
    cook = rng.random(n) < 0.32
    base_att = np.clip(rng.normal(0.90, 0.04, n), 0.75, 0.98)
    left = np.maximum(join, 0) + rng.geometric(0.0012, size=n)
    arr = {k: np.zeros(n) for k in ["s1", "e1", "s2", "e2"]}
    for p in range(n):
        s1, e1, s2, e2 = SHIFTS[SHIFT_NAMES[shift[p]]]
        arr["s1"][p], arr["e1"][p] = s1 + off[p], e1 + off[p] + stretch[p]
        arr["s2"][p] = s2 + off[p] if s2 >= 0 else -1
        arr["e2"][p] = e2 + off[p] + stretch[p] if e2 >= 0 else -1
    pros = dict(join=join, left=left, shift=shift, cook=cook, base_att=base_att, off=off, stretch=stretch, **arr)
    pros["conv"] = np.zeros(n, bool)
    # what-if: move Mid pros to Early in outer zones so that Early share ~ core's 28%
    if scenario == "reroster_outer" and outer:
        mids = np.flatnonzero((shift == 1) & (join <= 0))
        n_conv = int(round(CONV_SHARE * n0))
        conv = mids[:n_conv]
        pros["conv"][conv] = True
        a1, b1, a2, b2 = SHIFTS[CONV_TO]
        pros["s1_alt"], pros["e1_alt"] = arr["s1"].copy(), arr["e1"].copy()
        pros["s2_alt"], pros["e2_alt"] = arr["s2"].copy(), arr["e2"].copy()
        pros["s1_alt"][conv] = a1 + off[conv]
        pros["e1_alt"][conv] = b1 + off[conv] + stretch[conv]
        pros["s2_alt"][conv] = a2 + off[conv] if a2 >= 0 else -1
        pros["e2_alt"][conv] = b2 + off[conv] + stretch[conv] if b2 >= 0 else -1
    return pros


# --------------------------------------------------------------------------- one zone
def simulate_zone(zi, z, cal_arrays, scenario, start_day):
    lam_m, att_m, clean_b, rain, cal_df = cal_arrays
    outer = z.zone_type == "outer"
    m_zone = TRAVEL_MEAN[z.zone_type]
    pros = make_pros(zi, z, scenario)
    npro = len(pros["join"])
    pro_ids = np.array([f"P{zi * 1000 + j:05d}" for j in range(npro)])

    # customer pool
    rng0 = np.random.default_rng([SEED, zi, 2])
    n_seed = int(0.71 * z.new_cust_per_day / BASE_CHURN)
    mu = np.log(LAM_MEAN) - LAM_SIGMA**2 / 2
    lam = rng0.lognormal(mu, LAM_SIGMA, n_seed)
    active = np.ones(n_seed, bool)
    cid = zi * 1_000_000 + np.arange(n_seed)
    signup = -rng0.integers(30, 400, n_seed)
    channel = rng0.choice(3, n_seed, p=[.40, .35, .25])  # 0 organic 1 paid 2 referral
    next_id = n_seed

    out_orders, out_supply, out_prodays = [], [], []
    for d in range(N_DAYS):
        dt = START + timedelta(d)
        dow = dt.weekday()
        raining = bool(rain[z.city][d])
        promo = (z.city == PROMO_CITY) and (PROMO_START <= dt <= PROMO_END)
        rd = np.random.default_rng([SEED, zi, 100, d])
        rx = np.random.default_rng([SEED, zi, 200, d])
        ru = np.random.default_rng([SEED, zi, 300, d])

        lm = lam_m[d] * DOW_MULT[dow] * (1.08 if raining else 1.0) * (1.12 if promo else 1.0)
        lm *= rd.lognormal(-0.0013, 0.05)
        counts = rd.poisson(lam * active * lm)
        ex_idx = np.repeat(np.arange(len(lam)), counts)

        acq = z.new_cust_per_day * (1 + 0.005 * (d // 7)) * (1.6 if promo else 1.0)
        acq *= 1.15 if cal_df.festival_phase[d] == "pre_diwali" else 1.0
        acq *= 1.05 if dow >= 5 else 1.0
        n_new = int(rd.poisson(acq))
        ch_new = rd.choice(3, n_new, p=[.40, .35, .25])
        lam_new = rd.lognormal(mu, LAM_SIGMA, n_new) * np.array([1.0, 0.9, 1.25])[ch_new]
        new_idx = len(lam) + np.arange(n_new)
        lam = np.concatenate([lam, lam_new])
        active = np.concatenate([active, np.ones(n_new, bool)])
        cid = np.concatenate([cid, zi * 1_000_000 + next_id + np.arange(n_new)])
        signup = np.concatenate([signup, np.full(n_new, d)])
        channel = np.concatenate([channel, ch_new])
        next_id += n_new

        cust = np.concatenate([ex_idx, new_idx]).astype(np.int64)
        is_first = np.concatenate([np.zeros(len(ex_idx), bool), np.ones(n_new, bool)])
        N = len(cust)
        # category + time of day
        pm = CAT_MIX.copy()
        pm[1] *= clean_b[d]
        if dow >= 5:
            pm[2] *= 1.10
        pm /= pm.sum()
        cat = rd.choice(4, size=N, p=pm)
        hr = np.zeros(N, int)
        for c in range(4):
            m = cat == c
            pr = HOUR_PROFILE[c] * (WEEKEND_HOUR_MULT if dow >= 5 else 1.0)
            pr = pr / pr.sum()
            hr[m] = rd.choice(NH, size=int(m.sum()), p=pr)
        t = (H0 + hr) * 60 + rd.random(N) * 60.0
        o = np.argsort(t, kind="stable")
        cust, is_first, cat, t = cust[o], is_first[o], cat[o], t[o]

        # supply side for the day
        live = (pros["join"] <= d) & (pros["left"] > d)
        att_p = pros["base_att"] * att_m[d] * (0.96 if dow == 5 else 0.94 if dow == 6 else 1.0) * (0.93 if raining else 1.0)
        att = live & (rx.random(npro) < att_p)
        s1 = pros["s1"].copy()
        e1 = pros["e1"].copy()
        if scenario == "reroster_outer" and d >= start_day and "s1_alt" in pros:
            s1, e1 = pros["s1_alt"].copy(), pros["e1_alt"].copy()
            s2, e2 = pros["s2_alt"], pros["e2_alt"]
        else:
            s2, e2 = pros["s2"], pros["e2"]
        status, pro_ix, tta, eta, svc, trv, sb, eb = dispatch(
            rx, t, cat, att, s1, e1 - 10, s2, np.where(e2 > 0, e2 - 10, -11.0), pros["cook"],
            m_zone * (1.25 if raining else 1.0), outer,
        )

        # customer feedback loop
        failm = status != 0
        latem = (status == 0) & (eta > 10)
        okm = (status == 0) & ~latem
        if failm.any():
            ids, fi = cust[failm], is_first[failm]
            ch = ru.random(ids.size) < np.where(fi, 0.20, 0.07)
            active[ids[ch]] = False
            lam[ids[~ch]] *= 0.85
        if latem.any():
            ids = cust[latem]
            ch = ru.random(ids.size) < 0.025
            active[ids[ch]] = False
            lam[ids[~ch]] *= 0.95
        if okm.any():
            ids, fi = cust[okm], is_first[okm]
            lam[ids[fi]] *= 1.25
            lam[ids[~fi]] = np.minimum(lam[ids[~fi]] * 1.02, 0.6)
        active &= ~(ru.random(len(lam)) < BASE_CHURN)

        # payouts / pro-day table
        price = CAT_PRICE[cat]
        payout = np.round(PAYOUT_RATE * price) + (OUTER_BONUS if outer else 0)
        done = status == 0
        jobs = np.bincount(pro_ix[done], minlength=npro)
        pay = np.bincount(pro_ix[done], weights=payout[done], minlength=npro)
        busy = np.bincount(pro_ix[done], weights=(eb[done] - sb[done]), minlength=npro) / 60.0
        win_len = (e1 - s1) + np.where(s2 > 0, e2 - s2, 0.0)
        online_h = np.where(att, win_len / 60.0, 0.0)
        topup = np.maximum(0.0, HOURLY_FLOOR * online_h - pay)
        incent = np.where(att & pros["conv"], EARLY_BONUS, 0.0) if d >= start_day else np.zeros(npro)
        sel = np.flatnonzero(live)
        out_prodays.append(
            pd.DataFrame(
                dict(pro_id=pro_ids[sel], date=dt.isoformat(), zone_id=z.zone_id, attended=att[sel].astype(int),
                     online_hours=online_h[sel].round(2), jobs_completed=jobs[sel], busy_hours=busy[sel].round(2),
                     payout=pay[sel], topup=np.where(att[sel], topup[sel], 0.0).round(1), incentive=incent[sel])
            )
        )

        # hourly supply table
        rows = []
        for h in range(NH):
            lo, hi = (H0 + h) * 60, (H0 + h + 1) * 60
            ov = np.clip(np.minimum(e1, hi) - np.maximum(s1, lo), 0, None) + np.clip(np.minimum(e2, hi) - np.maximum(s2, lo), 0, None)
            ov_cook = ov * pros["cook"]
            bo = 0.0
            if done.any():
                bo = np.clip(np.minimum(eb[done], hi) - np.maximum(sb[done], lo), 0, None).sum() / 60.0
            rows.append(
                (dt.isoformat(), z.zone_id, H0 + h, int(((ov * live) >= 30).sum()), int(((ov * att) >= 30).sum()),
                 round(float((ov * live).sum() / 60.0), 2), round(float((ov * att).sum() / 60.0), 2),
                 int(((ov_cook * att) >= 30).sum()), round(bo, 2))
            )
        out_supply.append(rows)

        out_orders.append(
            dict(day=np.full(N, d), t=t, zone_id=np.full(N, z.zone_id), customer_id=cid[cust], is_first_order=is_first.astype(int),
                 cat=cat, status=status, pro_ix=pro_ix, pro_id=np.where(pro_ix >= 0, pro_ids[np.maximum(pro_ix, 0)], None),
                 tta=tta, eta=eta, svc=svc, trav=trv)
        )

    oo = {k: np.concatenate([x[k] for x in out_orders]) for k in out_orders[0]}
    cust_df = pd.DataFrame(
        dict(customer_id=cid, zone_id=z.zone_id, signup_day=signup,
             acquisition_channel=np.array(["organic", "paid", "referral"])[channel])
    )
    pros_df = pd.DataFrame(
        dict(pro_id=pro_ids, zone_id=z.zone_id,
             joined_date=[(START + timedelta(int(j))).isoformat() for j in pros["join"]],
             shift_type=np.array(SHIFT_NAMES)[pros["shift"]], can_cook=pros["cook"].astype(int))
    )
    sup_df = pd.DataFrame(
        [r for rows in out_supply for r in rows],
        columns=["date", "zone_id", "hour", "rostered_pros", "online_pros", "rostered_pro_hours", "online_pro_hours",
                 "online_cook_pros", "busy_pro_hours"],
    )
    return oo, cust_df, pros_df, sup_df, pd.concat(out_prodays, ignore_index=True)


# --------------------------------------------------------------------------- assemble
def simulate(scenario="baseline", start_day=56, verbose=True):
    cal_df, wx_df, lam_m, att_m, clean_b, rain = build_calendar()
    arrays = (lam_m, att_m, clean_b, rain, cal_df)
    parts = []
    for zi, z in enumerate(ZONES.itertuples(index=False)):
        t0 = time.time()
        parts.append(simulate_zone(zi, z, arrays, scenario, start_day))
        if verbose:
            print(f"  {z.zone_id}: {len(parts[-1][0]['t']):,} orders  ({time.time() - t0:.1f}s)", flush=True)

    ords = pd.DataFrame({k: np.concatenate([p[0][k] for p in parts]) for k in parts[0][0]})
    ords = ords.sort_values(["day", "t", "zone_id"], kind="stable").reset_index(drop=True)
    ords.insert(0, "order_id", np.arange(1, len(ords) + 1))
    base = pd.Timestamp(START)
    ts = base + pd.to_timedelta(ords["day"] * 1440 + ords["t"], unit="m")
    ts = ts.dt.floor("s")
    status_map = np.array(["completed", "unfilled_no_supply", "unfilled_no_acceptance", "cancelled_by_customer", "pro_no_show"])
    zmap = ZONES.set_index("zone_id")
    city = ords["zone_id"].map(zmap["city"])
    outer = ords["zone_id"].map(zmap["zone_type"]) == "outer"
    price = CAT_PRICE[ords["cat"].values]
    dates = (base + pd.to_timedelta(ords["day"], unit="D")).dt.date
    promo = (city == PROMO_CITY) & (dates >= PROMO_START) & (dates <= PROMO_END)
    disc_rate = np.maximum(np.where(ords["is_first_order"] == 1, 0.35, 0.0), np.where(promo, 0.20, 0.0))
    discount = np.round(price * disc_rate)
    done = ords["status"].values == 0
    payout = np.round(PAYOUT_RATE * price) + np.where(outer, OUTER_BONUS, 0)
    net = price - discount
    rng_r = np.random.default_rng([SEED, 999])
    rating = np.clip(np.round(4.8 - 0.07 * np.maximum(0, ords["eta"].fillna(0) - 8) + 0.45 * rng_r.standard_normal(len(ords))), 1, 5)
    orders = pd.DataFrame(
        dict(
            order_id=ords["order_id"], order_ts=ts.dt.strftime("%Y-%m-%d %H:%M:%S"),
            order_date=ts.dt.strftime("%Y-%m-%d"), order_hour=ts.dt.hour, zone_id=ords["zone_id"],
            city=city, category=np.array(CATS)[ords["cat"].values], customer_id=ords["customer_id"],
            is_first_order=ords["is_first_order"], status=status_map[ords["status"].values], pro_id=ords["pro_id"],
            time_to_assign_sec=ords["tta"].round(1), eta_min=ords["eta"].round(2), service_min=ords["svc"].round(1),
            list_price=price, discount=discount, net_revenue=np.where(done, net, 0.0),
            pro_payout=np.where(done, payout, 0.0), pg_fee=np.where(done, (net * PG_FEE).round(2), 0.0),
            ops_cost=np.where(done, OPS_COST, 0.0), promo_flag=promo.astype(int),
            rating=np.where(done, rating, np.nan),
        )
    )
    customers = pd.concat([p[1] for p in parts], ignore_index=True)
    customers["signup_date"] = [(START + timedelta(int(s))).isoformat() for s in customers.pop("signup_day")]
    pros = pd.concat([p[2] for p in parts], ignore_index=True)
    supply = pd.concat([p[3] for p in parts], ignore_index=True)
    pro_days = pd.concat([p[4] for p in parts], ignore_index=True)
    return dict(orders=orders, customers=customers, pros=pros, pro_supply_hourly=supply, pro_days=pro_days,
                zones=ZONES, calendar=cal_df, weather=wx_df)


def write_db(tables, path):
    if os.path.exists(path):
        os.remove(path)
    con = sqlite3.connect(path)
    for name, df in tables.items():
        df.to_sql(name, con, index=False, chunksize=50_000)
    cur = con.cursor()
    for stmt in [
        "CREATE INDEX ix_orders_date ON orders(order_date)",
        "CREATE INDEX ix_orders_zone_hour ON orders(zone_id, order_hour)",
        "CREATE INDEX ix_orders_customer ON orders(customer_id)",
        "CREATE INDEX ix_supply ON pro_supply_hourly(date, zone_id, hour)",
        "CREATE INDEX ix_prodays ON pro_days(date, zone_id)",
    ]:
        cur.execute(stmt)
    con.commit()
    con.close()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=os.path.join(os.path.dirname(__file__), "..", "data"))
    ap.add_argument("--scenario", default="baseline", choices=["baseline", "reroster_outer"])
    ap.add_argument("--start-day", type=int, default=56)
    a = ap.parse_args()
    out = os.path.abspath(a.out)
    os.makedirs(out, exist_ok=True)
    t0 = time.time()
    print(f"Simulating scenario={a.scenario} ...")
    tables = simulate(a.scenario, a.start_day)
    if a.scenario == "baseline":
        for k, df in tables.items():
            df.to_csv(os.path.join(out, f"{k}.csv"), index=False)
        write_db(tables, os.path.join(out, "snabbit_synthetic.db"))
    else:
        sd = os.path.join(out, "scenarios", a.scenario)
        os.makedirs(sd, exist_ok=True)
        for k in ["orders", "pro_days", "pro_supply_hourly"]:
            tables[k].to_csv(os.path.join(sd, f"{k}.csv"), index=False)
    o = tables["orders"]
    print(f"\nrows: orders={len(o):,} customers={len(tables['customers']):,} pros={len(tables['pros']):,} "
          f"pro_days={len(tables['pro_days']):,}  ({time.time() - t0:.0f}s)")
    print(f"fill rate (completed / placed): {(o.status == 'completed').mean():.3f}")


if __name__ == "__main__":
    main()
