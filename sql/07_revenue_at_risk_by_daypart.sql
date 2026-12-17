-- 07  Size of the prize: revenue and contribution lost to orders we failed to serve, by zone type x day-part.
-- Assumes a lost order would have earned the average contribution of a completed order (before top-ups).
WITH cm AS (
  SELECT AVG(net_revenue - pro_payout - pg_fee - ops_cost) AS cm_per_order
  FROM orders WHERE status = 'completed'
)
SELECT z.zone_type,
       CASE WHEN o.order_hour BETWEEN 7  AND 9  THEN 'a) 07-10 morning'
            WHEN o.order_hour BETWEEN 10 AND 16 THEN 'b) 10-17 daytime'
            ELSE                                     'c) 17-22 evening' END AS day_part,
       COUNT(*)                                                         AS orders_placed,
       SUM(o.status <> 'completed')                                     AS orders_failed,
       ROUND(100.0 * SUM(o.status <> 'completed') / COUNT(*), 1)        AS failed_pct,
       ROUND(SUM(CASE WHEN o.status <> 'completed' THEN o.list_price - o.discount ELSE 0 END), 0) AS net_revenue_lost,
       ROUND(SUM(o.status <> 'completed') * (SELECT cm_per_order FROM cm), 0)                      AS contribution_lost
FROM orders o JOIN zones z USING (zone_id)
GROUP BY z.zone_type, day_part
ORDER BY z.zone_type, day_part;
