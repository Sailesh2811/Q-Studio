-- admin_contract 2.1.0: generated from backend/qstudio_api/qstudio_api/admin_contract/pg.py. Do not edit.
CREATE SCHEMA IF NOT EXISTS admin_contract;

DO $$ BEGIN
        IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'qualium_admin_contract')
           AND NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'qaulium_admin_contract') THEN
            ALTER ROLE qualium_admin_contract RENAME TO qaulium_admin_contract;
        ELSIF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'qaulium_admin_contract') THEN
            CREATE ROLE qaulium_admin_contract NOLOGIN NOINHERIT;
        END IF;
    END $$;

CREATE OR REPLACE FUNCTION admin_contract.contract_version() RETURNS text
        LANGUAGE sql IMMUTABLE AS $$ SELECT '2.1.0'::text $$;

CREATE OR REPLACE FUNCTION admin_contract._next_recharge(anchor double precision) RETURNS timestamptz
        LANGUAGE plpgsql STABLE AS $$
        DECLARE
            a timestamp := to_timestamp(anchor) AT TIME ZONE 'UTC';
            n integer;
            t timestamp;
        BEGIN
            IF to_timestamp(anchor) > now() THEN
                RETURN (a + interval '1 month') AT TIME ZONE 'UTC';
            END IF;
            n := (extract(year FROM (now() AT TIME ZONE 'UTC'))::int - extract(year FROM a)::int) * 12
                 + extract(month FROM (now() AT TIME ZONE 'UTC'))::int - extract(month FROM a)::int;
            n := greatest(n - 1, 0);
            LOOP
                t := a + make_interval(months => n);
                EXIT WHEN (t AT TIME ZONE 'UTC') > now();
                n := n + 1;
            END LOOP;
            RETURN t AT TIME ZONE 'UTC';
        END $$;

CREATE OR REPLACE FUNCTION admin_contract._require(p_actor text, p_reason text, p_request_id uuid) RETURNS void
        LANGUAGE plpgsql IMMUTABLE AS $$
        BEGIN
            IF p_actor IS NULL OR length(trim(p_actor)) = 0 THEN
                RAISE EXCEPTION 'admin_contract: an actor is required' USING ERRCODE = '22023';
            END IF;
            IF p_reason IS NULL OR length(trim(p_reason)) < 3 THEN
                RAISE EXCEPTION 'admin_contract: a reason is required' USING ERRCODE = '22023';
            END IF;
            IF p_request_id IS NULL THEN
                RAISE EXCEPTION 'admin_contract: a request id is required' USING ERRCODE = '22023';
            END IF;
        END $$;

CREATE OR REPLACE FUNCTION admin_contract._replay(p_fn text, p_request_id uuid) RETURNS jsonb
        LANGUAGE sql STABLE AS $$
        SELECT (after_value::jsonb) || jsonb_build_object('replayed', true)
        FROM public.admin_contract_audit WHERE fn = p_fn AND request_id = p_request_id::text $$;

CREATE OR REPLACE FUNCTION admin_contract._audit(p_fn text, p_actor text, p_target text, p_args jsonb,
            p_before jsonb, p_after jsonb, p_reason text, p_request_id uuid) RETURNS void
        LANGUAGE sql AS $$
        INSERT INTO public.admin_contract_audit (id, ts, actor, fn, target, args, before_value, after_value, reason, request_id)
        VALUES ('aca-' || p_request_id::text || '-' || p_fn, extract(epoch FROM clock_timestamp()), p_actor, p_fn, p_target,
                p_args::text, p_before::text, p_after::text, p_reason, p_request_id::text) $$;

CREATE OR REPLACE FUNCTION admin_contract._status(p_user text) RETURNS jsonb
        LANGUAGE sql STABLE AS $$
        SELECT coalesce(
            (SELECT jsonb_build_object('status', s.status, 'reason', s.reason, 'purge_after', s.purge_after)
             FROM public.account_status s WHERE s.user_id = p_user),
            jsonb_build_object('status', 'active', 'reason', NULL, 'purge_after', NULL)) $$;

CREATE OR REPLACE FUNCTION admin_contract._write_status(p_user text, p_status text, p_reason text, p_by text,
            p_purge_after double precision) RETURNS void
        LANGUAGE sql AS $$
        INSERT INTO public.account_status (user_id, status, reason, changed, changed_by, purge_after)
        VALUES (p_user, p_status, p_reason, extract(epoch FROM clock_timestamp()), p_by, p_purge_after)
        ON CONFLICT (user_id) DO UPDATE SET status = excluded.status, reason = excluded.reason,
            changed = excluded.changed, changed_by = excluded.changed_by, purge_after = excluded.purge_after $$;

CREATE OR REPLACE VIEW admin_contract.accounts_v1 AS
        SELECT u.id AS user_id, u.email, u.name AS display_name,
               coalesce(s.status, 'active') AS status, s.reason AS status_reason,
               CASE WHEN s.purge_after IS NULL THEN NULL ELSE to_timestamp(s.purge_after) END AS purge_after,
               to_timestamp(u.created) AS created_at,
               (SELECT to_timestamp(max(r.created)) FROM public.runs r WHERE r.user_id = u.id) AS last_active_at,
               po.org_id AS personal_org_id,
               coalesce(p.plan, (SELECT c.key FROM public.plan_catalog c WHERE c.is_default = 1 LIMIT 1)) AS plan,
               (u.mfa_enabled = 1) AS mfa_enabled
        FROM public.users u
        LEFT JOIN public.account_status s ON s.user_id = u.id
        LEFT JOIN LATERAL (
            SELECT m.org_id FROM public.memberships m JOIN public.orgs o ON o.id = m.org_id
            WHERE m.user_id = u.id AND o.personal = 1 ORDER BY m.created LIMIT 1) po ON true
        LEFT JOIN public.org_plans p ON p.org_id = po.org_id;

