#!/usr/bin/env bash
# Tests that Postgres limits the documents each person can read, against a throwaway ParadeDB,
# and that the services still check access where the reader role can't be set up.
#
# Usage: document-reads-test.sh <migrator-image> [older-migrator-image]
# With an older image, also checks an upgrade from a database that it created, and going back.
set -euo pipefail

IMAGE=${1:?migrator image required}
OLD_IMAGE=${2:-}
RUN_ID="document-reads-test-$$"
DB="$RUN_ID-db"

cleanup() {
    docker rm -f -v "$DB" >/dev/null 2>&1 || true
    docker network rm "$RUN_ID" >/dev/null 2>&1 || true
}
trap cleanup EXIT

fail() {
    echo "FAIL: $*" >&2
    exit 1
}

# sql <user> <password> <database> <statements>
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
SERVICE=(-e DATABASE_SERVICE_PASSWORD=service-password)

add_documents() {
    admin "$1" "
        INSERT INTO users (id, email, password_hash) VALUES ('01JGF7V3E0Y2R1X8P5Q7W9T4N6', 'admin@example.com', 'x');
        INSERT INTO sources (id, name, source_type, config, created_by)
        VALUES ('01JGF7V3E0Y2R1X8P5Q7W9T4N7', 'Drive', 'google_drive', '{}', '01JGF7V3E0Y2R1X8P5Q7W9T4N6');
        INSERT INTO groups (id, source_id, email) VALUES ('G', '01JGF7V3E0Y2R1X8P5Q7W9T4N7', 'team@example.com');
        INSERT INTO group_memberships (id, group_id, member_email) VALUES ('M', 'G', 'Ann@example.com');
        INSERT INTO documents (id, source_id, external_id, title, permissions)
        SELECT title, '01JGF7V3E0Y2R1X8P5Q7W9T4N7', title, title, permissions::jsonb FROM (VALUES
            ('ann', '{\"public\": false, \"users\": [\"ann@example.com\"], \"groups\": []}'),
            ('bob', '{\"public\": false, \"users\": [\"bob@other.com\"], \"groups\": []}'),
            ('domain', '{\"public\": false, \"users\": [], \"groups\": [\"example.com\"]}'),
            ('public', '{\"public\": true, \"users\": [], \"groups\": []}'),
            ('team', '{\"public\": false, \"users\": [], \"groups\": [\"team@example.com\"]}')
        ) d (title, permissions)"
}

# read_as <login> <password> <database> <email>: what the person sees, with the condition that the
# services add and without it.
read_as() {
    docker exec -i -e PGPASSWORD="$2" "$DB" psql -h 127.0.0.1 -U "$1" -d "$3" -X -q -At -v ON_ERROR_STOP=1 -v email="$4" 2>&1 <<'SQL'
BEGIN;
SELECT begin_document_read(:'email') AS condition \gset
SELECT 'filtered:' || coalesce(string_agg(title, ',' ORDER BY title), '') FROM documents WHERE :condition;
SELECT 'unfiltered:' || coalesce(string_agg(title, ',' ORDER BY title), '') FROM documents;
COMMIT;
SELECT 'afterwards:' || count(*) FROM documents;
SQL
}

# check_reads <postgres|queries> <login> <password> <database>
check_reads() {
    local checked_by=$1 email readable output
    shift
    while read -r email readable; do
        output=$(read_as "$@" "$email") || fail "$email: $output"
        grep -qx "filtered:$readable" <<<"$output" || fail "$* $email: $output"
        if [[ "$checked_by" == postgres ]]; then
            grep -qx "unfiltered:$readable" <<<"$output" || fail "Postgres shows too much. $* $email: $output"
        else
            grep -qx "unfiltered:ann,bob,domain,public,team" <<<"$output" || fail "$* $email: $output"
        fi
        grep -qx "afterwards:5" <<<"$output" || fail "the login stays limited. $* $email: $output"
    done <<'PEOPLE'
ann@example.com ann,domain,public,team
bob@other.com bob,public
carol@example.com domain,public
stranger@nowhere.test public
ann@example.com@nowhere.test public
ann@nowhere.test@example.com domain,public
example.com public
PEOPLE
}

