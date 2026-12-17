-- 02  Where does the 10-minute promise break? Fill rate by zone type x hour of day.
SELECT z.zone_type,
       o.order_hour                                                                    AS hour,
       COUNT(*)                                                                        AS orders_placed,
       ROUND(100.0 * SUM(o.status = 'completed') / COUNT(*), 1)                        AS fill_pct,
       ROUND(100.0 * SUM(o.status = 'completed' AND o.eta_min <= 10) / COUNT(*), 1)    AS promise_kept_pct,
       ROUND(100.0 * SUM(o.status = 'unfilled_no_supply') / COUNT(*), 1)               AS no_supply_pct,
       ROUND(100.0 * SUM(o.status = 'cancelled_by_customer') / COUNT(*), 1)            AS customer_cancel_pct
FROM orders o
JOIN zones z USING (zone_id)
GROUP BY z.zone_type, o.order_hour
ORDER BY z.zone_type, o.order_hour;