CREATE OR REPLACE VIEW admin_contract.battery_balances_v1 AS
        SELECT o.id AS org_id, o.name AS org_name, (o.personal = 1) AS personal,
               (SELECT coalesce(sum(l.delta), 0) FROM public.battery_ledger l WHERE l.org_id = o.id)::numeric / 1000000 AS balance,
               p.plan,
               c.recharge AS monthly_allowance,
               c.rollover_cap,
               CASE WHEN p.anchor IS NULL THEN NULL ELSE admin_contract._next_recharge(p.anchor) END AS next_recharge_at,
               (SELECT b.monthly_cap FROM public.battery_budgets b WHERE b.org_id = o.id AND b.user_id = '')::numeric / 1000000 AS spend_cap
        FROM public.orgs o
        LEFT JOIN public.org_plans p ON p.org_id = o.id
        LEFT JOIN public.plan_catalog c ON c.key = p.plan;

CREATE OR REPLACE VIEW admin_contract.battery_usage_daily_v1 AS
        SELECT l.org_id,
               (to_timestamp(l.ts) AT TIME ZONE 'UTC')::date AS day,
               l.reason,
               coalesce(l.meta::jsonb ->> 'feature', CASE WHEN l.run_id IS NOT NULL THEN 'simulation' ELSE l.reason END) AS service,
               l.backend,
               sum(l.delta)::numeric / 1000000 AS batteries_delta,
               sum(CASE WHEN l.delta < 0 THEN -l.delta ELSE 0 END)::numeric / 1000000 AS batteries_used,
               sum(coalesce((l.meta::jsonb ->> 'would_charge')::bigint, 0))::numeric / 1000000 AS batteries_metered_uncharged,
               count(DISTINCT l.run_id) AS runs,
               count(*) AS entries
        FROM public.battery_ledger l
        GROUP BY l.org_id, (to_timestamp(l.ts) AT TIME ZONE 'UTC')::date, l.reason,
                 coalesce(l.meta::jsonb ->> 'feature', CASE WHEN l.run_id IS NOT NULL THEN 'simulation' ELSE l.reason END), l.backend;

CREATE OR REPLACE VIEW admin_contract.plan_assignments_v1 AS
        SELECT p.org_id, p.plan, to_timestamp(p.anchor) AS period_anchor, to_timestamp(p.updated) AS assigned_at, p.assigned_by
        FROM public.org_plans p;

CREATE OR REPLACE VIEW admin_contract.entitlement_grants_v1 AS
        SELECT g.id AS grant_id, g.org_id, g.perk, g.value::jsonb AS value,
               CASE WHEN g.expires IS NULL THEN NULL ELSE to_timestamp(g.expires) END AS expires_at,
               g.granted_by, g.reason, to_timestamp(g.created) AS created_at,
               CASE WHEN g.revoked IS NULL THEN NULL ELSE to_timestamp(g.revoked) END AS revoked_at, g.revoked_by,
               (g.revoked IS NULL AND (g.expires IS NULL OR g.expires > extract(epoch FROM now()))) AS active
        FROM public.entitlement_grants g;

CREATE OR REPLACE VIEW admin_contract.usage_summary_v1 AS
        SELECT o.id AS org_id,
               (SELECT count(*) FROM public.projects x WHERE x.org_id = o.id AND x.deleted_at IS NULL) AS projects,
               (SELECT count(*) FROM public.instances x WHERE x.org_id = o.id) AS instances,
               (SELECT count(*) FROM public.instance_keys x WHERE x.org_id = o.id AND x.revoked IS NULL) AS api_keys,
               (SELECT count(*) FROM public.datasets x WHERE x.org_id = o.id) AS datasets,
               (SELECT count(*) FROM public.artifacts x WHERE x.org_id = o.id) AS artifacts,
               (SELECT count(*) FROM public.runs x WHERE x.org_id = o.id) AS runs_total,
               (SELECT count(*) FROM public.runs x WHERE x.org_id = o.id AND x.created > extract(epoch FROM now()) - 30 * 86400) AS runs_30d,
               (SELECT count(*) FROM public.memberships x WHERE x.org_id = o.id) AS members,
               ((SELECT coalesce(sum(x.result_bytes), 0) FROM public.runs x WHERE x.org_id = o.id AND x.cached_from IS NULL)
                + (SELECT coalesce(sum(b), 0) FROM (
                       SELECT DISTINCT v.sha256 AS s, v.bytes AS b FROM public.dataset_versions v WHERE v.org_id = o.id
                       UNION SELECT DISTINCT v.table_sha256, v.table_bytes FROM public.dataset_versions v WHERE v.org_id = o.id) d)
                + (SELECT coalesce(sum(b), 0) FROM (
                       SELECT DISTINCT a.sha256 AS s, a.bytes AS b FROM public.artifacts a WHERE a.org_id = o.id) d)
               )::bigint AS storage_bytes
        FROM public.orgs o;

CREATE OR REPLACE VIEW admin_contract.aiden_usage_daily_v1 AS
        SELECT a.org_id, (to_timestamp(a.ts) AT TIME ZONE 'UTC')::date AS day,
               count(*) AS requests, sum(a.input_tokens) AS input_tokens, sum(a.cached_tokens) AS cached_tokens,
               sum(a.output_tokens) AS output_tokens, sum(coalesce(a.list_usd, 0)) AS list_usd
        FROM public.aiden_usage a
        GROUP BY a.org_id, (to_timestamp(a.ts) AT TIME ZONE 'UTC')::date;

