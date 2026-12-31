-- 001_init.sql
-- Run ONLY by the schema owner role (postgres) via app/db/migrate.py.
-- Application runtime connects as non-owner role `app_user` with FORCE RLS.
-- Background worker/reconciler connects as non-owner role `worker_user`.

CREATE EXTENSION IF NOT EXISTS pgcrypto;

-- ---------------------------------------------------------------------------
-- Tables
-- ---------------------------------------------------------------------------

CREATE TABLE IF NOT EXISTS users (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    email TEXT NOT NULL UNIQUE,
    password_hash TEXT NOT NULL,
    role TEXT NOT NULL CHECK (role IN ('user', 'admin')),
    credits_balance INTEGER NOT NULL DEFAULT 0 CHECK (credits_balance >= 0),
    credits_reserved INTEGER NOT NULL DEFAULT 0 CHECK (credits_reserved >= 0),
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS jobs (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id UUID NOT NULL REFERENCES users(id) ON DELETE RESTRICT,
    idempotency_key TEXT NOT NULL,
    style_preset TEXT NOT NULL,
    prompt_hash TEXT NOT NULL,
    prompt_text TEXT NOT NULL,
    cost_credits INTEGER NOT NULL CHECK (cost_credits > 0),
    status TEXT NOT NULL CHECK (
        status IN ('pending_enqueue', 'queued', 'running', 'succeeded', 'failed')
    ),
    rq_job_id TEXT NULL,
    attempts INTEGER NOT NULL DEFAULT 0 CHECK (attempts >= 0),
    max_retries INTEGER NOT NULL DEFAULT 2 CHECK (max_retries >= 0),
    simulate_failure BOOLEAN NOT NULL DEFAULT false,
    result_path TEXT NULL,
    error_message TEXT NULL,
    request_id TEXT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    started_at TIMESTAMPTZ NULL,
    finished_at TIMESTAMPTZ NULL,
    UNIQUE (user_id, idempotency_key)
);

CREATE INDEX IF NOT EXISTS idx_jobs_user_created ON jobs (user_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_jobs_status_updated ON jobs (status, updated_at ASC);
CREATE INDEX IF NOT EXISTS idx_jobs_created_status ON jobs (created_at, status);

CREATE TABLE IF NOT EXISTS credit_ledger (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id UUID NOT NULL REFERENCES users(id) ON DELETE RESTRICT,
    job_id UUID NULL REFERENCES jobs(id) ON DELETE RESTRICT,
    entry_type TEXT NOT NULL CHECK (
        entry_type IN ('grant', 'reserve', 'capture', 'release', 'refund', 'adjustment')
    ),
    amount INTEGER NOT NULL CHECK (amount > 0),
    balance_delta INTEGER NOT NULL,
    reserved_delta INTEGER NOT NULL,
    note TEXT NOT NULL DEFAULT '',
    request_id TEXT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- Enforce exactly-once reserve, capture, release, and refund per job_id.
CREATE UNIQUE INDEX IF NOT EXISTS uq_credit_ledger_job_entry_type
    ON credit_ledger (job_id, entry_type)
    WHERE job_id IS NOT NULL;

CREATE INDEX IF NOT EXISTS idx_credit_ledger_user_created
    ON credit_ledger (user_id, created_at DESC);

CREATE TABLE IF NOT EXISTS audit_logs (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    actor_user_id UUID NULL,
    event_type TEXT NOT NULL,
    resource_type TEXT NOT NULL,
    resource_id TEXT NULL,
    request_id TEXT NULL,
    details JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_audit_logs_created ON audit_logs (created_at DESC);

-- ---------------------------------------------------------------------------
-- Non-owner runtime roles (passwords are configured by app/db/migrate.py)
-- ---------------------------------------------------------------------------

DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'app_user') THEN
        CREATE ROLE app_user LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS;
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'worker_user') THEN
        CREATE ROLE worker_user LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS;
    END IF;
END
$$;

REVOKE ALL ON ALL TABLES IN SCHEMA public FROM PUBLIC;
GRANT USAGE ON SCHEMA public TO app_user, worker_user;

GRANT SELECT ON users TO app_user;
REVOKE UPDATE ON users FROM app_user;
-- Limit app_user UPDATE strictly to credit columns so it cannot escalate its own role or email/password.
GRANT UPDATE (credits_balance, credits_reserved, updated_at) ON users TO app_user;
GRANT SELECT, INSERT, UPDATE ON jobs TO app_user;
GRANT SELECT, INSERT ON credit_ledger TO app_user;
GRANT SELECT, INSERT ON audit_logs TO app_user;

GRANT SELECT, UPDATE ON users TO worker_user;
GRANT SELECT, UPDATE ON jobs TO worker_user;
GRANT SELECT, INSERT ON credit_ledger TO worker_user;
GRANT INSERT ON audit_logs TO worker_user;

-- ---------------------------------------------------------------------------
-- SECURITY DEFINER login lookup so app_user never needs broad SELECT on users
-- ---------------------------------------------------------------------------

CREATE OR REPLACE FUNCTION auth_lookup_user(p_email TEXT)
RETURNS TABLE (
    id UUID,
    email TEXT,
    password_hash TEXT,
    role TEXT
)
LANGUAGE sql
SECURITY DEFINER
SET search_path = public
AS $$
    SELECT u.id, u.email, u.password_hash, u.role
    FROM public.users u
    WHERE lower(u.email) = lower(p_email)
    LIMIT 1;
$$;

REVOKE ALL ON FUNCTION auth_lookup_user(TEXT) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION auth_lookup_user(TEXT) TO app_user;

-- ---------------------------------------------------------------------------
-- Helper functions for RLS context
-- ---------------------------------------------------------------------------

CREATE OR REPLACE FUNCTION current_app_user_id()
RETURNS UUID
LANGUAGE sql
STABLE
AS $$
    SELECT NULLIF(current_setting('app.current_user_id', true), '')::uuid;
$$;

CREATE OR REPLACE FUNCTION is_app_admin()
RETURNS BOOLEAN
LANGUAGE sql
STABLE
AS $$
    SELECT COALESCE(current_setting('app.current_role', true), '') = 'admin';
$$;

-- ---------------------------------------------------------------------------
-- Row Level Security (ENABLED + FORCED on all tenant tables)
-- ---------------------------------------------------------------------------

ALTER TABLE users ENABLE ROW LEVEL SECURITY;
ALTER TABLE users FORCE ROW LEVEL SECURITY;

DROP POLICY IF EXISTS users_app_isolation ON users;
CREATE POLICY users_app_isolation ON users
    FOR ALL
    TO app_user
    USING (id = current_app_user_id() OR is_app_admin())
    WITH CHECK (id = current_app_user_id() OR is_app_admin());

DROP POLICY IF EXISTS users_worker_access ON users;
CREATE POLICY users_worker_access ON users
    FOR ALL
    TO worker_user
    USING (true)
    WITH CHECK (true);

ALTER TABLE jobs ENABLE ROW LEVEL SECURITY;
ALTER TABLE jobs FORCE ROW LEVEL SECURITY;

DROP POLICY IF EXISTS jobs_app_isolation ON jobs;
CREATE POLICY jobs_app_isolation ON jobs
    FOR ALL
    TO app_user
    USING (user_id = current_app_user_id() OR is_app_admin())
    WITH CHECK (user_id = current_app_user_id() OR is_app_admin());

DROP POLICY IF EXISTS jobs_worker_access ON jobs;
CREATE POLICY jobs_worker_access ON jobs
    FOR ALL
    TO worker_user
    USING (true)
    WITH CHECK (true);

ALTER TABLE credit_ledger ENABLE ROW LEVEL SECURITY;
ALTER TABLE credit_ledger FORCE ROW LEVEL SECURITY;

DROP POLICY IF EXISTS ledger_app_isolation ON credit_ledger;
CREATE POLICY ledger_app_isolation ON credit_ledger
    FOR ALL
    TO app_user
    USING (user_id = current_app_user_id() OR is_app_admin())
    WITH CHECK (user_id = current_app_user_id() OR is_app_admin());

DROP POLICY IF EXISTS ledger_worker_access ON credit_ledger;
CREATE POLICY ledger_worker_access ON credit_ledger
    FOR ALL
    TO worker_user
    USING (true)
    WITH CHECK (true);

ALTER TABLE audit_logs ENABLE ROW LEVEL SECURITY;
ALTER TABLE audit_logs FORCE ROW LEVEL SECURITY;

DROP POLICY IF EXISTS audit_app_insert ON audit_logs;
CREATE POLICY audit_app_insert ON audit_logs
    FOR INSERT
    TO app_user
    WITH CHECK (actor_user_id = current_app_user_id() OR actor_user_id IS NULL);

DROP POLICY IF EXISTS audit_app_admin_select ON audit_logs;
CREATE POLICY audit_app_admin_select ON audit_logs
    FOR SELECT
    TO app_user
    USING (is_app_admin());

DROP POLICY IF EXISTS audit_worker_insert ON audit_logs;
CREATE POLICY audit_worker_insert ON audit_logs
    FOR INSERT
    TO worker_user
    WITH CHECK (true);
