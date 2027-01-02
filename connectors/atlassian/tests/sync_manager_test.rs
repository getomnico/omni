mod common;

use anyhow::{Result, anyhow};
use async_trait::async_trait;
use common::builders::{SOURCE_ID, make_jira_issue, test_credentials};
use common::{TestFixture, connector_state, setup_test_fixture, take_queued_events};
use omni_atlassian_connector::auth::CredentialValidator;
use omni_atlassian_connector::client::{NotFound, Refused};
use omni_atlassian_connector::models::{
    AtlassianSyncCheckpoint, JiraPermissionGrant, JiraPermissionHolder,
    JiraPermissionSchemeResponse,
};
use omni_atlassian_connector::{AtlassianApi, AtlassianCredentials, SyncManager};
use omni_connector_sdk::{SyncContext, SyncType};
use serde_json::{Value, json};
use std::sync::Arc;
use std::sync::atomic::AtomicBool;

#[derive(Clone, Copy)]
enum Answer {
    Accepted,
    Refused,
    UnknownSite,
    Unavailable,
}

/// What Atlassian says to the token, for each app.
struct Validator {
    jira: Answer,
    confluence: Answer,
}

#[async_trait]
impl CredentialValidator for Validator {
    async fn validate_credentials(
        &self,
        _domain: &str,
        _sa_token: &str,
        source_type: Option<&str>,
    ) -> Result<AtlassianCredentials> {
        let answer = match source_type {
            Some("confluence") => self.confluence,
            _ => self.jira,
        };
        match answer {
            Answer::Accepted => Ok(test_credentials()),
            Answer::Refused => Err(Refused("HTTP 401".to_string()).into()),
            Answer::UnknownSite => Err(NotFound("HTTP 404".to_string()).into()),
            Answer::Unavailable => Err(anyhow!("HTTP 503")),
        }
    }
}

fn manager(
    fixture: &TestFixture,
    client: Arc<dyn AtlassianApi>,
    jira: Answer,
    confluence: Answer,
) -> SyncManager {
    SyncManager::with_client(client, fixture.sdk_client.clone())
        .with_validator(Arc::new(Validator { jira, confluence }))
}

/// Project PROJ with one issue, which alice can see.
async fn setup() -> Result<TestFixture> {
    let fixture = setup_test_fixture("jira".to_string()).await?;
    let api = &fixture.mock_api;
    let project = json!({"key": "PROJ", "name": "PROJ", "lead": {"accountId": "lead"}});
    api.jira_projects.lock().unwrap().push(project);
    let scheme = JiraPermissionSchemeResponse {
        id: 1,
        name: None,
        permissions: vec![JiraPermissionGrant {
            id: 1,
            permission: "BROWSE_PROJECTS".to_string(),
            holder: JiraPermissionHolder {
                holder_type: "user".to_string(),
                parameter: Some("alice".to_string()),
                value: Some("alice".to_string()),
                user: None,
            },
        }],
    };
    let mut schemes = api.permission_schemes.lock().unwrap();
    schemes.insert("PROJ".to_string(), scheme);
    drop(schemes);
    let issue = make_jira_issue("PROJ-1", "First", "PROJ");
    api.jira_issues.lock().unwrap().push(issue);
    Ok(fixture)
}

/// Runs a full sync. Returns the documents it sent and its checkpoint.
async fn full_sync(
    fixture: &TestFixture,
    client: Arc<dyn AtlassianApi>,
    state: impl FnOnce(&str) -> Option<AtlassianSyncCheckpoint>,
) -> Result<(usize, AtlassianSyncCheckpoint)> {
    let sdk = &fixture.sdk_client;
    let sync_run_id = sdk.create_sync_run(SOURCE_ID, SyncType::Full).await?;
    let ctx = SyncContext::new(
        sdk.clone(),
        sync_run_id.clone(),
        SOURCE_ID.to_string(),
        "atlassian".to_string(),
        SyncType::Full,
        Arc::new(AtomicBool::new(false)),
    );
    let source = sdk.get_source(SOURCE_ID).await?;
    let result = manager(fixture, client, Answer::Accepted, Answer::Accepted)
        .run_sync(source, None, state(&sync_run_id), ctx)
        .await;
    if let Err(e) = result {
        sdk.fail(&sync_run_id, "failed").await?;
        return Err(e);
    }
    let sent = take_queued_events(&fixture.pool)
        .await?
        .iter()
        .filter(|event| event.get("document_id").is_some())
        .count();
    let checkpoint = sdk.get_checkpoint(SOURCE_ID).await?.expect("a checkpoint");
    Ok((sent, serde_json::from_value(checkpoint)?))
}