CREATE OR REPLACE VIEW admin_contract.plans_v1 AS
        SELECT c.key AS plan, c.name, c.position, c.recharge, c.rollover_cap, c.storage_quota_gb,
               c.perks::jsonb AS perks, (c.is_default = 1) AS is_default, to_timestamp(c.synced) AS synced_at
        FROM public.plan_catalog c;

CREATE OR REPLACE VIEW admin_contract.access_settings_v1 AS
        SELECT coalesce((SELECT s.value FROM public.platform_settings s WHERE s.key = 'access_mode'), 'open') AS access_mode,
               (SELECT to_timestamp(s.updated) FROM public.platform_settings s WHERE s.key = 'access_mode') AS updated_at,
               (SELECT s.updated_by FROM public.platform_settings s WHERE s.key = 'access_mode') AS updated_by;

CREATE OR REPLACE VIEW admin_contract.invites_v1 AS
        SELECT i.id AS invite_id, i.email, i.created_by, to_timestamp(i.created) AS created_at,
               to_timestamp(i.expires) AS expires_at,
               CASE WHEN i.used IS NULL THEN NULL ELSE to_timestamp(i.used) END AS used_at, i.used_by
        FROM public.invites i;

CREATE OR REPLACE VIEW admin_contract.purged_accounts_v1 AS
        SELECT p.user_id, p.auth_subject, to_timestamp(p.purged) AS purged_at,
               CASE WHEN p.auth_deleted IS NULL THEN NULL ELSE to_timestamp(p.auth_deleted) END AS auth_deleted_at, p.auth_deleted_by
        FROM public.purged_accounts p;

CREATE OR REPLACE VIEW admin_contract.contract_audit_v1 AS
        SELECT a.id, to_timestamp(a.ts) AS at, a.actor, a.fn, a.target, a.reason, a.request_id,
               a.before_value::jsonb AS before_value, a.after_value::jsonb AS after_value
        FROM public.admin_contract_audit a;

CREATE OR REPLACE VIEW admin_contract.effective_plans_v1 AS
        SELECT c.key AS plan, c.name, c.position,
               coalesce(o.recharge, c.recharge) AS recharge,
               coalesce(o.rollover_cap, c.rollover_cap) AS rollover_cap,
               c.recharge AS base_recharge, c.rollover_cap AS base_rollover_cap,
               (o.id IS NOT NULL) AS overridden, o.set_by AS override_set_by,
               CASE WHEN o.set_at IS NULL THEN NULL ELSE to_timestamp(o.set_at) END AS override_set_at,
               o.reason AS override_reason, c.storage_quota_gb, (c.is_default = 1) AS is_default
        FROM public.plan_catalog c
        LEFT JOIN LATERAL (
            SELECT x.id, x.recharge, x.rollover_cap, x.set_by, x.set_at, x.reason FROM public.plan_overrides x
            WHERE x.plan = c.key ORDER BY x.set_at DESC, x.id DESC LIMIT 1) o ON true;

CREATE OR REPLACE VIEW admin_contract.battery_balances_v1 AS
        SELECT o.id AS org_id, o.name AS org_name, (o.personal = 1) AS personal,
               (SELECT coalesce(sum(l.delta), 0) FROM public.battery_ledger l WHERE l.org_id = o.id)::numeric / 1000000 AS balance,
               p.plan,
               e.recharge AS monthly_allowance,
               e.rollover_cap,
               CASE WHEN p.anchor IS NULL THEN NULL ELSE admin_contract._next_recharge(p.anchor) END AS next_recharge_at,
               (SELECT b.monthly_cap FROM public.battery_budgets b WHERE b.org_id = o.id AND b.user_id = '')::numeric / 1000000 AS spend_cap
        FROM public.orgs o
        LEFT JOIN public.org_plans p ON p.org_id = o.id
        LEFT JOIN admin_contract.effective_plans_v1 e ON e.plan = p.plan;

CREATE OR REPLACE VIEW admin_contract.battery_usage_daily_v1 AS
        SELECT l.org_id,
               (to_timestamp(l.ts) AT TIME ZONE 'UTC')::date AS day,
               l.reason,
               coalesce(l.meta::jsonb ->> 'feature', CASE WHEN l.run_id IS NOT NULL THEN 'simulation' ELSE l.reason END) AS service,
               l.backend,
               sum(l.delta)::numeric / 1000000 AS batteries_delta,
               sum(CASE WHEN l.delta < 0 THEN -l.delta ELSE 0 END)::numeric / 1000000 AS batteries_used,
               sum(CASE
                 WHEN (l.meta::jsonb ->> 'would_charge') ~ '^-{0,1}[0-9]+$' THEN (l.meta::jsonb ->> 'would_charge')::bigint
                 WHEN (l.meta::jsonb ->> 'would_charge') ~ '^-{0,1}([0-9]+\.{0,1}[0-9]*|\.[0-9]+)([eE][-+]{0,1}[0-9]+){0,1}$'
                     THEN round((l.meta::jsonb ->> 'would_charge')::numeric * 1000000)::bigint
                 ELSE 0
               END)::numeric / 1000000 AS batteries_metered_uncharged,
               count(DISTINCT l.run_id) AS runs,
               count(*) AS entries
        FROM public.battery_ledger l
        GROUP BY l.org_id, (to_timestamp(l.ts) AT TIME ZONE 'UTC')::date, l.reason,
                 coalesce(l.meta::jsonb ->> 'feature', CASE WHEN l.run_id IS NOT NULL THEN 'simulation' ELSE l.reason END), l.backend;

