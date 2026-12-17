#!/usr/bin/env python3
"""Run every query in sql/ against the SQLite database and save each result as CSV.

    python src/run_sql.py            # run all, print a short preview of each
    python src/run_sql.py 05 07      # run only queries whose file name starts with 05 or 07
"""
import glob
import os
import sqlite3
import sys
import time

import pandas as pd

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
DB = os.path.join(ROOT, "data", "snabbit_synthetic.db")
OUT = os.path.join(ROOT, "reports", "sql_results")


def main(prefixes):
    os.makedirs(OUT, exist_ok=True)
    con = sqlite3.connect(DB)
    files = sorted(glob.glob(os.path.join(ROOT, "sql", "*.sql")))
    for f in files:
        name = os.path.basename(f)[:-4]
        if prefixes and not any(name.startswith(p) for p in prefixes):
            continue
        t0 = time.time()
        df = pd.read_sql(open(f).read(), con)
        df.to_csv(os.path.join(OUT, name + ".csv"), index=False)
        print(f"\n=== {name}  ({len(df)} rows, {time.time() - t0:.1f}s)")
        print(df.head(8).to_string(index=False))


if __name__ == "__main__":
    main(sys.argv[1:])
