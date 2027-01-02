//! Checks through every endpoint that people see their own documents and nobody else's. Each test
//! runs twice: with Postgres checking access itself, and as on installs where the reader role
//! couldn't be created, with the check in the queries.

mod common;

use std::collections::{BTreeMap, BTreeSet};

use anyhow::Result;
use axum::{
    body::Body,
    http::{Method, Request, StatusCode},
};
use common::SearcherTestFixture;
use futures_util::future::try_join_all;
use omni_searcher::{models::SuggestedQuestionsResponse, suggested_questions::REDIS_CACHE_KEY};
use redis::AsyncCommands;
use serde_json::{Value, json};
use shared::db::repositories::GroupRepository;
use shared::test_environment::generate_test_embedding;
use shared::{ContentStorage, DocumentRepository};
use tokio::time::{Duration, sleep, timeout};
use tower::ServiceExt;
use ulid::Ulid;

const SOURCE_ID: &str = "01JGF7V3E0Y2R1X8P5Q7W9T4N7";

const ANN: &str = "ann@orchard.test";
const BOB: &str = "bob@orchard.test";
/// Shares parts of Ann's address, and is in no group.
const JOANN: &str = "joann@field.test";
/// Would match every private document if it weren't quoted properly.
const TRICKSTER: &str = "x\" OR public:false OR \"@evil.test";
const PEOPLE: [&str; 4] = [ANN, BOB, JOANN, TRICKSTER];

/// Every document's name, permissions and readers.
const DOCUMENTS: [(&str, &str, &[&str]); 9] = [
    (
        "annonly",
        r#"{"public": false, "users": ["ann@orchard.test"], "groups": []}"#,
        &[ANN],
    ),
    (
        "bobonly",
        r#"{"public": false, "users": ["bob@orchard.test"], "groups": []}"#,
        &[BOB],
    ),
    (
        "joannonly",
        r#"{"public": false, "users": ["joann@field.test"], "groups": []}"#,
        &[JOANN],
    ),
    (
        "anngroup",
        r#"{"public": false, "users": [], "groups": ["team \"a\" OR b@orchard.test"]}"#,
        &[ANN],
    ),
    (
        "bobgroup",
        r#"{"public": false, "users": [], "groups": ["bob-team@orchard.test"]}"#,
        &[BOB],
    ),
    (
        "domainwide",
        r#"{"public": false, "users": [], "groups": ["orchard.test"]}"#,
        &[ANN, BOB],
    ),
    (
        "everyone",
        r#"{"public": true, "users": [], "groups": []}"#,
        &PEOPLE,
    ),
    (
        "nobody",
        r#"{"public": false, "users": [], "groups": []}"#,
        &[],
    ),
    ("nopermissions", "{}", &[]),
];

struct Orchard {
    fixture: SearcherTestFixture,
    user_ids: BTreeMap<&'static str, String>,
    /// Document names by id.
    names: BTreeMap<String, &'static str>,
}

