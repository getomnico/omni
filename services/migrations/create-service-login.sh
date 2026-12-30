#!/usr/bin/env bash
# Gives Omni's services their own database login. It can read and write Omni's data but, unlike
# the login that runs the migrations, it can't change the schema and it isn't a superuser.
#
# Runs after the migrations, with DATABASE_URL set to the migrator's login. It does something
# when at least one of these is set:
#   DATABASE_SERVICE_PASSWORD  the password for the login
#   DATABASE_LOGIN_DIR         a directory shared with the services, where they read the login
#                              from. Without DATABASE_SERVICE_PASSWORD, the password is created
#                              here on the first run and kept.
# DATABASE_SERVICE_USERNAME defaults to the migrator's username followed by "_service".
set -euo pipefail

login_dir=${DATABASE_LOGIN_DIR:-}
password=${DATABASE_SERVICE_PASSWORD:-}
username=${DATABASE_SERVICE_USERNAME:-${DATABASE_USERNAME}_service}

if [[ -z "$login_dir" && -z "$password" ]]; then
    echo "WARNING: no separate database login is set up for the services, so they use the migrator's"
    exit 0
fi

if [[ "$username" == "$DATABASE_USERNAME" ]]; then
    echo "ERROR: DATABASE_SERVICE_USERNAME must differ from DATABASE_USERNAME" >&2
    exit 1
fi

password_is_ours=false
if [[ -z "$password" ]]; then
    password_is_ours=true
    if [[ -s "$login_dir/DATABASE_PASSWORD" && "$(cat "$login_dir/DATABASE_USERNAME")" == "$username" ]]; then
        password=$(cat "$login_dir/DATABASE_PASSWORD")
    else
        password=$(head -c 32 /dev/urandom | od -An -v -tx1 | tr -d ' \n')
    fi
fi
export SERVICE_LOGIN_PASSWORD=$password

owner_psql() {
    psql "$DATABASE_URL" -X -q -At -v ON_ERROR_STOP=1 -v username="$username" "$@"
}

service_psql() {
    PGHOST=$DATABASE_HOST PGPORT=$DATABASE_PORT PGDATABASE=$DATABASE_NAME \
        PGUSER=$username PGPASSWORD=$password \
        PGSSLMODE=$([ "${DATABASE_SSL:-false}" = "true" ] && echo require || echo prefer) \
        psql -X -q -At -v ON_ERROR_STOP=1 "$@"
}

write_login() {
    [[ -n "$login_dir" ]] || return 0
    (
        umask 077
        printf '%s' "$1" > "$login_dir/DATABASE_USERNAME.tmp"
        printf '%s' "$2" > "$login_dir/DATABASE_PASSWORD.tmp"
        mv "$login_dir/DATABASE_USERNAME.tmp" "$login_dir/DATABASE_USERNAME"
        mv "$login_dir/DATABASE_PASSWORD.tmp" "$login_dir/DATABASE_PASSWORD"
    )
}

privileged=$(owner_psql <<'SQL'
SELECT rolsuper OR rolcreaterole OR rolcreatedb OR rolbypassrls FROM pg_roles WHERE rolname = :'username';
SQL
)
if [[ "$privileged" == "t" ]]; then
    echo "ERROR: the database login \"$username\" already exists and has admin rights. Choose another DATABASE_SERVICE_USERNAME." >&2
    exit 1
fi

create_or_update_login() {
    owner_psql <<'SQL'
\getenv password SERVICE_LOGIN_PASSWORD
SELECT format('CREATE ROLE %I LOGIN', :'username')
WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = :'username')
\gexec
ALTER ROLE :"username" PASSWORD :'password';
SQL
}

if ! create_or_update_login; then
    if service_psql -c "SELECT 1" >/dev/null 2>&1; then
        echo "Using the existing database login \"$username\""
    elif [[ "$password_is_ours" == "true" ]]; then
        write_login "$DATABASE_USERNAME" "$DATABASE_PASSWORD"
        echo "WARNING: \"$DATABASE_USERNAME\" can't create other database logins, so the services use it too." >&2
        echo "WARNING: to give them their own, create a login, then set DATABASE_SERVICE_USERNAME and DATABASE_SERVICE_PASSWORD." >&2
        exit 0
    else
        echo "ERROR: \"$DATABASE_USERNAME\" can't create the database login \"$username\", and it doesn't exist with the given password." >&2
        echo "ERROR: create it as a database admin: CREATE ROLE \"$username\" LOGIN PASSWORD '...'" >&2
        exit 1
    fi
fi

# Everything the migrator's login owns is Omni's, including the enterprise schema. The default
# privileges cover what later migrations create.
owner_psql >/dev/null <<'SQL'
BEGIN;
SET LOCAL client_min_messages = warning;

-- MAINTAIN lets the indexer vacuum its queue table. It is new in Postgres 17.
SELECT 'SELECT, INSERT, UPDATE, DELETE'
    || CASE WHEN current_setting('server_version_num')::int >= 170000 THEN ', MAINTAIN' ELSE '' END
    AS table_rights
\gset

SELECT format('GRANT CONNECT, TEMPORARY ON DATABASE %I TO %I', current_database(), :'username')
\gexec
ALTER DEFAULT PRIVILEGES GRANT USAGE ON SCHEMAS TO :"username";
ALTER DEFAULT PRIVILEGES GRANT :table_rights ON TABLES TO :"username";
ALTER DEFAULT PRIVILEGES GRANT USAGE, SELECT ON SEQUENCES TO :"username";

GRANT USAGE ON SCHEMA public TO :"username";
SELECT format('GRANT USAGE ON SCHEMA %I TO %I', nspname, :'username')
FROM pg_namespace
WHERE nspowner = (SELECT oid FROM pg_roles WHERE rolname = current_user)
  AND nspname !~ '^pg_' AND nspname <> 'information_schema'
\gexec

SELECT format(
    'GRANT %s %I.%I TO %I',
    CASE c.relkind WHEN 'S' THEN 'USAGE, SELECT ON SEQUENCE' ELSE :'table_rights' || ' ON TABLE' END,
    n.nspname, c.relname, :'username')
FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
WHERE c.relkind IN ('r', 'p', 'v', 'm', 'S')
  AND c.relowner = (SELECT oid FROM pg_roles WHERE rolname = current_user)
  AND n.nspname !~ '^pg_' AND n.nspname <> 'information_schema'
\gexec

REVOKE INSERT, UPDATE, DELETE ON public._sqlx_migrations FROM :"username";
COMMIT;
SQL

service_psql -c "SELECT 1 FROM public._sqlx_migrations LIMIT 1" >/dev/null
write_login "$username" "$password"
echo "The services use the database login \"$username\""
