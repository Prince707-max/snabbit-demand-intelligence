-- 10  Event study: demand surge before Diwali, pro attendance collapse after it.
-- attendance_index = online pro-hours / rostered pro-hours.
WITH d AS (
  SELECT order_date AS date, COUNT(*) AS placed, SUM(status = 'completed') AS completed FROM orders GROUP BY 1
),
s AS (
  SELECT date, SUM(online_pro_hours) AS online_h, SUM(rostered_pro_hours) AS rostered_h FROM pro_supply_hourly GROUP BY 1
)
SELECT d.date, c.festival_name, c.festival_phase, d.placed,
       ROUND(100.0 * d.completed / d.placed, 1)  AS fill_pct,
       ROUND(s.online_h / s.rostered_h, 3)       AS attendance_index,
       ROUND(d.placed / s.online_h, 2)           AS orders_per_online_pro_hour
FROM d JOIN s USING (date) JOIN calendar c USING (date)
WHERE d.date BETWEEN '2026-10-26' AND '2026-11-22'
ORDER BY d.date;
