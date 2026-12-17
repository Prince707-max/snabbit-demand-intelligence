-- 03  Supply vs demand for every zone x hour on "normal" days (no Diwali window).
-- utilisation = busy pro-hours / online pro-hours.  Fill collapses once utilisation passes ~70%.
WITH demand AS (
  SELECT order_date AS date, zone_id, order_hour AS hour,
         COUNT(*) AS placed, SUM(status = 'completed') AS completed
  FROM orders GROUP BY 1, 2, 3
),
base AS (
  SELECT s.date, s.zone_id, s.hour, s.online_pros, s.online_pro_hours, s.busy_pro_hours,
         COALESCE(d.placed, 0) AS placed, COALESCE(d.completed, 0) AS completed
  FROM pro_supply_hourly s
  JOIN calendar c ON c.date = s.date AND c.festival_phase IN ('none', 'holiday')
  LEFT JOIN demand d ON d.date = s.date AND d.zone_id = s.zone_id AND d.hour = s.hour
)
SELECT z.zone_id, z.zone_name, z.zone_type, b.hour,
       ROUND(AVG(b.placed), 1)                                    AS avg_orders_in_hour,
       ROUND(AVG(b.online_pros), 1)                               AS avg_online_pros,
       ROUND(1.0 * SUM(b.placed) / SUM(b.online_pro_hours), 2)    AS orders_per_online_pro_hour,
       ROUND(1.0 * SUM(b.busy_pro_hours) / SUM(b.online_pro_hours), 3) AS utilisation,
       ROUND(1.0 * SUM(b.completed) / SUM(b.placed), 3)           AS fill_rate
FROM base b JOIN zones z USING (zone_id)
GROUP BY z.zone_id, z.zone_name, z.zone_type, b.hour
ORDER BY z.zone_id, b.hour;
