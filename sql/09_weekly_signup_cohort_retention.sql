-- 09  Weekly signup cohorts: % of the cohort that completes a repeat order in week N after signup.
-- (Cohorts after week 14 are right-censored, so they are left out.)
WITH c AS (
  SELECT customer_id, signup_date,
         CAST((julianday(signup_date) - julianday('2026-08-03')) / 7 AS INT) AS cohort_week
  FROM customers WHERE signup_date >= '2026-08-03'
),
sizes AS (SELECT cohort_week, COUNT(*) AS cohort_size FROM c GROUP BY 1),
act AS (
  SELECT c.cohort_week,
         CAST((julianday(o.order_date) - julianday(c.signup_date)) / 7 AS INT) AS weeks_since_signup,
         COUNT(DISTINCT o.customer_id) AS active_customers
  FROM c JOIN orders o
    ON o.customer_id = c.customer_id AND o.status = 'completed' AND o.is_first_order = 0
  GROUP BY 1, 2
)
SELECT a.cohort_week, s.cohort_size, a.weeks_since_signup,
       a.active_customers, ROUND(100.0 * a.active_customers / s.cohort_size, 1) AS pct_active
FROM act a JOIN sizes s USING (cohort_week)
WHERE a.weeks_since_signup BETWEEN 0 AND 4 AND a.cohort_week <= 14
ORDER BY a.cohort_week, a.weeks_since_signup;