#[tokio::test]
async fn restarted_full_sync_skips_what_it_already_sent() -> Result<()> {
    let fixture = setup().await?;
    let (sent, checkpoint) = full_sync(&fixture, fixture.mock_api.clone(), |_| None).await?;
    assert_eq!(sent, 1);

    let saved = checkpoint.clone();
    let (sent, _) = full_sync(&fixture, fixture.mock_api.clone(), |sync_run_id| {
        Some(AtlassianSyncCheckpoint {
            sync_run_id: Some(sync_run_id.to_string()),
            ..saved
        })
    })
    .await?;
    assert_eq!(sent, 0);

    let (sent, _) = full_sync(&fixture, fixture.mock_api.clone(), |_| Some(checkpoint)).await?;
    assert_eq!(sent, 1);
    Ok(())
}

#[tokio::test]
async fn settings_of_an_unknown_form_stop_the_sync() -> Result<()> {
    let fixture = setup().await?;
    sqlx::query("UPDATE sources SET config = $1 WHERE id = $2")
        .bind(json!({"project_filters": "PROJ"}))
        .bind(SOURCE_ID)
        .execute(&fixture.pool)
        .await?;
    let result = full_sync(&fixture, fixture.mock_api.clone(), |_| None).await;
    assert!(format!("{:#}", result.unwrap_err()).contains("settings"));
    Ok(())
}

#[tokio::test]
async fn setup_check_tells_rejected_credentials_from_an_outage() -> Result<()> {
    let fixture = setup().await?;
    let accepted = json!({"authenticated": true});
    let bad_token = json!({"authenticated": false, "rejected": "service_account_token"});
    let not_jira_admin = json!({"authenticated": false, "rejected": "jira_administration"});
    let bad_key = json!({"authenticated": false, "rejected": "organization_key"});
    // Credentials are only handed out during a sync.
    let sdk = &fixture.sdk_client;
    sdk.create_sync_run(SOURCE_ID, SyncType::Full).await?;
    let credentials = sdk.get_credentials(SOURCE_ID).await?;
    let api = &fixture.mock_api;
    for (jira, confluence, expected) in [
        (Answer::Accepted, Answer::Refused, Some(&accepted)),
        (Answer::Refused, Answer::Accepted, Some(&accepted)),
        (Answer::Refused, Answer::Refused, Some(&bad_token)),
        (Answer::UnknownSite, Answer::UnknownSite, Some(&bad_token)),
        (Answer::Refused, Answer::Unavailable, None),
    ] {
        let manager = manager(&fixture, api.clone(), jira, confluence);
        let answer = manager.check_credentials(&credentials).await;
        let result: Option<Value> = answer.ok().and_then(|answer| answer.result);
        assert_eq!(result.as_ref(), expected);
    }

    let roles = "get_jira_application_roles";
    let directory = "check_org_user_directory";
    for (jira, refused, failing, expected) in [
        (Answer::Accepted, Some(roles), None, Some(&not_jira_admin)),
        (Answer::Refused, Some(roles), None, Some(&accepted)),
        (Answer::Accepted, None, Some(roles), None),
        (Answer::Accepted, Some(directory), None, Some(&bad_key)),
        (Answer::Accepted, None, Some(directory), None),
    ] {
        api.recover();
        refused.into_iter().for_each(|call| api.refuse(call));
        failing.into_iter().for_each(|call| api.fail(call));
        let manager = manager(&fixture, api.clone(), jira, Answer::Accepted);
        let answer = manager.check_credentials(&credentials).await;
        let result: Option<Value> = answer.ok().and_then(|answer| answer.result);
        assert_eq!(result.as_ref(), expected, "{:?} {:?}", refused, failing);
    }
    Ok(())
}

#[tokio::test]
async fn sync_reports_whether_the_organization_key_was_refused() -> Result<()> {
    let fixture = setup().await?;
    full_sync(&fixture, fixture.mock_api.clone(), |_| None).await?;
    let readers = connector_state(&fixture).await?.readers.unwrap();
    assert!(!readers.organization_key_refused);

    fixture.mock_api.refuse("get_org_user_directory");
    full_sync(&fixture, fixture.mock_api.clone(), |_| None).await?;
    let readers = connector_state(&fixture).await?.readers.unwrap();
    assert!(readers.organization_key_refused);
    assert_eq!(readers.total, 1);
    Ok(())
}