CREATE OR REPLACE FUNCTION admin_contract.grant_plan(p_org text, p_plan text, p_actor text, p_reason text, p_request_id uuid)
        RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public AS $$
        DECLARE prior jsonb; result jsonb;
        BEGIN
            PERFORM admin_contract._require(p_actor, p_reason, p_request_id);
            result := admin_contract._replay('grant_plan', p_request_id);
            IF result IS NOT NULL THEN RETURN result; END IF;
            IF NOT EXISTS (SELECT 1 FROM public.orgs WHERE id = p_org) THEN
                RAISE EXCEPTION 'admin_contract: no org %', p_org USING ERRCODE = 'P0002';
            END IF;
            IF NOT EXISTS (SELECT 1 FROM public.plan_catalog WHERE key = p_plan) THEN
                RAISE EXCEPTION 'admin_contract: no plan %', p_plan USING ERRCODE = '22023';
            END IF;
            SELECT jsonb_build_object('plan', plan, 'anchor', anchor) INTO prior FROM public.org_plans WHERE org_id = p_org;
            -- As Batteries.set_plan: a new billing period starts now; Studio's recharge opens it (ensure_recharged).
            INSERT INTO public.org_plans (org_id, plan, anchor, assigned_by, updated)
            VALUES (p_org, p_plan, round(extract(epoch FROM clock_timestamp())::numeric, 3), 'admin:' || p_actor, extract(epoch FROM clock_timestamp()))
            ON CONFLICT (org_id) DO UPDATE SET plan = excluded.plan, anchor = excluded.anchor,
                assigned_by = excluded.assigned_by, updated = excluded.updated;
            result := jsonb_build_object('ok', true, 'org_id', p_org, 'plan', p_plan);
            PERFORM admin_contract._audit('grant_plan', p_actor, p_org, jsonb_build_object('plan', p_plan), prior, result, p_reason, p_request_id);
            RETURN result;
        END $$;

CREATE OR REPLACE FUNCTION admin_contract.set_account_status(p_user text, p_status text, p_actor text, p_reason text, p_request_id uuid)
        RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public AS $$
        DECLARE prior jsonb; result jsonb;
        BEGIN
            PERFORM admin_contract._require(p_actor, p_reason, p_request_id);
            result := admin_contract._replay('set_account_status', p_request_id);
            IF result IS NOT NULL THEN RETURN result; END IF;
            IF p_status NOT IN ('active', 'pending', 'suspended') THEN
                RAISE EXCEPTION 'admin_contract: status must be active, pending or suspended (deletion: request_account_deletion)' USING ERRCODE = '22023';
            END IF;
            IF NOT EXISTS (SELECT 1 FROM public.users WHERE id = p_user) THEN
                RAISE EXCEPTION 'admin_contract: no user %', p_user USING ERRCODE = 'P0002';
            END IF;
            prior := admin_contract._status(p_user);
            PERFORM admin_contract._write_status(p_user, p_status, p_reason, 'admin:' || p_actor, NULL);
            result := jsonb_build_object('ok', true, 'user_id', p_user, 'status', p_status);
            PERFORM admin_contract._audit('set_account_status', p_actor, p_user, jsonb_build_object('status', p_status), prior, result, p_reason, p_request_id);
            RETURN result;
        END $$;

CREATE OR REPLACE FUNCTION admin_contract.adjust_batteries(p_org text, p_batteries numeric, p_actor text, p_reason text, p_request_id uuid)
        RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public AS $$
        DECLARE delta bigint; ledger_id text; before_level bigint; result jsonb;
        BEGIN
            PERFORM admin_contract._require(p_actor, p_reason, p_request_id);
            result := admin_contract._replay('adjust_batteries', p_request_id);
            IF result IS NOT NULL THEN RETURN result; END IF;
            IF NOT EXISTS (SELECT 1 FROM public.orgs WHERE id = p_org) THEN
                RAISE EXCEPTION 'admin_contract: no org %', p_org USING ERRCODE = 'P0002';
            END IF;
            delta := round(p_batteries * 1000000);
            IF delta = 0 OR abs(p_batteries) > 1000000 THEN
                RAISE EXCEPTION 'admin_contract: adjust by a non-zero amount of at most 1,000,000 batteries' USING ERRCODE = '22023';
            END IF;
            SELECT coalesce(sum(l.delta), 0) INTO before_level FROM public.battery_ledger l WHERE l.org_id = p_org;
            -- Append-only: one new ledger row; its id is derived from the request id, so a retry cannot add a second.
            ledger_id := 'l-admin-' || p_request_id::text;
            INSERT INTO public.battery_ledger (id, org_id, user_id, delta, reason, run_id, backend, stage, ts, meta)
            VALUES (ledger_id, p_org, 'admin:' || p_actor, delta,
                    CASE WHEN delta > 0 THEN 'grant' ELSE 'admin_deduct' END, NULL, NULL, NULL,
                    extract(epoch FROM clock_timestamp()),
                    jsonb_build_object('note', left(p_reason, 200), 'actor', p_actor, 'request_id', p_request_id::text, 'via', 'admin_contract')::text);
            result := jsonb_build_object('ok', true, 'org_id', p_org, 'ledger_id', ledger_id,
                                         'batteries', delta::numeric / 1000000, 'balance', (before_level + delta)::numeric / 1000000);
            PERFORM admin_contract._audit('adjust_batteries', p_actor, p_org, jsonb_build_object('batteries', p_batteries),
                                          jsonb_build_object('balance', before_level::numeric / 1000000), result, p_reason, p_request_id);
            RETURN result;
        END $$;

