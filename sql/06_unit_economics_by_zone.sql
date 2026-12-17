-- 06  Per-completed-order economics by zone, including the cost of idle pro time (top-ups).
WITH o AS (
  SELECT zone_id,
         COUNT(*)                                  AS placed,
         SUM(status = 'completed')                 AS completed,
         SUM(net_revenue)                          AS net_rev,
         SUM(pro_payout)                           AS payout,
         SUM(pg_fee)                               AS pg,
         SUM(ops_cost)                             AS ops
  FROM orders GROUP BY zone_id
),
p AS (
  SELECT zone_id, SUM(topup) AS topup, SUM(online_hours) AS online_hours
  FROM pro_days GROUP BY zone_id
)
SELECT z.city, z.zone_type, z.zone_name, o.completed,
       ROUND(o.net_rev / o.completed, 1)                                   AS net_rev_per_order,
       ROUND(o.payout  / o.completed, 1)                                   AS payout_per_order,
       ROUND((o.pg + o.ops) / o.completed, 1)                              AS fees_ops_per_order,
       ROUND(p.topup   / o.completed, 1)                                   AS idle_topup_per_order,
       ROUND((o.net_rev - o.payout - o.pg - o.ops - p.topup) / o.completed, 1) AS cm_per_order,
       ROUND(100.0 * (o.net_rev - o.payout - o.pg - o.ops - p.topup) / o.net_rev, 1) AS cm_pct,
       ROUND(1.0 * p.online_hours / o.completed, 2)                        AS online_pro_hours_per_order
FROM o JOIN p USING (zone_id) JOIN zones z USING (zone_id)
ORDER BY cm_per_order DESC;
