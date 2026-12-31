-- refund_plan.sql
-- Incident Refund Plan for failed generations between 10:20 and 14:10 IST (+05:30).
-- Safe, idempotent, and auditable:
--   - Matches failed jobs in the incident window (IST, +05:30) that have a net deduction
--     (`capture` without `release` or prior `refund`).
--   - Refunds AT MOST ONCE per job_id (enforced by uq_credit_ledger_job_entry_type).
--   - Wrapped in a transaction with pre- and post-check totals.
--
-- Confirm the exact Friday incident date from the PDF brief before executing
-- (default below uses Friday 2026-12-25 in IST +05:30; 2026-12-29 is a Tuesday).

BEGIN;

-- Define incident window in IST (+05:30)
CREATE TEMP TABLE incident_window AS
SELECT TIMESTAMPTZ '2026-12-25 10:20:00+05:30' AS start_ts,
       TIMESTAMPTZ '2026-12-25 14:10:00+05:30' AS end_ts;

-- 1. Select eligible failed jobs matched to actual deductions
CREATE TEMP TABLE refund_candidates AS
SELECT j.id AS job_id,
       j.user_id,
       j.cost_credits AS refund_amount
FROM jobs j
CROSS JOIN incident_window w
WHERE j.status = 'failed'
  AND j.created_at >= w.start_ts
  AND j.created_at <= w.end_ts
  AND EXISTS (
      SELECT 1 FROM credit_ledger cl
      WHERE cl.job_id = j.id AND cl.entry_type = 'capture'
  )
  AND NOT EXISTS (
      SELECT 1 FROM credit_ledger cl
      WHERE cl.job_id = j.id AND cl.entry_type IN ('release', 'refund')
  );

-- 2. Preview candidates & total credits before mutating balances
SELECT COUNT(*) AS candidate_jobs,
       COALESCE(SUM(refund_amount), 0) AS total_credits_to_refund
FROM refund_candidates;

-- 3. Insert refund ledger entries (idempotent via unique (job_id, entry_type))
CREATE TEMP TABLE inserted_refunds AS
INSERT INTO credit_ledger (
    user_id, job_id, entry_type, amount, balance_delta, reserved_delta, note, request_id
)
SELECT rc.user_id,
       rc.job_id,
       'refund',
       rc.refund_amount,
       rc.refund_amount,
       0,
       'Incident refund for failed generation (10:20-14:10 IST window)',
       'incident-refund-friday-ist'
FROM refund_candidates rc
ON CONFLICT (job_id, entry_type) WHERE job_id IS NOT NULL DO NOTHING
RETURNING user_id, job_id, amount;

-- 4. Credit user balances using ONLY rows actually inserted above
UPDATE users u
SET credits_balance = u.credits_balance + agg.refund_total,
    updated_at = now()
FROM (
    SELECT user_id, SUM(amount) AS refund_total
    FROM inserted_refunds
    GROUP BY user_id
) agg
WHERE u.id = agg.user_id;

-- 5. Verify totals match exactly
SELECT
    (SELECT COUNT(*) FROM refund_candidates) AS candidate_jobs,
    (SELECT COALESCE(SUM(refund_amount), 0) FROM refund_candidates) AS expected_total,
    (SELECT COUNT(*) FROM inserted_refunds) AS refunded_jobs,
    (SELECT COALESCE(SUM(amount), 0) FROM inserted_refunds) AS actual_refunded_total;

-- Review output before switching ROLLBACK to COMMIT!
ROLLBACK;