impl Orchard {
    async fn new(checked_by_postgres: bool) -> Result<Self> {
        let fixture = SearcherTestFixture::new().await?;
        let pool = fixture.test_env.db_pool.pool();
        if !checked_by_postgres {
            sqlx::query("ALTER TABLE documents DISABLE ROW LEVEL SECURITY")
                .execute(&mut fixture.test_env.admin_connection().await?)
                .await?;
        }
        let filter: String = sqlx::query_scalar("SELECT begin_document_read($1)")
            .bind(ANN)
            .fetch_one(pool)
            .await?;
        assert_eq!(filter == "TRUE", checked_by_postgres, "{filter}");

        let mut user_ids = BTreeMap::new();
        for email in PEOPLE {
            user_ids.insert(email, fixture.ensure_user(email).await?);
        }
        let groups = GroupRepository::new(pool);
        for (group, member) in [
            ("team \"a\" OR b@orchard.test", ANN),
            ("bob-team@orchard.test", BOB),
        ] {
            let group = groups.upsert_group(SOURCE_ID, group, None, None).await?;
            groups
                .sync_group_members(&group.id, &[member.to_string()])
                .await?;
        }

        let mut names = BTreeMap::new();
        for (name, permissions, _) in DOCUMENTS {
            let id = Ulid::new().to_string();
            let content = format!("orchard harvest notes of {name}");
            let content_id = ContentStorage::new(pool.clone())
                .store_text(content.clone())
                .await?;
            sqlx::query(
                r#"INSERT INTO documents (id, source_id, external_id, title, content_id, content_type,
                       content, metadata, permissions, attributes)
                   VALUES ($1, $2, $3, $4, $5, 'document', $6, '{}', $7::jsonb, $8)"#,
            )
            .bind(&id)
            .bind(SOURCE_ID)
            .bind(name)
            .bind(format!("Orchard {name}"))
            .bind(content_id)
            .bind(&content)
            .bind(permissions)
            .bind(json!({"status": name}))
            .execute(pool)
            .await?;
            sqlx::query(
                r#"INSERT INTO embeddings (id, document_id, chunk_index, chunk_start_offset,
                       chunk_end_offset, embedding, model_name, dimensions)
                   VALUES ($1, $2, 0, 0, $3, $4, 'test-model', 1024)"#,
            )
            .bind(Ulid::new().to_string())
            .bind(&id)
            .bind(content.len() as i32)
            .bind(generate_test_embedding(&content))
            .execute(pool)
            .await?;
            names.insert(id, name);
        }
        fixture.title_index.refresh().await?;
        Ok(Self {
            fixture,
            user_ids,
            names,
        })
    }

    fn readable_by(&self, email: &str) -> BTreeSet<&'static str> {
        DOCUMENTS
            .iter()
            .filter(|(_, _, readers)| readers.contains(&email))
            .map(|(name, _, _)| *name)
            .collect()
    }

    async fn request(
        &self,
        method: Method,
        uri: &str,
        body: Option<Value>,
    ) -> Result<(StatusCode, String)> {
        let request = Request::builder()
            .method(method)
            .uri(uri)
            .header("content-type", "application/json")
            .body(body.map_or(Body::empty(), |body| Body::from(body.to_string())))?;
        let response = self.fixture.app.clone().oneshot(request).await?;
        let status = response.status();
        let bytes = axum::body::to_bytes(response.into_body(), usize::MAX).await?;
        Ok((status, String::from_utf8(bytes.to_vec())?))
    }

    async fn search(&self, email: &str, mut body: Value) -> Result<Value> {
        body["user_id"] = json!(self.user_ids[email]);
        body["user_email"] = json!(email);
        body["limit"] = json!(50);
        let (status, text) = self.request(Method::POST, "/search", Some(body)).await?;
        assert_eq!(status, StatusCode::OK, "{email}: {text}");
        Ok(serde_json::from_str(&text)?)
    }

    fn names_in(&self, results: &Value) -> BTreeSet<&'static str> {
        results
            .as_array()
            .expect("results")
            .iter()
            .map(|result| {
                let id = result["document_id"]
                    .as_str()
                    .or_else(|| result["document"]["id"].as_str())
                    .expect("document id");
                self.names[id]
            })
            .collect()
    }

    async fn typeahead(&self, email: &str) -> Result<BTreeSet<&'static str>> {
        let uri = format!(
            "/typeahead?q=orchard&limit=20&user_id={}",
            self.user_ids[email]
        );
        let (status, text) = self.request(Method::GET, &uri, None).await?;
        assert_eq!(status, StatusCode::OK);
        Ok(self.names_in(&serde_json::from_str::<Value>(&text)?["results"]))
    }

    async fn attribute_values(&self, email: &str) -> Result<BTreeSet<String>> {
        let uri = format!(
            "/attributes/values?keys=status&user_id={}",
            self.user_ids[email]
        );
        let (status, text) = self.request(Method::GET, &uri, None).await?;
        assert_eq!(status, StatusCode::OK);
        let body: Value = serde_json::from_str(&text)?;
        Ok(serde_json::from_value(
            body["attributes"]["status"].clone(),
        )?)
    }

    /// The suggested questions by the name of their document.
    async fn suggested_questions(&self, email: &str) -> Result<BTreeMap<&'static str, String>> {
        let body = json!({"user_id": self.user_ids[email]});
        let (status, text) = self
            .request(Method::POST, "/suggested-questions", Some(body))
            .await?;
        assert_eq!(status, StatusCode::OK, "{email}: {text}");
        let response: SuggestedQuestionsResponse = serde_json::from_str(&text)?;
        Ok(response
            .questions
            .into_iter()
            .map(|question| (self.names[&question.document_id], question.question))
            .collect())
    }

    async fn open(&self, email: &str, id: &str, extra: Value) -> Result<(StatusCode, String)> {
        let mut body = json!({
            "query": "", "document_id": id, "user_id": self.user_ids[email], "user_email": email,
        });
        body.as_object_mut()
            .unwrap()
            .extend(extra.as_object().unwrap().clone());
        self.request(Method::POST, "/search", Some(body)).await
    }
}