docker network create "$RUN_ID" >/dev/null
docker run -d --name "$DB" --network "$RUN_ID" -e POSTGRES_USER=omni -e POSTGRES_PASSWORD=admin-password \
    -e POSTGRES_DB=omni "${PARADEDB_IMAGE:-paradedb/paradedb:0.24.0-pg17}" >/dev/null
# The image's init server only listens on the Unix socket, so TCP waits for the real one.
for _ in $(seq 50); do
    admin omni "SELECT 1" >/dev/null 2>&1 && break
    sleep 2
done
admin omni "SELECT 1" >/dev/null || fail "ParadeDB did not become ready"

echo "== Fresh install"
migrate "$IMAGE" omni omni admin-password "${SERVICE[@]}" >/dev/null
add_documents omni
check_reads postgres omni_service service-password omni
[[ "$(admin omni "SELECT rolcanlogin OR rolsuper OR rolbypassrls FROM pg_roles WHERE rolname = 'omni_service_document_reader'")" == f ]] \
    || fail "the reader role has too many rights"

echo "== Running the migrator again changes nothing"
policies="SELECT array_agg(p.*::text || p.oid ORDER BY polname) FROM pg_policy p"
before=$(admin omni "$policies")
migrate "$IMAGE" omni omni admin-password "${SERVICE[@]}" >/dev/null
[[ "$(admin omni "$policies")" == "$before" ]] || fail "the policies were created again"
check_reads postgres omni_service service-password omni

echo "== The services check in their queries when part of the setup is missing"
for change in "DROP POLICY readable_by_user ON documents" "ALTER TABLE documents DISABLE ROW LEVEL SECURITY"; do
    admin omni "$change"
    check_reads queries omni_service service-password omni
    migrate "$IMAGE" omni omni admin-password "${SERVICE[@]}" >/dev/null
    check_reads postgres omni_service service-password omni
done

echo "== Other logins still see every document"
admin omni "CREATE ROLE reports LOGIN PASSWORD 'reports-password'; GRANT SELECT ON documents TO reports"
[[ "$(sql reports reports-password omni "SELECT count(*) FROM documents")" == 5 ]] || fail "another login is limited"
[[ "$(admin omni "SELECT count(*) FROM documents")" == 5 ]] || fail "the admin login is limited"

echo "== Another login for the services, during a read"
sql omni_service service-password omni "BEGIN; SELECT begin_document_read('bob@other.com'); SELECT pg_sleep(15);
    SELECT 'during:' || string_agg(title, ',' ORDER BY title) FROM documents; COMMIT" >"/tmp/$RUN_ID" 2>&1 &
reading=$!
sleep 1
migrate "$IMAGE" omni omni admin-password -e DATABASE_SERVICE_USERNAME="My app" -e DATABASE_SERVICE_PASSWORD="it's:a/pass word" >/dev/null
check_reads postgres "My app" "it's:a/pass word" omni
wait "$reading" || fail "$(cat "/tmp/$RUN_ID")"
grep -qx "during:bob,public" "/tmp/$RUN_ID" || fail "the login change exposed documents: $(cat "/tmp/$RUN_ID")"
rm "/tmp/$RUN_ID"
# The services that still use the previous login check in their queries until they restart.
check_reads queries omni_service service-password omni

echo "== The services use the migrator's login"
migrate "$IMAGE" omni omni admin-password >/dev/null
check_reads postgres omni admin-password omni

echo "== A login name that's too long for a reader role"
long=$(printf 'n%.0s' $(seq 50))
output=$(migrate "$IMAGE" omni omni admin-password -e DATABASE_SERVICE_USERNAME="$long" -e DATABASE_SERVICE_PASSWORD=x) || fail "$output"
grep -q "too long" <<<"$output" || fail "no warning: $output"
check_reads queries "$long" x omni

echo "== A role that's used for something else isn't touched"
admin omni "CREATE ROLE other LOGIN PASSWORD 'other-password'; CREATE ROLE other_document_reader"
for change in "ALTER ROLE other_document_reader BYPASSRLS" \
    "ALTER ROLE other_document_reader NOBYPASSRLS LOGIN" \
    "ALTER ROLE other_document_reader NOLOGIN; GRANT other_document_reader TO reports"; do
    admin omni "$change"
    output=$(migrate "$IMAGE" omni omni admin-password -e DATABASE_SERVICE_USERNAME=other -e DATABASE_SERVICE_PASSWORD=other-password) || fail "$output"
    grep -q "used for something else" <<<"$output" || fail "no warning: $output"
    check_reads queries other other-password omni
    [[ "$(sql reports reports-password omni "SELECT count(*) FROM documents")" == 5 ]] || fail "another login is limited"
