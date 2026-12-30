-- Starts a read of documents on behalf of a user. This is the only place that works out which
-- permission entries give a user access: public documents, their address, their email domain and
-- the groups they're in.
--
-- Call it first in a transaction. The settings last until the transaction ends, so they can't
-- carry over to the next request on the same connection.
--
-- Returns the condition that the caller must add to every query on documents:
--   * TRUE when Postgres itself now limits documents to what the user can read. The transaction
--     then runs as the "<login>_document_reader" role that restrict-document-reads.sh sets up.
--   * Otherwise the check itself. Its terms are spelled out, because the search index can only
--     estimate how many documents match when it sees them.
CREATE FUNCTION begin_document_read(user_email text) RETURNS text
LANGUAGE plpgsql
AS $$
DECLARE
    terms text;
    -- What follows the last @, or null without one.
    email_domain text := substring(user_email from '@([^@]+)$');
    reader text := current_user || '_document_reader';
    reader_oid oid;
BEGIN
    IF coalesce(user_email, '') = '' THEN
        RAISE EXCEPTION 'begin_document_read needs a user email';
    END IF;

    SELECT string_agg(
        format('%s:"%s"', field, replace(replace(value, '\', '\\'), '"', '\"')), ' OR ')
    INTO STRICT terms
    FROM (
        SELECT 'users' AS field, user_email AS value
        UNION ALL
        SELECT 'groups', email_domain WHERE email_domain IS NOT NULL
        UNION ALL
        SELECT DISTINCT 'groups', g.email
        FROM groups g
        JOIN group_memberships gm ON gm.group_id = g.id
        WHERE lower(gm.member_email) = lower(begin_document_read.user_email)
    ) readable;
    terms := 'public:true OR ' || terms;
    PERFORM set_config('omni.document_reader', terms, true);

    -- Holds back changes to the policy until this transaction ends. Otherwise the migrator could
    -- replace it after the check below, and the queries that follow would see every document.
    LOCK TABLE documents IN ACCESS SHARE MODE;
    SELECT r.oid INTO reader_oid
    FROM pg_roles r
    JOIN pg_policy p ON r.oid = ANY (p.polroles)
    JOIN pg_class c ON c.oid = p.polrelid
    WHERE r.rolname = reader
      AND NOT r.rolsuper
      AND NOT r.rolbypassrls
      AND p.polrelid = 'documents'::regclass
      AND p.polname = 'readable_by_user'
      AND NOT p.polpermissive
      AND c.relrowsecurity;
    IF reader_oid IS NULL THEN
        RETURN 'permissions @@@ ' || quote_literal(terms);
    END IF;

    PERFORM set_config('role', reader, true);
    RETURN 'TRUE';
END;
$$;
