-- 11  Leaderboard: the 15 zone x hour slots (normal days) that lose the most orders.
WITH demand AS (
  SELECT order_date AS date, zone_id, order_hour AS hour, COUNT(*) AS placed, SUM(status = 'completed') AS completed
  FROM orders GROUP BY 1, 2, 3
),
base AS (
  SELECT s.zone_id, s.hour, d.placed, d.completed, s.online_pro_hours, s.busy_pro_hours
  FROM pro_supply_hourly s
  JOIN calendar c ON c.date = s.date AND c.festival_phase IN ('none', 'holiday')
  JOIN demand d ON d.date = s.date AND d.zone_id = s.zone_id AND d.hour = s.hour
)
SELECT z.zone_name, z.zone_type, b.hour,
       SUM(b.placed) AS orders_placed,
       SUM(b.placed - b.completed) AS orders_lost,
       ROUND(100.0 * SUM(b.completed) / SUM(b.placed), 1)             AS fill_pct,
       ROUND(1.0 * SUM(b.busy_pro_hours) / SUM(b.online_pro_hours), 3) AS utilisation
FROM base b JOIN zones z USING (zone_id)
GROUP BY z.zone_name, z.zone_type, b.hour
ORDER BY orders_lost DESC
LIMIT 15;