CREATE OR REPLACE FUNCTION admin_contract.set_entitlement_grant(p_org text, p_perk text, p_value jsonb, p_expires timestamptz,
            p_actor text, p_reason text, p_request_id uuid)
        RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public AS $$
        DECLARE prior jsonb; result jsonb; gid text;
        BEGIN
            PERFORM admin_contract._require(p_actor, p_reason, p_request_id);
            result := admin_contract._replay('set_entitlement_grant', p_request_id);
            IF result IS NOT NULL THEN RETURN result; END IF;
            IF NOT EXISTS (SELECT 1 FROM public.orgs WHERE id = p_org) THEN
                RAISE EXCEPTION 'admin_contract: no org %', p_org USING ERRCODE = 'P0002';
            END IF;
            IF p_perk <> 'spend_cap' AND NOT EXISTS (SELECT 1 FROM public.plan_catalog c WHERE (c.perks::jsonb -> p_perk) IS NOT NULL) THEN
                RAISE EXCEPTION 'admin_contract: % is not a perk of any plan', p_perk USING ERRCODE = '22023';
            END IF;
            IF p_perk = 'spend_cap' THEN
                RAISE EXCEPTION 'admin_contract: spend caps are set with set_spend_cap' USING ERRCODE = '22023';
            END IF;
            SELECT coalesce(jsonb_agg(jsonb_build_object('grant_id', id, 'value', value::jsonb)), '[]'::jsonb) INTO prior
            FROM public.entitlement_grants WHERE org_id = p_org AND perk = p_perk AND revoked IS NULL;
            UPDATE public.entitlement_grants SET revoked = extract(epoch FROM clock_timestamp()), revoked_by = 'admin:' || p_actor
            WHERE org_id = p_org AND perk = p_perk AND revoked IS NULL;
            IF p_value IS NOT NULL AND p_value <> 'null'::jsonb THEN
                gid := 'eg-' || p_request_id::text;
                INSERT INTO public.entitlement_grants (id, org_id, perk, value, expires, granted_by, reason, created)
                VALUES (gid, p_org, p_perk, p_value::text,
                        CASE WHEN p_expires IS NULL THEN NULL ELSE extract(epoch FROM p_expires) END,
                        'admin:' || p_actor, p_reason, extract(epoch FROM clock_timestamp()));
            END IF;
            result := jsonb_build_object('ok', true, 'org_id', p_org, 'perk', p_perk, 'grant_id', gid, 'value', p_value);
            PERFORM admin_contract._audit('set_entitlement_grant', p_actor, p_org,
                                          jsonb_build_object('perk', p_perk, 'value', p_value, 'expires', p_expires), prior, result, p_reason, p_request_id);
            RETURN result;
        END $$;

CREATE OR REPLACE FUNCTION admin_contract.set_spend_cap(p_org text, p_batteries numeric, p_actor text, p_reason text, p_request_id uuid)
        RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public AS $$
        DECLARE prior jsonb; result jsonb;
        BEGIN
            PERFORM admin_contract._require(p_actor, p_reason, p_request_id);
            result := admin_contract._replay('set_spend_cap', p_request_id);
            IF result IS NOT NULL THEN RETURN result; END IF;
            IF NOT EXISTS (SELECT 1 FROM public.orgs WHERE id = p_org) THEN
                RAISE EXCEPTION 'admin_contract: no org %', p_org USING ERRCODE = 'P0002';
            END IF;
            IF p_batteries IS NOT NULL AND (p_batteries <= 0 OR p_batteries > 1000000) THEN
                RAISE EXCEPTION 'admin_contract: a spend cap is between 0 and 1,000,000 batteries a month (or null to remove it)' USING ERRCODE = '22023';
            END IF;
            SELECT jsonb_build_object('batteries', monthly_cap::numeric / 1000000) INTO prior
            FROM public.battery_budgets WHERE org_id = p_org AND user_id = '';
            IF p_batteries IS NULL THEN
                DELETE FROM public.battery_budgets WHERE org_id = p_org AND user_id = '';
            ELSE
                INSERT INTO public.battery_budgets (org_id, user_id, monthly_cap, updated)
                VALUES (p_org, '', round(p_batteries * 1000000), extract(epoch FROM clock_timestamp()))
                ON CONFLICT (org_id, user_id) DO UPDATE SET monthly_cap = excluded.monthly_cap, updated = excluded.updated;
            END IF;
            result := jsonb_build_object('ok', true, 'org_id', p_org, 'spend_cap', p_batteries);
            PERFORM admin_contract._audit('set_spend_cap', p_actor, p_org, jsonb_build_object('batteries', p_batteries), prior, result, p_reason, p_request_id);
            RETURN result;
        END $$;

CREATE OR REPLACE FUNCTION admin_contract.set_access_mode(p_mode text, p_actor text, p_reason text, p_request_id uuid)
        RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public AS $$
        DECLARE prior jsonb; result jsonb;
        BEGIN
            PERFORM admin_contract._require(p_actor, p_reason, p_request_id);
            result := admin_contract._replay('set_access_mode', p_request_id);
            IF result IS NOT NULL THEN RETURN result; END IF;
            IF p_mode NOT IN ('open', 'invite_only', 'approval_required') THEN
                RAISE EXCEPTION 'admin_contract: access mode must be open, invite_only or approval_required' USING ERRCODE = '22023';
            END IF;
            SELECT jsonb_build_object('access_mode', value) INTO prior FROM public.platform_settings WHERE key = 'access_mode';
            INSERT INTO public.platform_settings (key, value, updated, updated_by)
            VALUES ('access_mode', p_mode, extract(epoch FROM clock_timestamp()), 'admin:' || p_actor)
            ON CONFLICT (key) DO UPDATE SET value = excluded.value, updated = excluded.updated, updated_by = excluded.updated_by;
            result := jsonb_build_object('ok', true, 'access_mode', p_mode);
            PERFORM admin_contract._audit('set_access_mode', p_actor, 'platform', jsonb_build_object('access_mode', p_mode), prior, result, p_reason, p_request_id);
            RETURN result;
        END $$;

