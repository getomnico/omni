mod common;

use anyhow::Result;
use axum::extract::State;
use axum::{Json, Router, http::StatusCode, routing::post};
use common::builders::test_credentials;
use common::mock_atlassian::MockAtlassianApi;
use common::{connector_state, run_sync, setup_test_fixture};
use omni_atlassian_connector::models::ReaderCount;
use omni_atlassian_connector::pending::save_reader_count;
use omni_atlassian_connector::user_resolver::{
    AtlassianProduct, UserResolver, read_user_directory,
};
use omni_atlassian_connector::{AtlassianApi, AtlassianClient};
use serde_json::{Value, json};
use std::collections::{BTreeSet, HashMap};
use std::sync::{Arc, Mutex};

type Searches = Arc<Mutex<Vec<Value>>>;

fn org_user(id: &str, status: &str, email: Option<&str>) -> Value {
    json!({
        "accountId": id,
        "accountType": "atlassian",
        "status": status,
        "name": id,
        "email": email,
        "claimStatus": "unmanaged",
    })
}

async fn search(State(searches): State<Searches>, Json(body): Json<Value>) -> Json<Value> {
    searches.lock().unwrap().push(body.clone());
    Json(if body.get("cursor").is_none() {
        json!({
            "data": [
                org_user("alice", "active", Some("alice@example.com")),
                org_user("bob", "suspended", Some("bob@example.com")),
            ],
            "links": {"next": "page-2", "prev": null, "self": "page-1"},
        })
    } else {
        json!({
            "data": [
                org_user("carol", "active", Some("carol@example.com")),
                org_user("dave", "active", None),
            ],
            "links": {"next": null, "prev": "page-1", "self": "page-2"},
        })
    })
}

async fn serve(app: Router) -> Result<String> {
    let listener = tokio::net::TcpListener::bind("127.0.0.1:0").await?;
    let url = format!("http://{}", listener.local_addr()?);
    tokio::spawn(async move { axum::serve(listener, app).await.unwrap() });
    Ok(url)
}

const SEARCH_PATH: &str = "/v2/orgs/org-1/directories/-/users/search";

#[tokio::test]
async fn directory_has_the_active_users_of_every_page() -> Result<()> {
    let searches = Searches::default();
    let app = Router::new()
        .route(SEARCH_PATH, post(search))
        .with_state(searches.clone());
    let client = AtlassianClient::new().with_org_admin_base(serve(app).await?);

    let without_key = client.get_org_user_directory(&test_credentials()).await?;
    assert!(without_key.is_empty());

    let creds = test_credentials().with_org_admin("org-1".to_string(), "key".to_string());
    client.check_org_user_directory(&creds).await?;
    assert_eq!(searches.lock().unwrap().len(), 1);
    searches.lock().unwrap().clear();

    let directory = client.get_org_user_directory(&creds).await?;
    let expected = ["alice", "carol"].map(|id| (id.to_string(), format!("{}@example.com", id)));
    assert_eq!(directory, HashMap::from(expected));
    assert_eq!(
        *searches.lock().unwrap(),
        [
            json!({"limit": 100, "status": ["active"]}),
            json!({"limit": 100, "status": ["active"], "cursor": "page-2"}),
        ]
    );
    Ok(())
}

#[tokio::test]
async fn only_a_refused_key_lets_a_sync_go_on_without_the_directory() -> Result<()> {
    let creds = test_credentials().with_org_admin("org-1".to_string(), "key".to_string());
    for (status, goes_on) in [
        (StatusCode::UNAUTHORIZED, true),
        (StatusCode::FORBIDDEN, true),
        (StatusCode::NOT_FOUND, true),
        (StatusCode::BAD_REQUEST, false),
    ] {
        let app = Router::new().route(
            SEARCH_PATH,
            post(move || async move { (status, "private") }),
        );
        let client = AtlassianClient::new().with_org_admin_base(serve(app).await?);
        let directory = read_user_directory(&client, &creds).await;
        assert_eq!(directory.is_ok(), goes_on, "{status}");
        if let Err(e) = directory {
            assert!(!format!("{:#}", e).contains("private"));
        }
    }
    Ok(())
}

#[test]
fn reader_count_without_the_state_of_the_key_parses() -> Result<()> {
    let count: ReaderCount = serde_json::from_value(json!({"total": 3, "hidden_emails": 1}))?;
    assert!(!count.organization_key_refused);
    Ok(())
}

#[tokio::test]
async fn directory_has_the_emails_that_the_site_hides() -> Result<()> {
    let api = Arc::new(MockAtlassianApi::default());
    for id in ["alice", "bob", "app-robot"] {
        api.hidden_emails.lock().unwrap().insert(id.to_string());
    }
    let accounts: BTreeSet<String> = ["alice", "bob", "carol", "app-robot"]
        .map(String::from)
        .into();
    let count = |total, hidden_emails| ReaderCount {
        total,
        hidden_emails,
        organization_key_refused: false,
    };

    let site_only = UserResolver::new(api.clone(), AtlassianProduct::Jira, HashMap::new());
    let emails = site_only.emails(&test_credentials(), &accounts).await?;
    assert_eq!(emails, ["carol@example.com"]);
    assert_eq!(site_only.reader_count(false), count(3, 2));

    let directory = HashMap::from([("alice".to_string(), "Alice@Example.com".to_string())]);
    let with_directory = UserResolver::new(api, AtlassianProduct::Jira, directory);
    let emails = with_directory
        .emails(&test_credentials(), &accounts)
        .await?;
    assert_eq!(emails, ["alice@example.com", "carol@example.com"]);
    assert_eq!(with_directory.reader_count(false), count(3, 1));
    Ok(())
}

#[tokio::test]
async fn reader_count_is_saved_next_to_the_pending_changes() -> Result<()> {
    let fixture = setup_test_fixture("jira".to_string()).await?;
    let count = ReaderCount {
        total: 3,
        hidden_emails: 1,
        organization_key_refused: false,
    };
    run_sync(&fixture, AtlassianProduct::Jira, async |_, ctx, pending| {
        pending.add("PROJ").await?;
        save_reader_count(ctx, count).await
    })
    .await?;
    let state = connector_state(&fixture).await?;
    assert_eq!(state.readers, Some(count));
    assert!(state.pending.unwrap().scopes.contains("PROJ"));
    Ok(())
}