async fn check_every_endpoint(checked_by_postgres: bool) -> Result<()> {
    let orchard = Orchard::new(checked_by_postgres).await?;
    for email in PEOPLE {
        let readable = orchard.readable_by(email);
        let query = "orchard harvest notes";
        for (kind, body) in [
            ("fulltext", json!({"query": query, "mode": "fulltext"})),
            ("semantic", json!({"query": query, "mode": "semantic"})),
            ("hybrid", json!({"query": query, "mode": "hybrid"})),
            (
                "filters",
                json!({"query": "", "content_types": ["document"], "mode": "fulltext"}),
            ),
        ] {
            let found = orchard.search(email, body).await?;
            assert_eq!(
                orchard.names_in(&found["results"]),
                readable,
                "{kind}, {email}"
            );
            assert_eq!(
                found["total_count"],
                json!(readable.len()),
                "{kind}, {email}"
            );
            let counted: i64 = found["facets"][0]["values"]
                .as_array()
                .expect("facet values")
                .iter()
                .map(|value| value["count"].as_i64().unwrap())
                .sum();
            assert_eq!(counted, readable.len() as i64, "{kind} counts, {email}");
        }

        assert_eq!(
            orchard.typeahead(email).await?,
            readable,
            "typeahead, {email}"
        );
        assert_eq!(
            orchard.attribute_values(email).await?,
            readable.iter().map(|name| name.to_string()).collect(),
            "attribute values, {email}"
        );
        let suggested = DocumentRepository::new(orchard.fixture.test_env.db_pool.pool())
            .fetch_random_documents(email, 50, &[], &[])
            .await?;
        assert_eq!(
            suggested
                .iter()
                .map(|document| orchard.names[&document.id])
                .collect::<BTreeSet<_>>(),
            readable,
            "suggested questions, {email}"
        );

        for (id, name) in &orchard.names {
            for extra in [
                json!({}),
                json!({"document_content_start_line": 1, "document_content_end_line": 1}),
                json!({"query": "harvest", "mode": "hybrid"}),
            ] {
                let (status, text) = orchard.open(email, id, extra).await?;
                if readable.contains(name) {
                    assert_eq!(status, StatusCode::OK, "{email} can't open {name}: {text}");
                    assert!(text.contains(name));
                } else {
                    assert_ne!(status, StatusCode::OK, "{email} opened {name}: {text}");
                    assert!(!text.contains(name), "{email} learned about {name}: {text}");
                }
            }
        }
    }

    // Losing access applies to the next request, also when the previous one was cached.
    sqlx::query("DELETE FROM group_memberships WHERE member_email = $1")
        .bind(ANN)
        .execute(orchard.fixture.test_env.db_pool.pool())
        .await?;
    let found = orchard
        .search(
            ANN,
            json!({"query": "orchard harvest notes", "mode": "hybrid"}),
        )
        .await?;
    assert_eq!(
        orchard.names_in(&found["results"]),
        BTreeSet::from(["annonly", "domainwide", "everyone"])
    );

    // Admin API keys still see everything.
    let everything = json!({"query": "orchard harvest notes", "admin_access": true, "limit": 50});
    let (_, text) = orchard
        .request(Method::POST, "/search", Some(everything))
        .await?;
    let found: Value = serde_json::from_str(&text)?;
    assert_eq!(
        orchard.names_in(&found["results"]).len(),
        DOCUMENTS.len(),
        "admin access"
    );

    for body in [
        json!({"query": "orchard"}),
        json!({"query": "orchard", "user_email": ""}),
        json!({"query": "orchard", "user_email": "stranger@orchard.test"}),
        json!({"query": "orchard", "user_id": orchard.user_ids[BOB], "user_email": ANN}),
    ] {
        let (status, text) = orchard
            .request(Method::POST, "/search", Some(body.clone()))
            .await?;
        assert_ne!(status, StatusCode::OK, "{body} was accepted");
        assert!(!text.contains("harvest"), "{body}: {text}");
    }
    Ok(())
}