CREATE OR REPLACE FUNCTION admin_contract.create_invite(p_email text, p_days integer, p_actor text, p_reason text, p_request_id uuid)
        RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public AS $$
        DECLARE result jsonb; e text := lower(trim(p_email)); iid text;
        BEGIN
            PERFORM admin_contract._require(p_actor, p_reason, p_request_id);
            result := admin_contract._replay('create_invite', p_request_id);
            IF result IS NOT NULL THEN RETURN result; END IF;
            IF e !~ '^[^@[:space:]]+@[^@[:space:]]+[.][^@[:space:]]+$' OR length(e) > 254 THEN
                RAISE EXCEPTION 'admin_contract: not an email address' USING ERRCODE = '22023';
            END IF;
            IF p_days IS NULL OR p_days < 1 OR p_days > 90 THEN
                RAISE EXCEPTION 'admin_contract: an invite lasts 1 to 90 days' USING ERRCODE = '22023';
            END IF;
            iid := 'inv-' || p_request_id::text;
            INSERT INTO public.invites (id, email, created_by, created, expires)
            VALUES (iid, e, 'admin:' || p_actor, extract(epoch FROM clock_timestamp()), extract(epoch FROM clock_timestamp()) + p_days * 86400);
            result := jsonb_build_object('ok', true, 'invite_id', iid, 'email', e);
            PERFORM admin_contract._audit('create_invite', p_actor, e, jsonb_build_object('email', e, 'days', p_days), NULL, result, p_reason, p_request_id);
            RETURN result;
        END $$;

CREATE OR REPLACE FUNCTION admin_contract.decide_pending(p_user text, p_approve boolean, p_actor text, p_reason text, p_request_id uuid)
        RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public AS $$
        DECLARE prior jsonb; result jsonb; next_status text;
        BEGIN
            PERFORM admin_contract._require(p_actor, p_reason, p_request_id);
            result := admin_contract._replay('decide_pending', p_request_id);
            IF result IS NOT NULL THEN RETURN result; END IF;
            prior := admin_contract._status(p_user);
            IF prior ->> 'status' <> 'pending' THEN
                RAISE EXCEPTION 'admin_contract: user % is not pending (it is %)', p_user, prior ->> 'status' USING ERRCODE = '55000';
            END IF;
            next_status := CASE WHEN p_approve THEN 'active' ELSE 'suspended' END;
            PERFORM admin_contract._write_status(p_user, next_status,
                CASE WHEN p_approve THEN p_reason ELSE 'access request declined: ' || p_reason END, 'admin:' || p_actor, NULL);
            result := jsonb_build_object('ok', true, 'user_id', p_user, 'status', next_status, 'approved', p_approve);
            PERFORM admin_contract._audit('decide_pending', p_actor, p_user, jsonb_build_object('approve', p_approve), prior, result, p_reason, p_request_id);
            RETURN result;
        END $$;

CREATE OR REPLACE FUNCTION admin_contract.request_account_deletion(p_user text, p_grace_days integer, p_actor text, p_reason text, p_request_id uuid)
        RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public AS $$
        DECLARE prior jsonb; result jsonb; purge double precision;
        BEGIN
            PERFORM admin_contract._require(p_actor, p_reason, p_request_id);
            result := admin_contract._replay('request_account_deletion', p_request_id);
            IF result IS NOT NULL THEN RETURN result; END IF;
            IF NOT EXISTS (SELECT 1 FROM public.users WHERE id = p_user) THEN
                RAISE EXCEPTION 'admin_contract: no user %', p_user USING ERRCODE = 'P0002';
            END IF;
            IF p_grace_days IS NULL OR p_grace_days < 0 OR p_grace_days > 365 THEN
                RAISE EXCEPTION 'admin_contract: a grace period is 0 to 365 days' USING ERRCODE = '22023';
            END IF;
            prior := admin_contract._status(p_user);
            purge := extract(epoch FROM clock_timestamp()) + p_grace_days * 86400;
            PERFORM admin_contract._write_status(p_user, 'deletion_scheduled', p_reason, 'admin:' || p_actor, purge);
            result := jsonb_build_object('ok', true, 'user_id', p_user, 'status', 'deletion_scheduled', 'purge_after', to_timestamp(purge));
            PERFORM admin_contract._audit('request_account_deletion', p_actor, p_user, jsonb_build_object('grace_days', p_grace_days), prior, result, p_reason, p_request_id);
            RETURN result;
        END $$;

CREATE OR REPLACE FUNCTION admin_contract.confirm_auth_deleted(p_user text, p_actor text, p_reason text, p_request_id uuid)
        RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public AS $$
        DECLARE result jsonb;
        BEGIN
            PERFORM admin_contract._require(p_actor, p_reason, p_request_id);
            result := admin_contract._replay('confirm_auth_deleted', p_request_id);
            IF result IS NOT NULL THEN RETURN result; END IF;
            UPDATE public.purged_accounts SET auth_deleted = extract(epoch FROM clock_timestamp()), auth_deleted_by = 'admin:' || p_actor
            WHERE user_id = p_user AND auth_deleted IS NULL;
            IF NOT FOUND THEN
                RAISE EXCEPTION 'admin_contract: % is not a purged account awaiting its Auth deletion', p_user USING ERRCODE = 'P0002';
            END IF;
            result := jsonb_build_object('ok', true, 'user_id', p_user);
            PERFORM admin_contract._audit('confirm_auth_deleted', p_actor, p_user, '{}'::jsonb, NULL, result, p_reason, p_request_id);
            RETURN result;
        END $$;

