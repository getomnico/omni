#!/usr/bin/env bash
# Tests the database login that the migrator creates for Omni's services, against a throwaway
# ParadeDB.
#
# Usage: service-login-test.sh <migrator-image> [older-migrator-image]
# With an older image, also checks an upgrade from a database that it created.
set -euo pipefail

IMAGE=${1:?migrator image required}
OLD_IMAGE=${2:-}
RUN_ID="service-login-test-$$"
DB="$RUN_ID-db"
VOLUME="$RUN_ID-login"

cleanup() {
    docker rm -f -v "$DB" >/dev/null 2>&1 || true
    docker volume rm "$VOLUME" >/dev/null 2>&1 || true
    docker network rm "$RUN_ID" >/dev/null 2>&1 || true
}
trap cleanup EXIT

fail() {
    echo "FAIL: $*" >&2
    exit 1
}

# sql <user> <password> <database> <statement>
sql() {
    docker exec -e PGPASSWORD="$2" "$DB" psql -h 127.0.0.1 -U "$1" -d "$3" -X -q -At -v ON_ERROR_STOP=1 -c "$4"
}
admin() { sql omni admin-password "$1" "$2"; }

# migrate <image> <database> <user> <password> [docker args...]
migrate() {
    local image=$1 database=$2 user=$3 password=$4
    shift 4
    docker run --rm --network "$RUN_ID" -e DATABASE_HOST="$DB" -e DATABASE_PORT=5432 \
        -e DATABASE_NAME="$database" -e DATABASE_USERNAME="$user" -e DATABASE_PASSWORD="$password" \
        "$@" "$image" 2>&1
}

saved() { docker run --rm -v "$VOLUME:/login:ro" --entrypoint cat "$IMAGE" "/login/$1"; }
LOGIN_DIR=(-e DATABASE_LOGIN_DIR=/login -v "$VOLUME:/login")

refused() {
    local why=$1
    shift
    if output=$(sql "$@" 2>&1); then fail "$why was allowed"; fi
    grep -q -i -E 'permission denied|must be owner|must be superuser' <<<"$output" || fail "$why: $output"
}

