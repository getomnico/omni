#!/usr/bin/env bash
# Makes Postgres itself check who can read a document. It creates a role that sees only the
# documents of the user set by begin_document_read(). The services switch to that role for each
# read they make for a user. The role has no password and nobody can log in with it.
#
# Runs after create-service-login.sh, with DATABASE_URL set to the migrator's login. If the role
# can't be created, the services add the same check to their queries instead.
set -euo pipefail

login_dir=${DATABASE_LOGIN_DIR:-}
if [[ -n "$login_dir" ]]; then
    services=$(cat "$login_dir/DATABASE_USERNAME")
elif [[ -n "${DATABASE_SERVICE_PASSWORD:-}" ]]; then
    services=${DATABASE_SERVICE_USERNAME:-${DATABASE_USERNAME}_service}
else
    services=$DATABASE_USERNAME
fi
reader="${services}_document_reader"

fall_back() {
    echo "WARNING: $1, so Postgres doesn't check document access itself. The services still check it in their queries." >&2
    exit 0
}

# Postgres silently shortens longer names, which could end up as the name of another role.
(( $(printf '%s' "$reader" | wc -c) <= 63 )) || fall_back "the login name \"$services\" is too long to add \"_document_reader\""

owner_psql() {
    psql "$DATABASE_URL" -X -q -At -v ON_ERROR_STOP=1 -v services="$services" -v reader="$reader" "$@"
}

# Other logins that inherit from the role would be limited too, and see no documents at all.
unsuitable=$(owner_psql <<'SQL'
SELECT rolsuper OR rolbypassrls OR rolcanlogin OR EXISTS (
    SELECT 1 FROM pg_auth_members m
    WHERE m.roleid = r.oid AND m.inherit_option AND m.member <> to_regrole(quote_ident(:'services')))
FROM pg_roles r WHERE rolname = :'reader';
SQL
)
[[ "$unsuitable" != "t" ]] || fall_back "the database role \"$reader\" already exists and is used for something else"

# The services must not inherit from the role, or its policy would apply to them all the time.
set_up_role() {
    owner_psql <<'SQL'
BEGIN;
SELECT format('CREATE ROLE %I NOLOGIN', :'reader')
WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = :'reader')
\gexec
SELECT format('GRANT %I TO %I WITH INHERIT FALSE, SET TRUE', :'reader', :'services')
WHERE NOT EXISTS (
    SELECT 1 FROM pg_auth_members
    WHERE roleid = to_regrole(quote_ident(:'reader')) AND member = to_regrole(quote_ident(:'services'))
      AND set_option AND NOT inherit_option)
\gexec
COMMIT;
SQL
}
set_up_role || fall_back "\"$DATABASE_USERNAME\" can't set up the database role \"$reader\""

# Every other login keeps full access through the first policy. The second one limits only the
# reader role. Both are created only when missing, because creating a policy locks the table.
owner_psql >/dev/null <<'SQL'
BEGIN;
GRANT USAGE ON SCHEMA public TO :"reader";
GRANT SELECT ON documents, sources, embeddings TO :"reader";

SELECT 'CREATE POLICY open_to_other_logins ON documents USING (true) WITH CHECK (true)'
WHERE NOT EXISTS (
    SELECT 1 FROM pg_policy WHERE polrelid = 'documents'::regclass AND polname = 'open_to_other_logins')
\gexec
SELECT count(*) = 0 AS missing FROM pg_policy
WHERE polrelid = 'documents'::regclass AND polname = 'readable_by_user'
  AND polroles = ARRAY[to_regrole(quote_ident(:'reader'))::oid]
\gset
\if :missing
DROP POLICY IF EXISTS readable_by_user ON documents;
CREATE POLICY readable_by_user ON documents AS RESTRICTIVE FOR SELECT TO :"reader"
    USING (permissions @@@ current_setting('omni.document_reader'));
\endif
SELECT 'ALTER TABLE documents ENABLE ROW LEVEL SECURITY'
WHERE NOT (SELECT relrowsecurity FROM pg_class WHERE oid = 'documents'::regclass)
\gexec
COMMIT;
SQL
echo "Postgres checks document access through the role \"$reader\""
