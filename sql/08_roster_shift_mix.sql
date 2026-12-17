-- 08  Who is on the roster?  Shift-type mix of pros active on day 1, by zone type.
SELECT z.zone_type, p.shift_type, COUNT(*) AS pros,
       ROUND(100.0 * COUNT(*) / SUM(COUNT(*)) OVER (PARTITION BY z.zone_type), 1) AS share_of_zone_type_pct
FROM pros p JOIN zones z USING (zone_id)
WHERE p.joined_date <= '2026-08-03'
GROUP BY z.zone_type, p.shift_type
ORDER BY z.zone_type, p.shift_type;
