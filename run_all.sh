#!/usr/bin/env bash
# Rebuild everything from scratch (about 4-5 minutes). Run from the project root.
set -euo pipefail
python3 src/simulate.py            # data/*.csv + data/snabbit_synthetic.db
python3 src/run_sql.py             # sql/*.sql -> reports/sql_results/*.csv
(cd src && python3 forecast.py)    # backtest, capacity curves, next-week staffing plan
(cd src && python3 rca.py)         # root-cause analysis + re-roster experiment
python3 src/build_dashboard_data.py  # dashboard/data.json
echo "done. Open dashboard/index.html through a local server:  python3 -m http.server -d dashboard"
