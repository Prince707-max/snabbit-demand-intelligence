-- 01  Weekly scorecard: volume, fill rate, 10-minute promise, and unit economics.
-- fill_rate          = completed / placed          (placed = demand, not just what we served)
-- promise_kept_rate  = completed AND arrived <= 10 min / placed
-- contribution_margin = net revenue - pro payout - payment fee - ops cost - pro top-ups - incentives
WITH o AS (
  SELECT *, CAST((julianday(order_date) - julianday('2026-08-03')) / 7 AS INT) AS week_idx
  FROM orders
),
pdw AS (
  SELECT CAST((julianday(date) - julianday('2026-08-03')) / 7 AS INT) AS week_idx,
         SUM(topup) AS topup, SUM(incentive) AS incentive
  FROM pro_days GROUP BY 1
)
SELECT o.week_idx,
       MIN(o.order_date)                                                           AS week_start,
       COUNT(*)                                                                    AS orders_placed,
       SUM(o.status = 'completed')                                                 AS orders_completed,
       ROUND(100.0 * SUM(o.status = 'completed') / COUNT(*), 1)                    AS fill_rate_pct,
       ROUND(100.0 * SUM(o.status = 'completed' AND o.eta_min <= 10) / COUNT(*), 1) AS promise_kept_pct,
       ROUND(100.0 * SUM(o.status LIKE 'unfilled%') / COUNT(*), 1)                 AS unfilled_pct,
       ROUND(100.0 * SUM(o.status = 'cancelled_by_customer') / COUNT(*), 1)        AS customer_cancel_pct,
       ROUND(SUM(o.net_revenue), 0)                                                AS net_revenue,
       ROUND(SUM(o.net_revenue - o.pro_payout - o.pg_fee - o.ops_cost), 0)         AS contribution_before_topup,
       ROUND(MAX(p.topup + p.incentive), 0)                                        AS pro_topup_and_incentives,
       ROUND(SUM(o.net_revenue - o.pro_payout - o.pg_fee - o.ops_cost) - MAX(p.topup + p.incentive), 0) AS contribution_margin,
       ROUND(100.0 * (SUM(o.net_revenue - o.pro_payout - o.pg_fee - o.ops_cost) - MAX(p.topup + p.incentive))
             / NULLIF(SUM(o.net_revenue), 0), 1)                                   AS cm_pct
FROM o JOIN pdw p USING (week_idx)
GROUP BY o.week_idx
ORDER BY o.week_idx;
