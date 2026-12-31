mod common;

use anyhow::Result;
use axum::{
    body::Body,
    http::{Method, Request, StatusCode},
};
use common::SearcherTestFixture;
use omni_searcher::chat_search::{ChatSearchRepository, ChatSearchRequest};
use serde_json::{Value, json};
use sqlx::{PgPool, postgres::PgPoolOptions};
use tower::ServiceExt;
use ulid::Ulid;

async fn search(fixture: &SearcherTestFixture, body: Value) -> Result<(StatusCode, Value)> {
    let request = Request::builder()
        .method(Method::POST)
        .uri("/chats/search")
        .header("content-type", "application/json")
        .body(Body::from(body.to_string()))?;
    let response = fixture.app.clone().oneshot(request).await?;
    let status = response.status();
    let body = axum::body::to_bytes(response.into_body(), usize::MAX).await?;
    Ok((status, serde_json::from_slice(&body).unwrap_or(Value::Null)))
}

/// The ids of the chats a search finds.
async fn found(fixture: &SearcherTestFixture, body: Value) -> Result<Vec<String>> {
    let (status, response) = search(fixture, body).await?;
    assert_eq!(status, StatusCode::OK, "{response}");
    let mut ids: Vec<String> = response["results"]
        .as_array()
        .unwrap()
        .iter()
        .map(|result| result["chat_id"].as_str().unwrap().to_string())
        .collect();
    ids.sort();
    Ok(ids)
}

fn sorted(ids: &[&String]) -> Vec<String> {
    let mut ids: Vec<String> = ids.iter().map(|id| id.to_string()).collect();
    ids.sort();
    ids
}

async fn create_chat(
    pool: &PgPool,
    user_id: &str,
    title: &str,
    messages: &[&str],
) -> Result<String> {
    let chat_id = Ulid::new().to_string();
    sqlx::query("INSERT INTO chats (id, user_id, title) VALUES ($1, $2, $3)")
        .bind(&chat_id)
        .bind(user_id)
        .bind(title)
        .execute(pool)
        .await?;
    for (index, text) in messages.iter().enumerate() {
        sqlx::query(
            "INSERT INTO chat_messages (id, chat_id, message_seq_num, message, content_text)
             VALUES ($1, $2, $3, $4, $5)",
        )
        .bind(Ulid::new().to_string())
        .bind(&chat_id)
        .bind(index as i32 + 1)
        .bind(json!({"role": "user", "content": text}))
        .bind(text)
        .execute(pool)
        .await?;
    }
    Ok(chat_id)
}

#[tokio::test]
async fn finds_only_the_users_live_chats_by_title_and_message() -> Result<()> {
    let fixture = SearcherTestFixture::new().await?;
    let pool = fixture.test_env.db_pool.pool();
    let user = fixture.ensure_user("chats@example.com").await?;
    let other = fixture.ensure_user("other@example.com").await?;

    let by_message =
        create_chat(pool, &user, "Planning", &["The xylophone ships in March."]).await?;
    let by_title = create_chat(pool, &user, "Xylophone budget", &["Numbers  inside."]).await?;
    create_chat(pool, &other, "Xylophone", &["xylophone"]).await?;
    let deleted = create_chat(pool, &user, "Xylophone", &["xylophone"]).await?;
    sqlx::query("UPDATE chats SET is_deleted = TRUE WHERE id = $1")
        .bind(&deleted)
        .execute(pool)
        .await?;

    let subagent = create_chat(pool, &user, "Xylophone", &["xylophone"]).await?;
    sqlx::query("UPDATE chats SET parent_chat_id = $2 WHERE id = $1")
        .bind(&subagent)
        .bind(&by_title)
        .execute(pool)
        .await?;

    let body = json!({"user_id": user, "query": "xylophone", "scope": {"kind": "all_projects"}});
    assert_eq!(
        found(&fixture, body.clone()).await?,
        sorted(&[&by_message, &by_title])
    );

    let (_, response) = search(&fixture, body).await?;
    for result in response["results"].as_array().unwrap() {
        let snippet = &result["snippet"];
        assert_eq!(result["message_count"], 1);
        if result["chat_id"] == by_message.as_str() {
            assert_eq!(result["source"], "message");
            assert_eq!(snippet["text"], "The xylophone ships in March.");
            assert!(
                snippet["parts"]
                    .as_array()
                    .unwrap()
                    .contains(&json!({"text": "xylophone", "match": true}))
            );
        } else {
            assert_eq!(result["source"], "title");
            assert_eq!(
                snippet["parts"],
                json!([{"text": "Numbers inside.", "match": false}])
            );
            assert_eq!(
                result["title_parts"][0],
                json!({"text": "Xylophone", "match": true})
            );
        }
    }

    let scope = json!({"kind": "all_projects"});
    let (status, _) = search(
        &fixture,
        json!({"user_id": " ", "query": "x", "scope": scope}),
    )
    .await?;
    assert_eq!(status, StatusCode::BAD_REQUEST);
    let (status, _) = search(&fixture, json!({"user_id": user, "query": "x"})).await?;
    assert_eq!(status, StatusCode::UNPROCESSABLE_ENTITY);
    Ok(())
}

