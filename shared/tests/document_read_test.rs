use shared::db::{DocumentAccess, DocumentRead};
use shared::test_environment::TestEnvironment;
use sqlx::postgres::PgPoolOptions;
use sqlx::{PgPool, query, query_scalar};
use ulid::Ulid;

const SOURCE_ID: &str = "01JGF7V3E0Y2R1X8P5Q7W9T4N7";

async fn add_document(pool: &PgPool, name: &str, user: &str) {
    query(
        r#"INSERT INTO documents (id, source_id, external_id, title, permissions)
           VALUES ($1, $2, $3, $3, jsonb_build_object('public', false, 'users', jsonb_build_array($4::text), 'groups', '[]'::jsonb))"#,
    )
    .bind(Ulid::new().to_string())
    .bind(SOURCE_ID)
    .bind(name)
    .bind(user)
    .execute(pool)
    .await
    .unwrap();
}

async fn titles(read: &mut DocumentRead) -> Vec<String> {
    // No condition on purpose: Postgres has to do it.
    query_scalar("SELECT title FROM documents ORDER BY title")
        .fetch_all(read.connection())
        .await
        .unwrap()
}

/// A pool with one connection, so that every read reuses the previous one's.
async fn single_connection(env: &TestEnvironment) -> PgPool {
    PgPoolOptions::new()
        .max_connections(1)
        .connect(env.db_pool.database_url())
        .await
        .unwrap()
}

#[tokio::test]
async fn postgres_hides_other_peoples_documents_from_unfiltered_queries() {
    let env = TestEnvironment::new().await.unwrap();
    let pool = single_connection(&env).await;
    let people = [
        "ann@example.com",
        "joann@example.com",
        "o'brien@example.com",
        "\"we ird\"@example.com",
        "back\\slash@example.com",
        "a OR users:ann@evil.test",
        "müller@example.com",
        "*",
    ];
    for person in people {
        add_document(&pool, person, person).await;
    }

    for person in people {
        let mut read = DocumentRead::begin(&pool, DocumentAccess::User(person))
            .await
            .unwrap();
        assert!(read.enforced_by_postgres());
        assert_eq!(titles(&mut read).await, vec![person]);
        // Left without finish(), as after an error or a cancelled request.
        drop(read);

        let mut everything = DocumentRead::begin(&pool, DocumentAccess::Admin { user_id: None })
            .await
            .unwrap();
        assert_eq!(titles(&mut everything).await.len(), people.len());
        everything.finish().await.unwrap();
    }
}

#[tokio::test]
async fn the_reader_role_can_only_read_documents() {
    let env = TestEnvironment::new().await.unwrap();
    let pool = single_connection(&env).await;
    add_document(&pool, "private", "ann@example.com").await;

    for statement in [
        "UPDATE documents SET title = 'changed'",
        "DELETE FROM documents",
        "INSERT INTO documents (id, source_id, external_id, title) VALUES ('X', 'X', 'x', 'x')",
        "SELECT count(*) FROM users",
        "SELECT count(*) FROM content_blobs",
        "SELECT count(*) FROM service_credentials",
    ] {
        let mut read = DocumentRead::begin(&pool, DocumentAccess::User("ann@example.com"))
            .await
            .unwrap();
        let error = query(statement)
            .execute(read.connection())
            .await
            .expect_err(statement);
        assert!(
            error.to_string().contains("permission denied"),
            "{statement}: {error}"
        );
    }
}

#[tokio::test]
async fn reading_without_a_user_fails() {
    let env = TestEnvironment::new().await.unwrap();
    let pool = single_connection(&env).await;
    add_document(&pool, "private", "ann@example.com").await;

    assert!(
        DocumentRead::begin(&pool, DocumentAccess::User(""))
            .await
            .is_err()
    );
    // The role without a user, on a connection that had one before and one that didn't.
    for _ in 0..2 {
        let mut tx = pool.begin().await.unwrap();
        query("SET LOCAL ROLE omni_service_document_reader")
            .execute(&mut *tx)
            .await
            .unwrap();
        let read = query_scalar::<_, String>("SELECT title FROM documents")
            .fetch_all(&mut *tx)
            .await;
        assert!(read.is_err(), "{read:?}");
        drop(tx);

        let read = DocumentRead::begin(&pool, DocumentAccess::User("ann@example.com"))
            .await
            .unwrap();
        read.finish().await.unwrap();
    }
}