#[tokio::test]
async fn everyone_sees_only_their_documents_when_postgres_checks() -> Result<()> {
    check_every_endpoint(true).await
}

#[tokio::test]
async fn everyone_sees_only_their_documents_when_the_queries_check() -> Result<()> {
    check_every_endpoint(false).await
}

impl Orchard {
    /// What someone gets for the same requests each time, so a cached result would show up.
    async fn found_everywhere(&self, email: &str) -> Result<BTreeSet<&'static str>> {
        let found = self.typeahead(email).await?;
        for mode in ["fulltext", "semantic", "hybrid"] {
            let body = json!({"query": "orchard harvest notes", "mode": mode});
            let results = self.search(email, body).await?;
            assert_eq!(self.names_in(&results["results"]), found, "{mode}, {email}");
        }
        let mut opened = BTreeSet::new();
        for (id, name) in &self.names {
            if self.open(email, id, json!({})).await?.0 == StatusCode::OK {
                opened.insert(*name);
            }
        }
        assert_eq!(opened, found, "opening documents, {email}");
        Ok(found)
    }
}

/// Joining or leaving a group applies to the very next request.
async fn check_group_changes(checked_by_postgres: bool) -> Result<()> {
    let orchard = Orchard::new(checked_by_postgres).await?;
    let pool = orchard.fixture.test_env.db_pool.pool();
    let groups = GroupRepository::new(pool);
    let group = groups
        .upsert_group(SOURCE_ID, "team \"a\" OR b@orchard.test", None, None)
        .await?;
    let without_group = orchard.readable_by(BOB);
    let mut with_group = without_group.clone();
    with_group.insert("anngroup");
    assert_eq!(orchard.found_everywhere(BOB).await?, without_group);

    // Connectors pass on addresses as the app spells them.
    groups
        .sync_group_members(
            &group.id,
            &[ANN.to_string(), "Bob@Orchard.TEST".to_string()],
        )
        .await?;
    assert_eq!(orchard.found_everywhere(BOB).await?, with_group);
    assert_eq!(
        orchard.found_everywhere(ANN).await?,
        orchard.readable_by(ANN)
    );
    assert_eq!(
        orchard.found_everywhere(JOANN).await?,
        orchard.readable_by(JOANN)
    );

    groups
        .sync_group_members(&group.id, &[ANN.to_string()])
        .await?;
    assert_eq!(orchard.found_everywhere(BOB).await?, without_group);

    // A group listed as a member doesn't bring its own members along.
    groups
        .sync_group_members(
            &group.id,
            &[ANN.to_string(), "bob-team@orchard.test".to_string()],
        )
        .await?;
    assert_eq!(orchard.found_everywhere(BOB).await?, without_group);

    groups.delete_by_source(SOURCE_ID).await?;
    assert_eq!(
        orchard.found_everywhere(ANN).await?,
        BTreeSet::from(["annonly", "domainwide", "everyone"])
    );
    assert_eq!(
        orchard.found_everywhere(BOB).await?,
        BTreeSet::from(["bobonly", "domainwide", "everyone"])
    );
    Ok(())
}

