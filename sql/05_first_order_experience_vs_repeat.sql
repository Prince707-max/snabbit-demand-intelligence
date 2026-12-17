-- 05  Does a bad first order cost us the customer?  30-day repeat rate by first-order experience.
-- Only customers acquired early enough to have a full 30-day window (first order <= 2026-11-13).
WITH first_orders AS (
  SELECT customer_id, order_ts AS first_ts,
         CASE WHEN status <> 'completed' THEN '1 failed (unfilled/cancelled)'
              WHEN eta_min > 10          THEN '2 late (> 10 min)'
              ELSE                            '3 on time' END AS first_order_experience
  FROM orders
  WHERE is_first_order = 1 AND order_date <= '2026-11-13'
),
rep AS (
  SELECT f.customer_id,
         MAX(CASE WHEN o2.order_id IS NOT NULL THEN 1 ELSE 0 END) AS repeated_30d
  FROM first_orders f
  LEFT JOIN orders o2
         ON o2.customer_id = f.customer_id AND o2.is_first_order = 0 AND o2.status = 'completed'
        AND julianday(o2.order_ts) >  julianday(f.first_ts)
        AND julianday(o2.order_ts) <= julianday(f.first_ts) + 30
  GROUP BY f.customer_id
)
SELECT f.first_order_experience,
       COUNT(*)                          AS new_customers,
       SUM(r.repeated_30d)               AS repeaters,
       ROUND(100.0 * AVG(r.repeated_30d), 1) AS repeat_30d_pct
FROM first_orders f JOIN rep r USING (customer_id)
GROUP BY f.first_order_experience
ORDER BY f.first_order_experience;
