-- PostgreSQL-only row-level security. Applied after store initialize().
-- No secrets, table contents or tenant identifiers are embedded here.
--
-- Request-path stores set these transaction-local settings (set_config(..., true)):
--   app.tenant_id                 tenant-owned table rows
--   app.auth_issuer + app.auth_subject   pre-auth membership lookup
--   app.session_digest            pre-auth session lookup by token digest
--   app.oidc_state_hash           single-use OIDC state row
--   app.rate_limit_scope + app.rate_limit_key  rate-limit bucket
--   app.auth_event_scope='global' tenantless auth audit INSERT
-- Unset or empty context fails closed: no rows are visible or writable.
-- Policies target PUBLIC so a separately provisioned application role is
-- governed even though migrations are applied by the owner role.

DO $migration$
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
      EXECUTE format('ALTER TABLE %I FORCE ROW LEVEL SECURITY', t);
      IF NOT EXISTS (SELECT 1 FROM pg_policies WHERE schemaname = current_schema()
                     AND tablename = t AND policyname = 'tenant_isolation') THEN
        EXECUTE format(
          'CREATE POLICY tenant_isolation ON %I FOR ALL TO PUBLIC '
          'USING (tenant_id = NULLIF(current_setting(''app.tenant_id'', true), '''')) '
          'WITH CHECK (tenant_id = NULLIF(current_setting(''app.tenant_id'', true), ''''))',
          t);
      END IF;
    END IF;
  END LOOP;

  FOREACH t IN ARRAY ARRAY[
    'sematik_oidc_states_v1',
    'sematik_auth_attempts_v1'
  ]
  LOOP
    IF EXISTS (SELECT 1 FROM information_schema.tables
               WHERE table_schema = current_schema() AND table_name = t) THEN
      EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY', t);
      EXECUTE format('ALTER TABLE %I FORCE ROW LEVEL SECURITY', t);
    END IF;
  END LOOP;

  IF EXISTS (SELECT 1 FROM information_schema.tables
             WHERE table_schema = current_schema()
               AND table_name = 'sematik_identity_membership_v1')
     AND NOT EXISTS (SELECT 1 FROM pg_policies WHERE schemaname = current_schema()
                     AND tablename = 'sematik_identity_membership_v1'
                     AND policyname = 'membership_self_lookup') THEN
    EXECUTE $policy$
      CREATE POLICY membership_self_lookup ON sematik_identity_membership_v1
        FOR SELECT TO PUBLIC
        USING (
          issuer = NULLIF(current_setting('app.auth_issuer', true), '')
          AND subject = NULLIF(current_setting('app.auth_subject', true), '')
        )
    $policy$;
  END IF;

  IF EXISTS (SELECT 1 FROM information_schema.tables
             WHERE table_schema = current_schema()
               AND table_name = 'sematik_auth_sessions_v1')
     AND NOT EXISTS (SELECT 1 FROM pg_policies WHERE schemaname = current_schema()
                     AND tablename = 'sematik_auth_sessions_v1'
                     AND policyname = 'session_token_lookup') THEN
    EXECUTE $policy$
      CREATE POLICY session_token_lookup ON sematik_auth_sessions_v1
        FOR SELECT TO PUBLIC
        USING (
          session_digest = NULLIF(current_setting('app.session_digest', true), '')
        )
    $policy$;
  END IF;

  IF EXISTS (SELECT 1 FROM information_schema.tables
             WHERE table_schema = current_schema()
               AND table_name = 'sematik_auth_events_v1')
     AND NOT EXISTS (SELECT 1 FROM pg_policies WHERE schemaname = current_schema()
                     AND tablename = 'sematik_auth_events_v1'
                     AND policyname = 'auth_event_global_insert') THEN
    EXECUTE $policy$
      CREATE POLICY auth_event_global_insert ON sematik_auth_events_v1
        FOR INSERT TO PUBLIC
        WITH CHECK (
          tenant_id IS NULL
          AND current_setting('app.auth_event_scope', true) = 'global'
        )
    $policy$;
  END IF;

  IF EXISTS (SELECT 1 FROM information_schema.tables
             WHERE table_schema = current_schema()
               AND table_name = 'sematik_oidc_states_v1')
     AND NOT EXISTS (SELECT 1 FROM pg_policies WHERE schemaname = current_schema()
                     AND tablename = 'sematik_oidc_states_v1'
                     AND policyname = 'oidc_state_lookup') THEN
    EXECUTE $policy$
      CREATE POLICY oidc_state_lookup ON sematik_oidc_states_v1
        FOR ALL TO PUBLIC
        USING (
          state_hash = NULLIF(current_setting('app.oidc_state_hash', true), '')
        )
        WITH CHECK (
          state_hash = NULLIF(current_setting('app.oidc_state_hash', true), '')
        )
    $policy$;
  END IF;

  IF EXISTS (SELECT 1 FROM information_schema.tables
             WHERE table_schema = current_schema()
               AND table_name = 'sematik_auth_attempts_v1')
     AND NOT EXISTS (SELECT 1 FROM pg_policies WHERE schemaname = current_schema()
                     AND tablename = 'sematik_auth_attempts_v1'
                     AND policyname = 'rate_limit_bucket') THEN
    EXECUTE $policy$
      CREATE POLICY rate_limit_bucket ON sematik_auth_attempts_v1
        FOR ALL TO PUBLIC
        USING (
          scope = NULLIF(current_setting('app.rate_limit_scope', true), '')
          AND key_hash = NULLIF(current_setting('app.rate_limit_key', true), '')
        )
        WITH CHECK (
          scope = NULLIF(current_setting('app.rate_limit_scope', true), '')
          AND key_hash = NULLIF(current_setting('app.rate_limit_key', true), '')
        )
    $policy$;
  END IF;
END $migration$;