#[tokio::test]
async fn group_changes_apply_to_the_next_request_when_postgres_checks() -> Result<()> {
    check_group_changes(true).await
}

#[tokio::test]
async fn group_changes_apply_to_the_next_request_when_the_queries_check() -> Result<()> {
    check_group_changes(false).await
}

/// A repeated search doesn't bring back documents that were changed or removed since.
async fn check_repeated_searches(checked_by_postgres: bool) -> Result<()> {
    let orchard = Orchard::new(checked_by_postgres).await?;
    let pool = orchard.fixture.test_env.db_pool.pool();
    let mut expected = orchard.readable_by(ANN);
    assert_eq!(orchard.found_everywhere(ANN).await?, expected);

    // Nothing found earlier has changed, so the saved results are still used.
    sqlx::query(
        "UPDATE documents SET permissions = '{\"public\": true}' WHERE external_id = 'nobody'",
    )
    .execute(pool)
    .await?;
    let body = json!({"query": "orchard harvest notes", "mode": "fulltext"});
    let saved = orchard.search(ANN, body.clone()).await?;
    assert_eq!(orchard.names_in(&saved["results"]), expected);
    sqlx::query("UPDATE documents SET permissions = '{}' WHERE external_id = 'nobody'")
        .execute(pool)
        .await?;

    for (name, change) in [
        (
            "annonly",
            "UPDATE documents SET permissions = '{\"users\": []}' WHERE external_id = 'annonly'",
        ),
        (
            "everyone",
            "DELETE FROM documents WHERE external_id = 'everyone'",
        ),
    ] {
        sqlx::query(change).execute(pool).await?;
        expected.remove(name);
        for mode in ["fulltext", "semantic", "hybrid"] {
            let body = json!({"query": "orchard harvest notes", "mode": mode});
            let found = orchard.search(ANN, body).await?;
            assert_eq!(
                orchard.names_in(&found["results"]),
                expected,
                "{mode}, {name}"
            );
            assert_eq!(
                found["total_count"],
                json!(expected.len()),
                "{mode}, {name}"
            );
        }
    }

    sqlx::query("UPDATE sources SET is_deleted = TRUE WHERE id = $1")
        .bind(SOURCE_ID)
        .execute(pool)
        .await?;
    let found = orchard.search(ANN, body).await?;
    assert_eq!(orchard.names_in(&found["results"]), BTreeSet::new());
    Ok(())
}

#[tokio::test]
async fn repeated_searches_stay_current_when_postgres_checks() -> Result<()> {
    check_repeated_searches(true).await
}

#[tokio::test]
async fn repeated_searches_stay_current_when_the_queries_check() -> Result<()> {
    check_repeated_searches(false).await
}