CREATE OR REPLACE FUNCTION admin_contract.force_sign_out(p_user text, p_actor text, p_reason text, p_request_id uuid)
        RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public AS $$
        DECLARE result jsonb; cutoff double precision := floor(extract(epoch FROM clock_timestamp()));
        BEGIN
            PERFORM admin_contract._require(p_actor, p_reason, p_request_id);
            result := admin_contract._replay('force_sign_out', p_request_id);
            IF result IS NOT NULL THEN RETURN result; END IF;
            UPDATE public.users SET tokens_valid_after = cutoff WHERE id = p_user;
            IF NOT FOUND THEN
                RAISE EXCEPTION 'admin_contract: no user %', p_user USING ERRCODE = 'P0002';
            END IF;
            result := jsonb_build_object('ok', true, 'user_id', p_user, 'signed_out_before', to_timestamp(cutoff));
            PERFORM admin_contract._audit('force_sign_out', p_actor, p_user, '{}'::jsonb, NULL, result, p_reason, p_request_id);
            RETURN result;
        END $$;

CREATE OR REPLACE FUNCTION admin_contract.recharge_now(p_org text, p_actor text, p_reason text, p_request_id uuid, p_approval uuid)
        RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public AS $$
        DECLARE
            result jsonb; v_plan text; v_anchor double precision; v_recharge double precision; v_cap double precision;
            v_start double precision; v_last double precision; v_level bigint; v_first boolean; v_removed bigint := 0;
            v_add bigint; v_meta jsonb; v_ts double precision;
        BEGIN
            PERFORM admin_contract._require(p_actor, p_reason, p_request_id);
            result := admin_contract._replay('recharge_now', p_request_id);
            IF result IS NOT NULL THEN RETURN result; END IF;
            IF NOT EXISTS (SELECT 1 FROM public.orgs WHERE id = p_org) THEN
                RAISE EXCEPTION 'admin_contract: no org %', p_org USING ERRCODE = 'P0002';
            END IF;
            PERFORM pg_advisory_xact_lock(hashtextextended('batteries:' || p_org, 0));
            SELECT plan, anchor INTO v_plan, v_anchor FROM public.org_plans WHERE org_id = p_org;
            IF v_plan IS NULL THEN
                SELECT key INTO v_plan FROM public.plan_catalog WHERE is_default = 1 LIMIT 1;
            END IF;
            SELECT e.recharge, e.rollover_cap INTO v_recharge, v_cap FROM admin_contract.effective_plans_v1 e WHERE e.plan = v_plan;
            IF v_recharge IS NULL THEN
                RAISE EXCEPTION 'admin_contract: the org''s plan % is not in the plan catalog', v_plan USING ERRCODE = '22023';
            END IF;
            v_ts := extract(epoch FROM clock_timestamp());
            v_start := round(v_ts::numeric, 3);
            SELECT max(start) INTO v_last FROM public.battery_periods WHERE org_id = p_org;
            IF v_last IS NOT NULL AND v_start <= v_last + 0.0005 THEN
                v_start := round((v_last + 0.001)::numeric, 3);
            END IF;
            v_first := v_last IS NULL;
            SELECT coalesce(sum(l.delta), 0) INTO v_level FROM public.battery_ledger l WHERE l.org_id = p_org;
            INSERT INTO public.org_plans (org_id, plan, anchor, assigned_by, updated)
            VALUES (p_org, v_plan, v_start, 'admin:' || p_actor, v_ts)
            ON CONFLICT (org_id) DO UPDATE SET anchor = excluded.anchor, assigned_by = excluded.assigned_by, updated = excluded.updated;
            INSERT INTO public.battery_periods (org_id, start, done) VALUES (p_org, v_start, v_ts);
            v_meta := jsonb_build_object('plan', v_plan, 'period_start', v_start, 'via', 'admin_contract', 'actor', p_actor,
                                         'request_id', p_request_id::text, 'note', left(p_reason, 200));
            IF NOT v_first AND v_level > round(v_cap * 1000000) THEN
                v_removed := v_level - round(v_cap * 1000000)::bigint;
                INSERT INTO public.battery_ledger (id, org_id, user_id, delta, reason, run_id, backend, stage, ts, meta)
                VALUES ('l-rnow-' || p_request_id::text || '-1', p_org, 'admin:' || p_actor, -v_removed, 'rollover_cap', NULL, NULL, NULL, v_ts,
                        (v_meta || jsonb_build_object('basis', 'recharged now by an admin: charge above the ' || v_cap::numeric::text
                                                      || '-battery rollover cap'))::text);
            END IF;
            v_add := round(v_recharge * 1000000)::bigint;
            INSERT INTO public.battery_ledger (id, org_id, user_id, delta, reason, run_id, backend, stage, ts, meta)
            VALUES ('l-rnow-' || p_request_id::text || '-2', p_org, 'admin:' || p_actor, v_add, 'recharge', NULL, NULL, NULL, v_ts, v_meta::text);
            result := jsonb_build_object('ok', true, 'org_id', p_org, 'plan', v_plan, 'period_start', to_timestamp(v_start),
                                         'recharge', v_add::numeric / 1000000, 'rollover_removed', v_removed::numeric / 1000000,
                                         'batteries', (v_add - v_removed)::numeric / 1000000,
                                         'balance', (v_level - v_removed + v_add)::numeric / 1000000);
            PERFORM admin_contract._audit('recharge_now', p_actor, p_org, jsonb_build_object('approval', p_approval),
                                          jsonb_build_object('balance', v_level::numeric / 1000000, 'plan', v_plan,
                                                             'period_anchor', CASE WHEN v_anchor IS NULL THEN NULL ELSE to_timestamp(v_anchor) END),
                                          result, p_reason, p_request_id);
            RETURN result;
        END $$;