#[tokio::test]
async fn titles_sharing_a_few_letters_do_not_crowd_out_matches() -> Result<()> {
    let fixture = SearcherTestFixture::new().await?;
    let pool = fixture.test_env.db_pool.pool();
    let user = fixture.ensure_user("chats@example.com").await?;

    for index in 0..25 {
        let title = format!("Test results and restaurant status {index}");
        create_chat(pool, &user, &title, &["Unrelated."]).await?;
    }
    let mention = create_chat(pool, &user, "Vendor call", &["Kestrel moves to May."]).await?;
    let titled = create_chat(pool, &user, "Kestrel's budget", &["Numbers inside."]).await?;
    let weather = create_chat(pool, &user, "Weather", &["Sunny."]).await?;

    let query = |query: &str| json!({"user_id": user, "query": query, "limit": 10, "scope": {"kind": "all_projects"}});
    for text in ["Kestrel", "kestrel?"] {
        assert_eq!(
            found(&fixture, query(text)).await?,
            sorted(&[&mention, &titled]),
            "{text}"
        );
    }
    assert!(
        found(&fixture, query("what about Kestrel"))
            .await?
            .contains(&mention)
    );
    assert!(found(&fixture, query("Kestrel's")).await?.contains(&titled));
    // Titles match as the word is being typed.
    assert_eq!(found(&fixture, query("Kestr")).await?, sorted(&[&titled]));
    // Stopwords would match inside words, such as "the" in "Weather".
    assert!(!found(&fixture, query("the")).await?.contains(&weather));
    assert!(found(&fixture, query("?")).await?.is_empty());
    Ok(())
}

#[tokio::test]
async fn filters_by_project_activity_and_excluded_chat() -> Result<()> {
    let fixture = SearcherTestFixture::new().await?;
    let pool = fixture.test_env.db_pool.pool();
    let user = fixture.ensure_user("chats@example.com").await?;
    let project = Ulid::new().to_string();
    sqlx::query("INSERT INTO projects (id, user_id, name) VALUES ($1, $2, 'Alpha')")
        .bind(&project)
        .bind(&user)
        .execute(pool)
        .await?;

    let old = create_chat(pool, &user, "Old", &["zeppelin review"]).await?;
    let recent = create_chat(pool, &user, "Recent", &["zeppelin review"]).await?;
    sqlx::query("ALTER TABLE chats DISABLE TRIGGER USER")
        .execute(&mut fixture.test_env.admin_connection().await?)
        .await?;
    sqlx::query("UPDATE chats SET updated_at = '2026-01-01' WHERE id = $1")
        .bind(&old)
        .execute(pool)
        .await?;
    sqlx::query("UPDATE chat_messages SET created_at = '2026-01-01' WHERE chat_id = $1")
        .bind(&old)
        .execute(pool)
        .await?;
    sqlx::query("UPDATE chats SET project_id = $1 WHERE id = $2")
        .bind(&project)
        .bind(&recent)
        .execute(pool)
        .await?;

    let with = |extra: Value| {
        let mut body =
            json!({"user_id": user, "query": "zeppelin", "scope": {"kind": "all_projects"}});
        body.as_object_mut()
            .unwrap()
            .extend(extra.as_object().unwrap().clone());
        body
    };
    let cases = [
        (json!({}), sorted(&[&old, &recent])),
        (
            json!({"scope": {"kind": "project", "project_id": project}}),
            sorted(&[&recent]),
        ),
        (
            json!({"scope": {"kind": "outside_other_projects"}}),
            sorted(&[&old]),
        ),
        (
            json!({"scope": {
                "kind": "outside_other_projects",
                "current_project_id": project,
            }}),
            sorted(&[&old, &recent]),
        ),
        (json!({"exclude_chat_id": old}), sorted(&[&recent])),
        (
            json!({"since": "2026-06-01T00:00:00+00:00"}),
            sorted(&[&recent]),
        ),
        (json!({"until": "2026-06-01T00:00:00Z"}), sorted(&[&old])),
    ];
    for (extra, expected) in &cases {
        assert_eq!(
            &found(&fixture, with(extra.clone())).await?,
            expected,
            "{extra}"
        );
    }

    // sqlx reuses prepared statements, and ParadeDB rejects some conditions once Postgres
    // plans them generically.
    let options = (*pool.connect_options())
        .clone()
        .options([("plan_cache_mode", "force_generic_plan")]);
    let generic_pool = PgPoolOptions::new()
        .max_connections(1)
        .connect_with(options)
        .await?;
    let generic = ChatSearchRepository::new(&generic_pool);
    for (extra, expected) in &cases {
        let request: ChatSearchRequest = serde_json::from_value(with(extra.clone()))?;
        let mut ids: Vec<String> = generic
            .search(&request)
            .await?
            .into_iter()
            .map(|result| result.chat_id)
            .collect();
        ids.sort();
        assert_eq!(&ids, expected, "generic plan: {extra}");
    }
    Ok(())
}
