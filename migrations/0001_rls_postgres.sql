-- PostgreSQL-only tenant isolation policies. Applied after store initialize().
-- No secrets, table contents or tenant identifiers are embedded here.
-- The application must set a transaction-local context on every request:
--   SELECT set_config('app.tenant_id', %s, true)

DO $$
DECLARE
  t text;
BEGIN
  FOREACH t IN ARRAY ARRAY[
    'sematik_project_snapshots_v1',
    'sematik_identity_membership_v1',
    'sematik_auth_sessions_v1',
    'sematik_auth_events_v1',
    'sematik_documents_v1',
    'sematik_passages_v1'
  ]
  LOOP
    IF EXISTS (SELECT 1 FROM information_schema.tables
               WHERE table_schema = current_schema() AND table_name = t) THEN
      EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY', t);
      IF NOT EXISTS (SELECT 1 FROM pg_policies WHERE schemaname = current_schema()
                     AND tablename = t AND policyname = 'tenant_isolation') THEN
        EXECUTE format(
          'CREATE POLICY tenant_isolation ON %I FOR ALL TO CURRENT_USER '
          'USING (tenant_id = current_setting(''app.tenant_id'', true)) '
          'WITH CHECK (tenant_id = current_setting(''app.tenant_id'', true))', t);
      END IF;
    END IF;
  END LOOP;
END $$;