check_login() {
    local database=$1 user=$2 password=$3
    [[ "$(sql "$user" "$password" "$database" "SELECT rolsuper OR rolcreaterole OR rolcreatedb OR rolreplication OR rolbypassrls FROM pg_roles WHERE rolname = current_user")" == "f" ]] \
        || fail "$database: the login has admin rights"
    missing=$(sql "$user" "$password" "$database" "
        SELECT string_agg(c.oid::regclass::text, ', ')
        FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
        WHERE n.nspname IN ('public', 'enterprise') AND c.relkind IN ('r', 'p')
          AND c.relname NOT IN ('_sqlx_migrations', 'spatial_ref_sys')
          AND NOT (has_table_privilege(c.oid, 'SELECT') AND has_table_privilege(c.oid, 'INSERT')
               AND has_table_privilege(c.oid, 'UPDATE') AND has_table_privilege(c.oid, 'DELETE'))")
    [[ -z "$missing" ]] || fail "$database: no full access to $missing"
    vacuum=$(sql "$user" "$password" "$database" "VACUUM ANALYZE connector_events_queue" 2>&1)
    [[ -z "$vacuum" ]] || fail "$database: $vacuum"

    refused "creating a table" "$user" "$password" "$database" "CREATE TABLE public.t (id int)"
    refused "dropping a table" "$user" "$password" "$database" "DROP TABLE users CASCADE"
    refused "changing a table" "$user" "$password" "$database" "ALTER TABLE users ADD COLUMN x int"
    refused "running a server command" "$user" "$password" "$database" "COPY users TO PROGRAM 'cat'"
    refused "reading a server file" "$user" "$password" "$database" "SELECT pg_read_file('/etc/passwd')"
    refused "changing the migration history" "$user" "$password" "$database" "DELETE FROM _sqlx_migrations"
    refused "creating a login" "$user" "$password" "$database" "CREATE ROLE other LOGIN"
}

docker network create "$RUN_ID" >/dev/null
docker volume create "$VOLUME" >/dev/null
docker run -d --name "$DB" --network "$RUN_ID" -e POSTGRES_USER=omni -e POSTGRES_PASSWORD=admin-password \
    -e POSTGRES_DB=omni "${PARADEDB_IMAGE:-paradedb/paradedb:0.24.0-pg17}" >/dev/null
# The image's init server only listens on the Unix socket, so TCP waits for the real one.
for _ in $(seq 60); do
    admin omni "SELECT 1" >/dev/null 2>&1 && break
    sleep 2
done
admin omni "SELECT 1" >/dev/null || fail "ParadeDB did not become ready"

echo "== Fresh install: the password is created and saved"
migrate "$IMAGE" omni omni admin-password "${LOGIN_DIR[@]}" >/dev/null
[[ "$(saved DATABASE_USERNAME)" == "omni_service" ]] || fail "wrong username saved"
password=$(saved DATABASE_PASSWORD)
check_login omni omni_service "$password"

echo "== Second run keeps the password, and covers a schema and tables created in between"
admin omni "CREATE SCHEMA enterprise; CREATE TABLE enterprise.settings (id int); CREATE TABLE added_later (id bigserial)"
check_login omni omni_service "$password"
sql omni_service "$password" omni "INSERT INTO added_later DEFAULT VALUES"
migrate "$IMAGE" omni omni admin-password "${LOGIN_DIR[@]}" >/dev/null
[[ "$(saved DATABASE_PASSWORD)" == "$password" ]] || fail "the password changed"
check_login omni omni_service "$password"

echo "== A login from the settings"
migrate "$IMAGE" omni omni admin-password -e DATABASE_SERVICE_USERNAME="My app" -e DATABASE_SERVICE_PASSWORD="it's:a/pass word" >/dev/null
check_login omni "My app" "it's:a/pass word"

echo "== Nothing set: no login is created"
before=$(admin omni "SELECT count(*) FROM pg_roles WHERE rolcanlogin")
output=$(migrate "$IMAGE" omni omni admin-password) || fail "$output"
grep -q "WARNING: no separate database login" <<<"$output" || fail "no warning: $output"
[[ "$(admin omni "SELECT count(*) FROM pg_roles WHERE rolcanlogin")" == "$before" ]] || fail "a login was created"

echo "== An existing admin login is refused"
admin omni "CREATE ROLE boss SUPERUSER LOGIN PASSWORD 'boss-password'"
if migrate "$IMAGE" omni omni admin-password -e DATABASE_SERVICE_USERNAME=boss -e DATABASE_SERVICE_PASSWORD=x >/dev/null; then
    fail "an admin login was accepted"
fi
[[ "$(sql boss boss-password omni "SELECT 1")" == "1" ]] || fail "the admin login's password changed"

echo "== A migrator login that can't create others"
admin omni "CREATE ROLE limited LOGIN PASSWORD 'limited-password'"
admin omni "CREATE DATABASE limited OWNER limited"
admin limited "CREATE EXTENSION IF NOT EXISTS vector; CREATE EXTENSION IF NOT EXISTS pg_search; CREATE EXTENSION IF NOT EXISTS pg_trgm; GRANT CREATE ON SCHEMA public TO limited"
output=$(migrate "$IMAGE" limited limited limited-password "${LOGIN_DIR[@]}") || fail "$output"
grep -q "can't create other database logins" <<<"$output" || fail "no warning: $output"
[[ "$(saved DATABASE_USERNAME)/$(saved DATABASE_PASSWORD)" == "limited/limited-password" ]] || fail "the services got no working login"
if migrate "$IMAGE" limited limited limited-password -e DATABASE_SERVICE_PASSWORD=new-password >/dev/null; then
    fail "a login that doesn't exist was accepted"
fi
admin omni "CREATE ROLE limited_service LOGIN PASSWORD 'new-password'"
output=$(migrate "$IMAGE" limited limited limited-password -e DATABASE_SERVICE_PASSWORD=new-password "${LOGIN_DIR[@]}") || fail "$output"
[[ "$(saved DATABASE_USERNAME)/$(saved DATABASE_PASSWORD)" == "limited_service/new-password" ]] || fail "the admin's login was not saved"
check_login limited limited_service new-password

if [[ -n "$OLD_IMAGE" ]]; then
    echo "== Upgrade from $OLD_IMAGE"
    admin omni "CREATE DATABASE old"
    migrate "$OLD_IMAGE" old omni admin-password >/dev/null
    admin old "INSERT INTO users (id, email, password_hash) VALUES ('01JGF7V3E0Y2R1X8P5Q7W9T4N6', 'a@example.com', 'x')"
    migrate "$IMAGE" old omni admin-password "${LOGIN_DIR[@]}" >/dev/null
    check_login old omni_service "$(saved DATABASE_PASSWORD)"
    [[ "$(sql omni_service "$(saved DATABASE_PASSWORD)" old "SELECT email FROM users")" == "a@example.com" ]] || fail "existing rows can't be read"
    echo "== Rollback to $OLD_IMAGE"
    migrate "$OLD_IMAGE" old omni admin-password >/dev/null || echo "note: the older migrator refuses newer migrations"
fi

echo "PASS"