/// Saved questions are only suggested while the user can find the document they came from, and new
/// ones are made when too few are left.
async fn check_saved_questions(checked_by_postgres: bool) -> Result<()> {
    let orchard = Orchard::new(checked_by_postgres).await?;
    let test_env = &orchard.fixture.test_env;
    let pool = test_env.db_pool.pool();
    let prompts = &test_env.mock_ai_server.prompt_requests;
    let mut expected: BTreeMap<_, _> = orchard
        .readable_by(ANN)
        .into_iter()
        .map(|name| (name, format!("What is {name}?")))
        .collect();
    let saved: Vec<Value> = orchard
        .names
        .iter()
        .filter_map(|(id, name)| {
            let question = expected.get(name)?;
            Some(json!({"question": question, "document_id": id}))
        })
        .collect();
    test_env
        .redis_client
        .get_multiplexed_async_connection()
        .await?
        .set_ex::<_, _, ()>(
            format!("{REDIS_CACHE_KEY}:{ANN}"),
            json!({"questions": saved}).to_string(),
            600,
        )
        .await?;
    assert_eq!(orchard.suggested_questions(ANN).await?, expected);

    sqlx::query(
        "UPDATE documents SET permissions = '{\"users\": []}' WHERE external_id = 'annonly'",
    )
    .execute(pool)
    .await?;
    expected.remove("annonly");
    assert_eq!(orchard.suggested_questions(ANN).await?, expected);
    assert!(prompts.lock().unwrap().is_empty(), "three are enough");

    sqlx::query("DELETE FROM group_memberships WHERE member_email = $1")
        .bind(ANN)
        .execute(pool)
        .await?;
    sqlx::query("DELETE FROM documents WHERE external_id = 'everyone'")
        .execute(pool)
        .await?;
    expected.remove("anngroup");
    expected.remove("everyone");
    assert_eq!(orchard.suggested_questions(ANN).await?, expected);

    let new = BTreeMap::from([("domainwide", "Mock AI response?".to_string())]);
    timeout(Duration::from_secs(10), async {
        while orchard.suggested_questions(ANN).await? != new {
            sleep(Duration::from_millis(50)).await;
        }
        anyhow::Ok(())
    })
    .await??;
    assert_eq!(prompts.lock().unwrap().len(), 1);

    sqlx::query("UPDATE sources SET is_deleted = TRUE WHERE id = $1")
        .bind(SOURCE_ID)
        .execute(pool)
        .await?;
    assert!(orchard.suggested_questions(ANN).await?.is_empty());
    let for_new_questions = DocumentRepository::new(pool)
        .fetch_random_documents(ANN, 50, &[], &[])
        .await?;
    assert!(for_new_questions.is_empty());
    Ok(())
}

#[tokio::test]
async fn saved_questions_stay_current_when_postgres_checks() -> Result<()> {
    check_saved_questions(true).await
}

#[tokio::test]
async fn saved_questions_stay_current_when_the_queries_check() -> Result<()> {
    check_saved_questions(false).await
}

/// Requests of different people share database connections, so nothing of one person's access may
/// be left on a connection for the next request.
async fn check_shared_connections(checked_by_postgres: bool) -> Result<()> {
    let orchard = Orchard::new(checked_by_postgres).await?;
    for round in 0..15 {
        let checks = (0..24).map(|i| {
            let orchard = &orchard;
            async move {
                let email = PEOPLE[(i + round) % PEOPLE.len()];
                let readable = orchard.readable_by(email);
                match i % 3 {
                    0 => {
                        // A different query each time, because results are cached.
                        let query = format!("orchard harvest notes r{round}i{i}");
                        let found = orchard
                            .search(email, json!({"query": query, "mode": "hybrid"}))
                            .await?;
                        assert_eq!(orchard.names_in(&found["results"]), readable, "{email}");
                    }
                    1 => assert_eq!(orchard.typeahead(email).await?, readable, "{email}"),
                    _ => {
                        let everything = json!({
                            "query": format!("orchard harvest r{round}i{i}"),
                            "admin_access": true, "limit": 50,
                        });
                        let (_, text) = orchard
                            .request(Method::POST, "/search", Some(everything))
                            .await?;
                        let found: Value = serde_json::from_str(&text)?;
                        assert_eq!(orchard.names_in(&found["results"]).len(), DOCUMENTS.len());
                    }
                }
                anyhow::Ok(())
            }
        });
        try_join_all(checks).await?;
    }
    Ok(())
}

#[tokio::test]
async fn requests_that_share_connections_stay_apart_when_postgres_checks() -> Result<()> {
    check_shared_connections(true).await
}

#[tokio::test]
async fn requests_that_share_connections_stay_apart_when_the_queries_check() -> Result<()> {
    check_shared_connections(false).await
}
