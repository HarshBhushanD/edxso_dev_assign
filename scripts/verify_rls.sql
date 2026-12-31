-- verify_rls.sql
-- Run against PostgreSQL as postgres (or check role metadata) to prove FORCE RLS.
-- Example:
--   docker compose -f infra/docker-compose.yml exec -T postgres psql -U postgres -d edxso -f - < scripts/verify_rls.sql

\echo '=== 1. Confirm app_user and worker_user cannot bypass RLS ==='
SELECT rolname, rolsuper, rolbypassrls, rolcreaterole, rolcreatedb
FROM pg_roles
WHERE rolname IN ('app_user', 'worker_user')
ORDER BY rolname;

\echo '=== 2. Confirm ENABLE + FORCE ROW LEVEL SECURITY on tenant tables ==='
SELECT relname AS table_name,
       relrowsecurity AS rls_enabled,
       relforcerowsecurity AS rls_forced
FROM pg_class
WHERE relname IN ('users', 'jobs', 'credit_ledger', 'audit_logs')
ORDER BY relname;

\echo '=== 3. Confirm app_user sees ZERO rows without tenant context ==='
SET ROLE app_user;
SELECT set_config('app.current_user_id', '', true);
SELECT set_config('app.current_role', 'user', true);
SELECT 'users_visible_no_ctx' AS check_name, COUNT(*) AS row_count FROM users
UNION ALL
SELECT 'jobs_visible_no_ctx', COUNT(*) FROM jobs
UNION ALL
SELECT 'ledger_visible_no_ctx', COUNT(*) FROM credit_ledger;
RESET ROLE;
