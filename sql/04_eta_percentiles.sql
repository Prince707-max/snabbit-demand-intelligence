-- 04  ETA (order placed -> pro arrives) percentiles with window functions (SQLite has no PERCENTILE).
WITH r AS (
  SELECT z.zone_type, o.order_hour AS hour, o.eta_min,
         ROW_NUMBER() OVER (PARTITION BY z.zone_type, o.order_hour ORDER BY o.eta_min) AS rn,
         COUNT(*)     OVER (PARTITION BY z.zone_type, o.order_hour)                    AS n
  FROM orders o JOIN zones z USING (zone_id)
  WHERE o.status = 'completed'
)
SELECT zone_type, hour, MAX(n) AS completed_orders,
       ROUND(MIN(CASE WHEN rn >= 0.50 * n THEN eta_min END), 2) AS p50_eta_min,
       ROUND(MIN(CASE WHEN rn >= 0.90 * n THEN eta_min END), 2) AS p90_eta_min,
       ROUND(MIN(CASE WHEN rn >= 0.99 * n THEN eta_min END), 2) AS p99_eta_min
FROM r
GROUP BY zone_type, hour
ORDER BY zone_type, hour;