done

echo "== A role that later gets the right to skip the checks isn't used"
migrate "$IMAGE" omni omni admin-password "${SERVICE[@]}" >/dev/null
admin omni "ALTER ROLE omni_service_document_reader BYPASSRLS"
check_reads queries omni_service service-password omni
admin omni "ALTER ROLE omni_service_document_reader NOBYPASSRLS"
check_reads postgres omni_service service-password omni

echo "== A migrator login that can't create roles"
admin omni "CREATE ROLE limited LOGIN PASSWORD 'limited-password'"
admin omni "CREATE DATABASE limited OWNER limited"
admin limited "CREATE EXTENSION IF NOT EXISTS vector; CREATE EXTENSION IF NOT EXISTS pg_search; CREATE EXTENSION IF NOT EXISTS pg_trgm; GRANT CREATE ON SCHEMA public TO limited"
output=$(migrate "$IMAGE" limited limited limited-password) || fail "$output"
grep -q "doesn't check document access itself" <<<"$output" || fail "no warning: $output"
add_documents limited
check_reads queries limited limited-password limited

echo "== The same, after an admin created the role"
admin omni "CREATE ROLE limited_document_reader NOLOGIN; GRANT limited_document_reader TO limited WITH INHERIT FALSE, SET TRUE"
output=$(migrate "$IMAGE" limited limited limited-password) || fail "$output"
check_reads postgres limited limited-password limited

echo "== A backup restored on a server without the roles"
migrate "$IMAGE" omni omni admin-password "${SERVICE[@]}" >/dev/null
docker exec -e PGPASSWORD=admin-password "$DB" pg_dump -h 127.0.0.1 -U omni -d omni -Fc -f /tmp/backup
admin omni "CREATE DATABASE restored"
admin restored "CREATE EXTENSION IF NOT EXISTS vector; CREATE EXTENSION IF NOT EXISTS pg_search; CREATE EXTENSION IF NOT EXISTS pg_trgm"
# A server of its own would lack the role. Renaming it here has the same effect on the restore.
admin omni "ALTER ROLE omni_service_document_reader RENAME TO hidden_document_reader"
docker exec -e PGPASSWORD=admin-password "$DB" pg_restore -h 127.0.0.1 -U omni -d restored /tmp/backup >/dev/null 2>&1 || true
# pg_restore skips all grants on a table when one of its roles is missing.
if output=$(read_as omni_service service-password restored ann@example.com); then
    fail "documents can be read before the migrator ran: $output"
fi
admin omni "ALTER ROLE hidden_document_reader RENAME TO omni_service_document_reader"
migrate "$IMAGE" restored omni admin-password "${SERVICE[@]}" >/dev/null
check_reads postgres omni_service service-password restored

if [[ -n "$OLD_IMAGE" ]]; then
    echo "== Upgrade from $OLD_IMAGE"
    admin omni "CREATE DATABASE old"
    migrate "$OLD_IMAGE" old omni admin-password >/dev/null
    add_documents old
    migrate "$IMAGE" old omni admin-password "${SERVICE[@]}" >/dev/null
    check_reads postgres omni_service service-password old

    echo "== The older version's queries keep working"
    for login in "omni admin-password" "omni_service service-password"; do
        [[ "$(sql $login old "SELECT string_agg(title, ',' ORDER BY title) FROM documents WHERE permissions @@@ 'public:true OR users:\"ann@example.com\" OR groups:\"example.com\"'")" == "ann,domain,public" ]] \
            || fail "the older version's query returns something else"
        sql $login old "UPDATE documents SET title = title; INSERT INTO documents (id, source_id, external_id, title) SELECT 'new', source_id, 'new', 'new' FROM documents LIMIT 1; DELETE FROM documents WHERE id = 'new'" >/dev/null
    done
fi

echo "PASS"