CREATE OR REPLACE FUNCTION admin_contract.set_plan_recharge(p_plan text, p_recharge numeric, p_rollover_cap numeric,
            p_actor text, p_reason text, p_request_id uuid, p_approval uuid)
        RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public AS $$
        DECLARE prior jsonb; result jsonb; v_id text;
        BEGIN
            PERFORM admin_contract._require(p_actor, p_reason, p_request_id);
            result := admin_contract._replay('set_plan_recharge', p_request_id);
            IF result IS NOT NULL THEN RETURN result; END IF;
            IF p_approval IS NULL THEN
                RAISE EXCEPTION 'admin_contract: a plan recharge change needs a second admin''s approval (approval id)' USING ERRCODE = '22023';
            END IF;
            IF NOT EXISTS (SELECT 1 FROM public.plan_catalog WHERE key = p_plan) THEN
                RAISE EXCEPTION 'admin_contract: no plan %', p_plan USING ERRCODE = '22023';
            END IF;
            IF p_recharge IS NULL OR p_recharge < 0 OR p_recharge > 1000000 OR p_recharge <> round(p_recharge, 6) THEN
                RAISE EXCEPTION 'admin_contract: a monthly recharge is 0 to 1,000,000 batteries (at most 6 decimals)' USING ERRCODE = '22023';
            END IF;
            IF p_rollover_cap IS NULL OR p_rollover_cap < p_recharge OR p_rollover_cap > 10000000 OR p_rollover_cap <> round(p_rollover_cap, 6) THEN
                RAISE EXCEPTION 'admin_contract: a rollover cap is at least the monthly recharge and at most 10,000,000 batteries' USING ERRCODE = '22023';
            END IF;
            SELECT jsonb_build_object('recharge', e.recharge, 'rollover_cap', e.rollover_cap, 'overridden', e.overridden) INTO prior
            FROM admin_contract.effective_plans_v1 e WHERE e.plan = p_plan;
            v_id := 'po-' || p_request_id::text;
            INSERT INTO public.plan_overrides (id, plan, recharge, rollover_cap, set_by, set_at, reason, request_id, approval)
            VALUES (v_id, p_plan, p_recharge, p_rollover_cap, 'admin:' || p_actor, extract(epoch FROM clock_timestamp()), p_reason,
                    p_request_id::text, p_approval::text);
            result := jsonb_build_object('ok', true, 'plan', p_plan, 'override_id', v_id, 'recharge', p_recharge, 'rollover_cap', p_rollover_cap);
            PERFORM admin_contract._audit('set_plan_recharge', p_actor, 'plan:' || p_plan,
                                          jsonb_build_object('recharge', p_recharge, 'rollover_cap', p_rollover_cap, 'approval', p_approval),
                                          prior, result, p_reason, p_request_id);
            RETURN result;
        END $$;

REVOKE ALL ON SCHEMA admin_contract FROM PUBLIC;

REVOKE ALL ON ALL FUNCTIONS IN SCHEMA admin_contract FROM PUBLIC;

REVOKE ALL ON ALL TABLES IN SCHEMA public FROM qaulium_admin_contract;

REVOKE CREATE ON SCHEMA public FROM qaulium_admin_contract;

GRANT USAGE ON SCHEMA admin_contract TO qaulium_admin_contract;

GRANT SELECT ON ALL TABLES IN SCHEMA admin_contract TO qaulium_admin_contract;

GRANT EXECUTE ON FUNCTION admin_contract.contract_version() TO qaulium_admin_contract;

GRANT EXECUTE ON FUNCTION admin_contract.grant_plan(text, text, text, text, uuid) TO qaulium_admin_contract;

GRANT EXECUTE ON FUNCTION admin_contract.set_account_status(text, text, text, text, uuid) TO qaulium_admin_contract;

GRANT EXECUTE ON FUNCTION admin_contract.adjust_batteries(text, numeric, text, text, uuid) TO qaulium_admin_contract;

GRANT EXECUTE ON FUNCTION admin_contract.set_entitlement_grant(text, text, jsonb, timestamptz, text, text, uuid) TO qaulium_admin_contract;

GRANT EXECUTE ON FUNCTION admin_contract.set_spend_cap(text, numeric, text, text, uuid) TO qaulium_admin_contract;

GRANT EXECUTE ON FUNCTION admin_contract.set_access_mode(text, text, text, uuid) TO qaulium_admin_contract;

GRANT EXECUTE ON FUNCTION admin_contract.create_invite(text, integer, text, text, uuid) TO qaulium_admin_contract;

GRANT EXECUTE ON FUNCTION admin_contract.decide_pending(text, boolean, text, text, uuid) TO qaulium_admin_contract;

GRANT EXECUTE ON FUNCTION admin_contract.request_account_deletion(text, integer, text, text, uuid) TO qaulium_admin_contract;

GRANT EXECUTE ON FUNCTION admin_contract.confirm_auth_deleted(text, text, text, uuid) TO qaulium_admin_contract;

GRANT EXECUTE ON FUNCTION admin_contract.force_sign_out(text, text, text, uuid) TO qaulium_admin_contract;

GRANT EXECUTE ON FUNCTION admin_contract.recharge_now(text, text, text, uuid, uuid) TO qaulium_admin_contract;

GRANT EXECUTE ON FUNCTION admin_contract.set_plan_recharge(text, numeric, numeric, text, text, uuid, uuid) TO qaulium_admin_contract;

GRANT EXECUTE ON FUNCTION admin_contract._next_recharge(double precision) TO qaulium_admin_contract;

