# Refund Plan: Failed Generations (10:20 – 14:10 IST)

## Scope & Safety Rules
- **Window:** **`10:20:00` to `14:10:00` IST (`+05:30`)** on the incident Friday *(note: 2026-12-29 is a Tuesday; `scripts/refund_plan.sql` uses Friday `2026-12-25` in `+05:30` as the template date — confirm the exact Friday date from the PDF brief before running in production).*
- **UTC equivalents for ISO-8601 APIs:** `10:20 IST` = `04:50 UTC`, `14:10 IST` = `08:40 UTC`.
- **Assumption:** Browser requests sent to `localhost` cannot deduct server-side credits. Therefore we refund **only** failed jobs in the production database (out of the **312** reported failed generations) that have a verified **`capture`** ledger entry and **no** existing `release` or `refund` entry.
- **Exactly-once guarantee:** Enforced by PostgreSQL unique partial index `uq_credit_ledger_job_entry_type` on `(job_id, entry_type) WHERE job_id IS NOT NULL` plus `ON CONFLICT DO NOTHING`.

## Step-by-Step Procedure

### 1. Dry-Run Preview (Read-Only)
Use either the Admin API preview endpoint (passing `+05:30` or UTC equivalent):
```text
GET /api/admin/refund-preview?start_ts=2026-12-25T10:20:00%2B05:30&end_ts=2026-12-25T14:10:00%2B05:30
```
or run `scripts/refund_plan.sql` as-is (it ends with `ROLLBACK;` by default so no data is mutated).

Confirm:
- `candidate_jobs` is bounded by the `312` reported failed generations (explain any delta, e.g., retries already released vs captured deductions).
- `total_credits_to_refund` matches `SUM(amount)` of matching `capture` entries.
- No job already has a `release` or `refund` entry.

### 2. Preserve Audit Snapshot
Before applying refunds, export the candidate list to an encrypted/access-controlled incident folder (never commit user emails or PII to Git):
```sql
\copy (SELECT * FROM refund_candidates) TO 'refund_candidates_friday_ist.csv' CSV HEADER;
```

### 3. Execute Transactional Refund
Change the final line of `scripts/refund_plan.sql` from `ROLLBACK;` to `COMMIT;` and run it once inside a change window with peer review:
```bash
docker compose --env-file .env -f infra/docker-compose.yml exec -T postgres \
  psql -U postgres -d edxso -v ON_ERROR_STOP=1 -f - < scripts/refund_plan.sql
```

### 4. Reconcile & Verify Totals
1. Confirm the final query output shows:
   - `candidate_jobs == refunded_jobs`
   - `expected_total == actual_refunded_total`
2. Re-run `/api/admin/refund-preview` and confirm `eligible_count == 0` and `total_credits_to_refund == 0`.
3. Verify idempotency: re-running `scripts/refund_plan.sql` inserts `0` new rows and adds `0` credits.
4. Spot-check global balance invariant:
   ```sql
   SELECT COUNT(*) FROM users WHERE credits_balance < 0 OR credits_reserved < 0;
   -- Must be 0
   ```

### 5. User Communication Template
Send only to users present in the exported `refund_candidates` list:

> **Subject:** Credit refund applied for failed generation jobs (10:20–14:10 IST)
>
> We experienced a service disruption between 10:20 and 14:10 IST on Friday that caused some generation jobs to fail. We reviewed our credit ledger and have automatically refunded **{{refund_amount}} credits** for **{{job_count}}** affected job(s) back to your available balance. You can verify the refund entry in your **Credit Ledger** inside the console. No action is needed from you. We apologize for the disruption and have added automated checks to prevent this from recurring.
