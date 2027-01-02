mod common;

use anyhow::Result;
use chrono::{Duration, Utc};
use common::builders::{SOURCE_ID, make_jira_issue, test_credentials};
use common::{
    InterruptedSync, Synced, TestFixture, run_sync, setup_test_fixture, without_checkpoint,
};
use omni_atlassian_connector::JiraProcessor;
use omni_atlassian_connector::jira::JiraSyncResult;
use omni_atlassian_connector::models::{
    AtlassianSyncCheckpoint, IndexedProject, JiraActorGroup, JiraActorUser, JiraApplicationRole,
    JiraGroupRef, JiraIssue, JiraIssueRestriction, JiraIssueRestrictionHolder, JiraPermissionGrant,
    JiraPermissionHolder, JiraPermissionSchemeResponse, JiraRoleActor, JiraRoleActorsResponse,
    JiraSecurityLevel, JiraSecurityLevelMember, JiraSecurityScheme, JiraUser,
};
use omni_atlassian_connector::user_resolver::AtlassianProduct;
use serde_json::json;
use std::collections::HashMap;

fn devs_group() -> String {
    format!("atlassian-group:{}:devs", SOURCE_ID)
}

type IndexedProjects = HashMap<String, IndexedProject>;

const ISSUE: &str = "jira_issue_PROJ_PROJ-1";
const SECOND: &str = "jira_issue_PROJ_PROJ-2";

fn holder(holder_type: &str, value: Option<&str>) -> JiraPermissionHolder {
    JiraPermissionHolder {
        holder_type: holder_type.to_string(),
        parameter: value.map(|value| value.to_string()),
        value: value.map(|value| value.to_string()),
        user: None,
    }
}

fn user(account_id: &str) -> JiraUser {
    JiraUser {
        account_id: account_id.to_string(),
        display_name: account_id.to_string(),
        email_address: None,
    }
}

fn with_level(mut issue: JiraIssue, level: &str) -> JiraIssue {
    issue.fields.security = Some(Some(JiraSecurityLevel {
        id: level.to_string(),
        name: None,
    }));
    issue
}

fn add_project(fixture: &TestFixture, key: &str, browse: Vec<JiraPermissionHolder>) {
    let api = &fixture.mock_api;
    api.jira_projects.lock().unwrap().push(serde_json::json!({
        "key": key,
        "name": key,
        "lead": {"accountId": "lead"},
    }));
    set_browse(fixture, key, browse);
}

fn set_browse(fixture: &TestFixture, key: &str, browse: Vec<JiraPermissionHolder>) {
    let mut permissions: Vec<JiraPermissionGrant> = browse
        .into_iter()
        .map(|holder| JiraPermissionGrant {
            id: 1,
            permission: "BROWSE_PROJECTS".to_string(),
            holder,
        })
        .collect();
    permissions.push(JiraPermissionGrant {
        id: 2,
        permission: "EDIT_ISSUES".to_string(),
        holder: holder("user", Some("editor")),
    });
    fixture.mock_api.permission_schemes.lock().unwrap().insert(
        key.to_string(),
        JiraPermissionSchemeResponse {
            id: 1,
            name: None,
            permissions,
        },
    );
}

fn add_role(fixture: &TestFixture, role_id: &str, users: &[&str], groups: &[&str]) {
    let users = users.iter().map(|id| JiraRoleActor {
        display_name: id.to_string(),
        actor_type: "atlassian-user-role-actor".to_string(),
        name: None,
        actor_user: Some(JiraActorUser {
            account_id: id.to_string(),
        }),
        actor_group: None,
    });
    let groups = groups.iter().map(|id| JiraRoleActor {
        display_name: id.to_string(),
        actor_type: "atlassian-group-role-actor".to_string(),
        name: None,
        actor_user: None,
        actor_group: Some(JiraActorGroup {
            name: id.to_string(),
            display_name: id.to_string(),
            group_id: (!id.is_empty()).then(|| id.to_string()),
        }),
    });
    fixture.mock_api.role_actors.lock().unwrap().insert(
        role_id.to_string(),
        JiraRoleActorsResponse {
            name: role_id.to_string(),
            actors: users.chain(groups).collect(),
        },
    );
}

fn set_level(fixture: &TestFixture, level: &str, holders: Vec<JiraPermissionHolder>) {
    let api = &fixture.mock_api;
    api.security_schemes.lock().unwrap().insert(
        "PROJ".to_string(),
        JiraSecurityScheme {
            id: 5,
            levels: vec![JiraSecurityLevel {
                id: level.to_string(),
                name: None,
            }],
        },
    );
    let members = holders
        .into_iter()
        .map(|holder| JiraSecurityLevelMember { holder })
        .collect();
    api.security_level_members
        .lock()
        .unwrap()
        .insert(level.to_string(), members);
}

/// Project PROJ with one issue, which role 10 (alice and the group "devs",
/// with bob and carol) can browse.
async fn setup() -> Result<TestFixture> {
    let fixture = setup_test_fixture("jira".to_string()).await?;
    add_project(&fixture, "PROJ", vec![holder("projectRole", Some("10"))]);
    add_role(&fixture, "10", &["alice"], &["devs"]);
    fixture.mock_api.add_group("devs", &["bob", "carol"]);
    *fixture.mock_api.jira_issues.lock().unwrap() =
        vec![make_jira_issue("PROJ-1", "First", "PROJ")];
    Ok(fixture)
}

async fn sync(
    fixture: &TestFixture,
    indexed: &IndexedProjects,
) -> Result<(JiraSyncResult, Synced)> {
    sync_with(fixture, indexed, None, false).await
}

async fn sync_with(
    fixture: &TestFixture,
    indexed: &IndexedProjects,
    filters: Option<&[String]>,
    reindex: bool,
) -> Result<(JiraSyncResult, Synced)> {
    run_sync(
        fixture,
        AtlassianProduct::Jira,
        async |resolver, ctx, pending| {
            let processor = JiraProcessor::new(
                fixture.mock_api.clone(),
                fixture.sdk_client.clone(),
                resolver,
            );
            let since = Utc::now() - Duration::hours(1);
            Ok(processor
                .sync_projects(
                    &test_credentials(),
                    ctx,
                    pending,
                    filters,
                    indexed.clone(),
                    since,
                    reindex,
                )
                .await?
                .expect("not cancelled"))
        },
    )
    .await
}

#[tokio::test]
async fn first_sync_indexes_all_issues_and_later_ones_only_changes() -> Result<()> {
    let fixture = setup().await?;
    let api = &fixture.mock_api;
    api.jira_issues
        .lock()
        .unwrap()
        .push(make_jira_issue("PROJ-2", "Second", "PROJ"));

    let (first, synced) = sync(&fixture, &HashMap::new()).await?;
    assert_eq!(first.issues_processed, 2);
    assert_eq!(synced.document_ids(), [ISSUE, SECOND]);

    let (second, synced) = sync(&fixture, &first.indexed_projects).await?;
    assert_eq!(second.issues_processed, 0);
    assert!(synced.document_ids().is_empty());

    api.recently_updated
        .lock()
        .unwrap()
        .insert("PROJ-2".to_string());
    let (_, synced) = sync(&fixture, &second.indexed_projects).await?;
    assert_eq!(synced.document_ids(), [SECOND]);
    let searches = api.get_calls_for("get_jira_issues");
    assert_eq!(searches.last().unwrap().args, ["updated >= \"-62m\""]);
    Ok(())
}

#[tokio::test]
async fn only_roles_that_can_browse_get_access() -> Result<()> {
    let fixture = setup().await?;
    // Role 20 exists in the project but has no browse permission.
    add_role(&fixture, "20", &["erin"], &["", "externals"]);
    fixture.mock_api.add_group("externals", &["frank"]);

    let (_, synced) = sync(&fixture, &HashMap::new()).await?;

    assert!(!synced.is_public(ISSUE));
    assert_eq!(synced.readers(ISSUE), ["alice", "bob", "carol"]);
    assert_eq!(synced.group_names(ISSUE), [devs_group()]);
    Ok(())
}

#[tokio::test]
async fn groups_without_an_id_are_left_out() -> Result<()> {
    let fixture = setup().await?;
    add_role(&fixture, "10", &["alice"], &["", "devs"]);
    let (_, synced) = sync(&fixture, &HashMap::new()).await?;
    assert_eq!(synced.group_names(ISSUE), [devs_group()]);
    Ok(())
}

#[tokio::test]
async fn browse_permission_is_mapped_for_each_kind_of_holder() -> Result<()> {
    let fixture = setup().await?;
    let api = &fixture.mock_api;
    let group = |id: &str| JiraGroupRef {
        group_id: id.to_string(),
        name: id.to_string(),
    };
    *api.application_roles.lock().unwrap() = vec![
        JiraApplicationRole {
            key: "jira-software".to_string(),
            name: "Jira Software".to_string(),
            group_details: vec![group("software-users")],
        },
        JiraApplicationRole {
            key: "jira-servicedesk".to_string(),
            name: "Jira Service Management".to_string(),
            group_details: vec![group("agents")],
        },
        JiraApplicationRole {
            key: "jira-product-discovery".to_string(),
            name: "Jira Product Discovery".to_string(),
            group_details: vec![group("others")],
        },
    ];
    api.add_group("software-users", &["sam"]);
    api.add_group("agents", &["agnes"]);
    api.add_group("others", &["bob", "carol", "erin", "lead"]);

    let mut named_group = holder("group", Some("devs"));
    named_group.parameter = Some("Developers".to_string());
    let cases = [
        (holder("user", Some("erin")), vec!["erin"]),
        (named_group, vec!["bob", "carol"]),
        (holder("projectLead", None), vec!["lead"]),
        (
            holder("applicationRole", Some("jira-software")),
            vec!["sam"],
        ),
        (
            holder("applicationRole", None),
            vec!["agnes", "bob", "carol", "erin", "lead", "sam"],
        ),
        (holder("sd.customer.portal.only", None), vec![]),
    ];
    for (browse, expected) in cases {
        let holder_type = browse.holder_type.clone();
        set_browse(&fixture, "PROJ", vec![browse]);
        let (_, synced) = sync(&fixture, &HashMap::new()).await?;
        assert!(!synced.is_public(ISSUE), "{}", holder_type);
        assert_eq!(synced.readers(ISSUE), expected, "{}", holder_type);
    }

    set_browse(&fixture, "PROJ", vec![holder("anyone", None)]);
    let (_, synced) = sync(&fixture, &HashMap::new()).await?;
    assert!(synced.is_public(ISSUE));
    Ok(())
}

#[tokio::test]
async fn browse_permission_can_depend_on_the_issue() -> Result<()> {
    let fixture = setup().await?;
    set_browse(
        &fixture,
        "PROJ",
        vec![
            holder("reporter", None),
            holder("userCustomField", Some("customfield_1")),
        ],
    );
    let mut first = make_jira_issue("PROJ-1", "First", "PROJ");
    first.fields.reporter = Some(user("rita"));
    let mut second = make_jira_issue("PROJ-2", "Second", "PROJ");
    second.fields.extra_fields.insert(
        "customfield_1".to_string(),
        serde_json::json!([{"accountId": "uma"}, {"accountId": "vic"}]),
    );
    *fixture.mock_api.jira_issues.lock().unwrap() = vec![first, second];

    let (_, synced) = sync(&fixture, &HashMap::new()).await?;

    assert_eq!(synced.readers(ISSUE), ["rita"]);
    assert_eq!(synced.readers(SECOND), ["uma", "vic"]);
    Ok(())
}

#[tokio::test]
async fn project_with_unreadable_permissions_waits_while_others_sync() -> Result<()> {
    for failure in [
        "get_project_permission_scheme:SECRET",
        "get_jira_project_role_actors:30",
        "get_jira_users_bulk:sid",
    ] {
        let fixture = setup().await?;
        let api = &fixture.mock_api;
        add_project(&fixture, "SECRET", vec![holder("projectRole", Some("30"))]);
        add_role(&fixture, "30", &["sid"], &[]);
        api.jira_issues
            .lock()
            .unwrap()
            .push(make_jira_issue("SECRET-1", "Hidden", "SECRET"));
        let (before, _) = sync(&fixture, &HashMap::new()).await?;

        // The issue changes while the project can't be read.
        api.fail(failure);
        api.recently_updated
            .lock()
            .unwrap()
            .insert("SECRET-1".to_string());
        let (during, synced) = sync(&fixture, &before.indexed_projects).await?;
        assert!(synced.document_ids().is_empty(), "{}", failure);

        api.recover();
        api.recently_updated.lock().unwrap().clear();
        let (_, synced) = sync(&fixture, &during.indexed_projects).await?;
        assert_eq!(synced.document_ids(), ["jira_issue_SECRET_SECRET-1"]);
        assert_eq!(synced.readers("jira_issue_SECRET_SECRET-1"), ["sid"]);
    }
    Ok(())
}

#[tokio::test]
async fn sync_fails_if_no_project_can_be_read() -> Result<()> {
    let fixture = setup().await?;
    fixture.mock_api.fail("get_project_permission_scheme");
    assert!(sync(&fixture, &HashMap::new()).await.is_err());
    Ok(())
}

#[tokio::test]
async fn project_that_nobody_can_browse_has_no_readers() -> Result<()> {
    let fixture = setup().await?;
    let (first, _) = sync(&fixture, &HashMap::new()).await?;
    set_browse(&fixture, "PROJ", vec![]);
    let (_, synced) = sync(&fixture, &first.indexed_projects).await?;
    assert!(!synced.is_public(ISSUE));
    assert!(synced.readers(ISSUE).is_empty());
    Ok(())
}

#[tokio::test]
async fn issues_that_are_gone_are_removed_once_confirmed() -> Result<()> {
    let fixture = setup().await?;
    let api = &fixture.mock_api;
    add_project(&fixture, "OPS", vec![holder("user", Some("erin"))]);
    for key in ["PROJ-2", "PROJ-3"] {
        let issue = make_jira_issue(key, key, "PROJ");
        api.jira_issues.lock().unwrap().push(issue);
    }
    let (first, _) = sync(&fixture, &HashMap::new()).await?;

    // PROJ-2 is deleted and PROJ-3 moves to OPS, while PROJ can't be read.
    api.jira_issues.lock().unwrap().truncate(1);
    let moved = make_jira_issue("OPS-1", "PROJ-3", "OPS");
    api.jira_issues.lock().unwrap().push(moved);
    api.fail("get_project_permission_scheme:PROJ");
    api.fail("get_jira_issue_by_key:PROJ-2");
    let (second, synced) = sync(&fixture, &first.indexed_projects).await?;
    assert_eq!(synced.deleted, ["jira_issue_PROJ_PROJ-3"]);

    api.recover();
    let (third, synced) = sync(&fixture, &second.indexed_projects).await?;
    assert_eq!(synced.deleted, [SECOND]);

    let (_, synced) = sync(&fixture, &third.indexed_projects).await?;
    assert!(synced.deleted.is_empty());
    Ok(())
}

#[tokio::test]
async fn issues_of_a_project_that_is_no_longer_synced_are_removed() -> Result<()> {
    let fixture = setup().await?;
    add_project(&fixture, "OPS", vec![holder("user", Some("erin"))]);
    let (first, _) = sync(&fixture, &HashMap::new()).await?;

    let filters = ["OPS".to_string()];
    let (second, synced) =
        sync_with(&fixture, &first.indexed_projects, Some(&filters), false).await?;
    assert_eq!(synced.deleted, [ISSUE]);
    assert!(!second.indexed_projects.contains_key("PROJ"));

    // An empty answer isn't taken to mean that everything was deleted.
    fixture.mock_api.jira_projects.lock().unwrap().clear();
    assert!(sync(&fixture, &first.indexed_projects).await.is_err());
    Ok(())
}

#[tokio::test]
async fn full_sync_sends_every_issue_again() -> Result<()> {
    let fixture = setup().await?;
    let (first, _) = sync(&fixture, &HashMap::new()).await?;
    let (_, synced) = sync_with(&fixture, &first.indexed_projects, None, true).await?;
    assert_eq!(synced.document_ids(), [ISSUE]);
    Ok(())
}

#[tokio::test]
async fn changed_project_permissions_update_unchanged_issues() -> Result<()> {
    let fixture = setup().await?;
    let (first, _) = sync(&fixture, &HashMap::new()).await?;

    set_browse(&fixture, "PROJ", vec![holder("user", Some("erin"))]);
    let (second, synced) = sync(&fixture, &first.indexed_projects).await?;
    assert_eq!(synced.readers(ISSUE), ["erin"]);

    let (_, synced) = sync(&fixture, &second.indexed_projects).await?;
    assert!(synced.document_ids().is_empty());
    Ok(())
}

#[tokio::test]
async fn changes_sent_by_an_unfinished_sync_can_be_undone() -> Result<()> {
    let fixture = setup().await?;
    add_project(&fixture, "OPS", vec![holder("user", Some("erin"))]);
    let (first, _) = sync(&fixture, &HashMap::new()).await?;
    let before = vec![holder("projectRole", Some("10"))];

    let (_, synced) = without_checkpoint(&fixture, async || {
        set_browse(&fixture, "PROJ", vec![holder("user", Some("erin"))]);
        sync(&fixture, &first.indexed_projects).await
    })
    .await?;
    assert_eq!(synced.readers(ISSUE), ["erin"]);

    // Lost again, which must not make the next sync forget about it.
    set_browse(&fixture, "PROJ", before);
    for _ in 0..2 {
        let (_, synced) = without_checkpoint(&fixture, async || {
            sync(&fixture, &first.indexed_projects).await
        })
        .await?;
        assert_eq!(synced.readers(ISSUE), ["alice", "bob", "carol"]);
    }

    let filters = ["OPS".to_string()];
    let (_, synced) = sync(&fixture, &first.indexed_projects).await?;
    assert_eq!(synced.document_ids(), [ISSUE]);
    let (_, synced) = without_checkpoint(&fixture, async || {
        sync_with(&fixture, &first.indexed_projects, Some(&filters), false).await
    })
    .await?;
    assert_eq!(synced.deleted, [ISSUE]);
    let (last, synced) = sync(&fixture, &first.indexed_projects).await?;
    assert_eq!(synced.document_ids(), [ISSUE]);

    let mut indexed = last.indexed_projects;
    for _ in 0..3 {
        let (next, synced) = sync(&fixture, &indexed).await?;
        assert!(synced.document_ids().is_empty());
        indexed = next.indexed_projects;
    }
    Ok(())
}

#[tokio::test]
async fn issue_that_becomes_visible_is_indexed() -> Result<()> {
    let fixture = setup().await?;
    let (first, _) = sync(&fixture, &HashMap::new()).await?;

    let issue = make_jira_issue("PROJ-2", "Second", "PROJ");
    fixture.mock_api.jira_issues.lock().unwrap().push(issue);
    fixture.mock_api.fail("get_jira_issues:key IN (\"PROJ-2\")");
    let (second, synced) = sync(&fixture, &first.indexed_projects).await?;
    assert!(synced.document_ids().is_empty());

    fixture.mock_api.recover();
    let (third, synced) = sync(&fixture, &second.indexed_projects).await?;
    assert_eq!(synced.document_ids(), [SECOND]);

    let (_, synced) = sync(&fixture, &third.indexed_projects).await?;
    assert!(synced.document_ids().is_empty());
    Ok(())
}

#[tokio::test]
async fn projects_indexed_by_an_older_release_are_sent_again() -> Result<()> {
    let fixture = setup().await?;
    let checkpoint: AtlassianSyncCheckpoint = serde_json::from_value(serde_json::json!({
        "last_successful_sync_at": "2026-12-01T00:00:00Z",
    }))?;
    let (_, synced) = sync(&fixture, &checkpoint.jira_projects).await?;
    assert_eq!(synced.document_ids(), [ISSUE]);
    Ok(())
}

#[tokio::test]
async fn security_level_narrows_the_project_readers() -> Result<()> {
    let fixture = setup().await?;
    let mut issue = with_level(make_jira_issue("PROJ-1", "First", "PROJ"), "7");
    // rita reported the issue but can't browse the project.
    issue.fields.reporter = Some(user("rita"));
    issue.fields.assignee = Some(user("carol"));
    let open = make_jira_issue("PROJ-2", "Second", "PROJ");
    *fixture.mock_api.jira_issues.lock().unwrap() = vec![issue, open];
    set_level(
        &fixture,
        "7",
        vec![
            holder("user", Some("alice")),
            holder("user", Some("erin")),
            holder("reporter", None),
            holder("assignee", None),
        ],
    );

    let (_, synced) = sync(&fixture, &HashMap::new()).await?;

    assert_eq!(synced.readers(ISSUE), ["alice", "carol"]);
    assert_eq!(
        synced.group_names(ISSUE),
        [format!("jira-issue-viewers:{}:PROJ:level-7", SOURCE_ID)]
    );
    assert_eq!(synced.readers(SECOND), ["alice", "bob", "carol"]);
    Ok(())
}

#[tokio::test]
async fn security_level_members_stay_current() -> Result<()> {
    let fixture = setup().await?;
    let api = &fixture.mock_api;
    let mut issue = with_level(make_jira_issue("PROJ-1", "First", "PROJ"), "7");
    issue.fields.assignee = Some(user("carol"));
    *api.jira_issues.lock().unwrap() = vec![issue, make_jira_issue("PROJ-2", "Second", "PROJ")];
    set_level(&fixture, "7", vec![holder("user", Some("alice"))]);
    let (first, synced) = sync(&fixture, &HashMap::new()).await?;
    assert_eq!(synced.readers(ISSUE), ["alice"]);

    // Members that are the same for all issues only change the group.
    set_level(&fixture, "7", vec![holder("user", Some("bob"))]);
    let (second, synced) = sync(&fixture, &first.indexed_projects).await?;
    assert!(synced.document_ids().is_empty());
    let group = format!("jira-issue-viewers:{}:PROJ:level-7", SOURCE_ID);
    assert_eq!(synced.members(&group), ["bob"]);

    set_level(&fixture, "7", vec![]);
    let (_, synced) = sync(&fixture, &second.indexed_projects).await?;
    assert!(synced.memberships.contains_key(&group));
    assert!(synced.members(&group).is_empty());

    // The assignee is listed on the issue, so the issue is sent again, and once
    // more when carol leaves the project.
    set_level(&fixture, "7", vec![holder("assignee", None)]);
    let (third, synced) = sync(&fixture, &second.indexed_projects).await?;
    assert_eq!(synced.document_ids(), [ISSUE]);
    assert_eq!(synced.readers(ISSUE), ["carol"]);

    api.add_group("devs", &["bob"]);
    let (_, synced) = sync(&fixture, &third.indexed_projects).await?;
    assert_eq!(synced.document_ids(), [ISSUE]);
    assert!(synced.readers(ISSUE).is_empty());
    Ok(())
}

#[tokio::test]
async fn project_with_unreadable_security_levels_keeps_its_issues_until_the_next_sync() -> Result<()>
{
    for failure in [
        "get_project_issue_security_scheme:PROJ",
        "get_issue_security_level_members",
    ] {
        let fixture = setup().await?;
        let api = &fixture.mock_api;
        add_project(&fixture, "OPS", vec![holder("user", Some("erin"))]);
        let mut issue = with_level(make_jira_issue("PROJ-1", "First", "PROJ"), "7");
        issue.fields.assignee = Some(user("carol"));
        *api.jira_issues.lock().unwrap() = vec![issue];
        set_level(&fixture, "7", vec![holder("assignee", None)]);
        let (first, _) = sync(&fixture, &HashMap::new()).await?;

        api.fail(failure);
        api.recently_updated
            .lock()
            .unwrap()
            .insert("PROJ-1".to_string());
        let (second, synced) = sync(&fixture, &first.indexed_projects).await?;
        assert!(synced.document_ids().is_empty(), "{}", failure);

        api.recover();
        api.recently_updated.lock().unwrap().clear();
        let (_, synced) = sync(&fixture, &second.indexed_projects).await?;
        assert_eq!(synced.document_ids(), [ISSUE]);
        assert_eq!(synced.readers(ISSUE), ["carol"]);
    }
    Ok(())
}

#[tokio::test]
async fn issues_of_a_removed_security_level_follow_the_project_again() -> Result<()> {
    let fixture = setup().await?;
    let api = &fixture.mock_api;
    *api.jira_issues.lock().unwrap() =
        vec![with_level(make_jira_issue("PROJ-1", "First", "PROJ"), "7")];
    set_level(&fixture, "7", vec![holder("user", Some("alice"))]);
    let (first, synced) = sync(&fixture, &HashMap::new()).await?;
    assert_eq!(synced.readers(ISSUE), ["alice"]);

    // Jira doesn't count this as an update of the issue.
    api.security_schemes.lock().unwrap().clear();
    *api.jira_issues.lock().unwrap() = vec![make_jira_issue("PROJ-1", "First", "PROJ")];
    let (_, synced) = sync(&fixture, &first.indexed_projects).await?;
    assert_eq!(synced.readers(ISSUE), ["alice", "bob", "carol"]);
    Ok(())
}

#[tokio::test]
async fn issue_without_its_security_level_field_waits() -> Result<()> {
    let fixture = setup().await?;
    let mut issue = make_jira_issue("PROJ-1", "First", "PROJ");
    issue.fields.security = None;
    let open = make_jira_issue("PROJ-2", "Second", "PROJ");
    *fixture.mock_api.jira_issues.lock().unwrap() = vec![issue, open];
    set_level(&fixture, "7", vec![holder("user", Some("alice"))]);
    let (_, synced) = sync(&fixture, &HashMap::new()).await?;
    assert_eq!(synced.document_ids(), [SECOND]);
    Ok(())
}

#[tokio::test]
async fn people_without_access_to_jira_are_left_out() -> Result<()> {
    let fixture = setup().await?;
    let api = &fixture.mock_api;
    add_project(&fixture, "OPS", vec![holder("reporter", None)]);
    let mut reported = make_jira_issue("OPS-1", "Ops", "OPS");
    reported.fields.reporter = Some(user("rita"));
    api.jira_issues.lock().unwrap().push(reported);
    let (first, synced) = sync(&fixture, &HashMap::new()).await?;
    assert_eq!(synced.readers("jira_issue_OPS_OPS-1"), ["rita"]);

    api.without_app
        .lock()
        .unwrap()
        .extend(["alice", "bob", "rita"].map(String::from));
    let (_, synced) = sync(&fixture, &first.indexed_projects).await?;
    assert_eq!(synced.readers(ISSUE), ["carol"]);
    assert!(synced.readers("jira_issue_OPS_OPS-1").is_empty());

    api.fail("get_jira_application_roles");
    assert!(sync(&fixture, &first.indexed_projects).await.is_err());
    Ok(())
}

#[tokio::test]
async fn issues_follow_the_people_they_list_in_and_out_of_jira() -> Result<()> {
    let fixture = setup().await?;
    let api = &fixture.mock_api;
    let mut issue = with_level(make_jira_issue("PROJ-1", "First", "PROJ"), "7");
    issue.fields.assignee = Some(user("carol"));
    *api.jira_issues.lock().unwrap() = vec![issue];
    set_browse(&fixture, "PROJ", vec![holder("assignee", None)]);
    set_level(&fixture, "7", vec![holder("assignee", None)]);
    let (first, synced) = sync(&fixture, &HashMap::new()).await?;
    assert_eq!(synced.readers(ISSUE), ["carol"]);

    // Nobody lists frank.
    api.without_app.lock().unwrap().insert("frank".to_string());
    let (second, synced) = sync(&fixture, &first.indexed_projects).await?;
    assert!(synced.document_ids().is_empty());

    api.without_app.lock().unwrap().insert("carol".to_string());
    let (third, synced) = sync(&fixture, &second.indexed_projects).await?;
    assert_eq!(synced.document_ids(), [ISSUE]);
    assert!(synced.readers(ISSUE).is_empty());

    api.without_app.lock().unwrap().clear();
    let (fourth, synced) = sync(&fixture, &third.indexed_projects).await?;
    assert_eq!(synced.readers(ISSUE), ["carol"]);

    let (_, synced) = sync(&fixture, &fourth.indexed_projects).await?;
    assert!(synced.document_ids().is_empty());
    Ok(())
}

#[tokio::test]
async fn issue_that_a_full_read_misses_is_retried() -> Result<()> {
    let fixture = setup().await?;
    let api = &fixture.mock_api;
    let second = make_jira_issue("PROJ-2", "Second", "PROJ");
    api.jira_issues.lock().unwrap().push(second);
    api.missing_from_search
        .lock()
        .unwrap()
        .insert("PROJ-2".to_string());
    let (first, synced) = sync(&fixture, &HashMap::new()).await?;
    assert_eq!(synced.document_ids(), [ISSUE]);

    api.missing_from_search.lock().unwrap().clear();
    let (second, synced) = sync(&fixture, &first.indexed_projects).await?;
    assert_eq!(synced.document_ids(), [SECOND]);
    let (_, synced) = sync(&fixture, &second.indexed_projects).await?;
    assert!(synced.document_ids().is_empty());
    Ok(())
}

#[tokio::test]
async fn issues_added_by_an_unfinished_sync_are_removed_once_gone() -> Result<()> {
    let fixture = setup().await?;
    let api = &fixture.mock_api;
    let (first, _) = sync(&fixture, &HashMap::new()).await?;

    for indexed in [HashMap::new(), first.indexed_projects] {
        let second = make_jira_issue("PROJ-2", "Second", "PROJ");
        api.jira_issues.lock().unwrap().push(second);
        let (_, synced) =
            without_checkpoint(&fixture, async || sync(&fixture, &indexed).await).await?;
        assert!(synced.document_ids().contains(&SECOND));

        api.jira_issues.lock().unwrap().truncate(1);
        let (last, synced) = sync(&fixture, &indexed).await?;
        assert_eq!(synced.deleted, [SECOND]);
        let (_, synced) = sync(&fixture, &last.indexed_projects).await?;
        assert!(synced.deleted.is_empty());
    }
    Ok(())
}

#[tokio::test]
async fn only_the_issues_that_failed_are_retried() -> Result<()> {
    let fixture = setup().await?;
    let api = &fixture.mock_api;
    set_browse(
        &fixture,
        "PROJ",
        vec![holder("projectRole", Some("10")), holder("reporter", None)],
    );
    let mut failing = make_jira_issue("PROJ-1", "First", "PROJ");
    failing.fields.reporter = Some(user("rita"));
    *api.jira_issues.lock().unwrap() = vec![
        failing,
        make_jira_issue("PROJ-2", "Second", "PROJ"),
        make_jira_issue("PROJ-3", "Third", "PROJ"),
    ];
    api.fail("get_jira_users_bulk:rita");
    let unreadable = "PROJ-3".to_string();
    api.unreadable_issues.lock().unwrap().insert(unreadable);
    let (first, synced) = sync(&fixture, &HashMap::new()).await?;
    assert_eq!(synced.document_ids(), [SECOND]);

    let (second, synced) = sync(&fixture, &first.indexed_projects).await?;
    assert!(synced.document_ids().is_empty());

    api.recover();
    api.unreadable_issues.lock().unwrap().clear();
    let (third, synced) = sync(&fixture, &second.indexed_projects).await?;
    assert_eq!(synced.document_ids(), [ISSUE, "jira_issue_PROJ_PROJ-3"]);

    let (_, synced) = sync(&fixture, &third.indexed_projects).await?;
    assert!(synced.document_ids().is_empty());
    Ok(())
}

#[tokio::test]
async fn project_whose_updates_cant_be_searched_waits_while_others_sync() -> Result<()> {
    let fixture = setup().await?;
    let api = &fixture.mock_api;
    add_project(&fixture, "OPS", vec![holder("user", Some("erin"))]);
    let issue = make_jira_issue("OPS-1", "Ops", "OPS");
    api.jira_issues.lock().unwrap().push(issue);
    let (first, _) = sync(&fixture, &HashMap::new()).await?;

    api.recently_updated
        .lock()
        .unwrap()
        .extend(["PROJ-1", "OPS-1"].map(String::from));
    api.fail("get_jira_issues:updated >= \"-62m\"");
    api.fail("get_jira_issues:project = \"OPS\" AND updated >= \"-62m\"");
    let (second, synced) = sync(&fixture, &first.indexed_projects).await?;
    assert_eq!(synced.document_ids(), [ISSUE]);

    api.recover();
    api.recently_updated.lock().unwrap().clear();
    let (_, synced) = sync(&fixture, &second.indexed_projects).await?;
    assert_eq!(synced.document_ids(), ["jira_issue_OPS_OPS-1"]);

    api.fail("get_jira_issues");
    assert!(sync(&fixture, &first.indexed_projects).await.is_err());
    Ok(())
}

#[tokio::test]
async fn issue_restricted_to_roles_is_readable_by_those_roles() -> Result<()> {
    let fixture = setup().await?;
    add_role(&fixture, "20", &["bob", "erin"], &[]);
    let mut issue = make_jira_issue("PROJ-1", "First", "PROJ");
    issue.fields.issuerestriction = Some(JiraIssueRestriction {
        issuerestrictions: HashMap::from([(
            "projectrole".to_string(),
            vec![JiraIssueRestrictionHolder {
                id: "20".to_string(),
            }],
        )]),
    });
    let mut unsupported = make_jira_issue("PROJ-2", "Second", "PROJ");
    unsupported.fields.issuerestriction = Some(JiraIssueRestriction {
        issuerestrictions: HashMap::from([(
            "team".to_string(),
            vec![JiraIssueRestrictionHolder {
                id: "1".to_string(),
            }],
        )]),
    });
    *fixture.mock_api.jira_issues.lock().unwrap() = vec![issue, unsupported];

    let (first, synced) = sync(&fixture, &HashMap::new()).await?;
    assert_eq!(synced.readers(ISSUE), ["bob"]);
    assert!(!synced.is_public(SECOND));
    assert!(synced.readers(SECOND).is_empty());

    add_role(&fixture, "20", &["alice", "bob"], &[]);
    let (_, synced) = sync(&fixture, &first.indexed_projects).await?;
    assert!(synced.document_ids().is_empty());
    let group = format!("jira-issue-viewers:{}:PROJ:roles-20", SOURCE_ID);
    assert_eq!(synced.members(&group), ["alice", "bob"]);
    Ok(())
}

#[tokio::test]
async fn interrupted_first_sync_continues_after_its_finished_projects() -> Result<()> {
    let fixture = setup().await?;
    let api = &fixture.mock_api;
    add_project(&fixture, "OPS", vec![holder("user", Some("erin"))]);
    let issue = make_jira_issue("OPS-1", "Ops", "OPS");
    api.jira_issues.lock().unwrap().push(issue);
    let run = InterruptedSync::start(&fixture, AtlassianProduct::Jira).await?;
    let attempt = async || {
        run.attempt(&fixture, async |resolver, ctx, pending, checkpoint| {
            JiraProcessor::new(
                fixture.mock_api.clone(),
                fixture.sdk_client.clone(),
                resolver,
            )
            .sync_projects(
                &test_credentials(),
                ctx,
                pending,
                None,
                checkpoint.jira_projects,
                Utc::now() - Duration::hours(1),
                false,
            )
            .await?;
            Ok(())
        })
        .await
    };

    api.fail("get_jira_issues:project = \"OPS\"");
    let (saved, sent) = attempt().await?;
    assert_eq!(sent, [ISSUE]);
    assert_eq!(saved.jira_projects.keys().collect::<Vec<_>>(), ["PROJ"]);

    // An issue that the connector sees only now is sent later than the
    // checkpoint is saved, so it must not count as indexed there.
    let issue = make_jira_issue("PROJ-2", "Second", "PROJ");
    api.jira_issues.lock().unwrap().push(issue);
    api.recover();
    let (saved, sent) = attempt().await?;
    assert_eq!(sent, ["jira_issue_OPS_OPS-1", SECOND]);
    assert!(!saved.jira_projects["PROJ"].issues.contains("PROJ-2"));
    Ok(())
}

#[tokio::test]
async fn long_comment_threads_are_read_in_full() -> Result<()> {
    let fixture = setup().await?;
    let api = &fixture.mock_api;
    let comments: Vec<serde_json::Value> = (1..=70)
        .map(|n| {
            json!({
                "id": n.to_string(),
                "body": {"type": "doc", "version": 1, "content": [
                    {"type": "text", "text": format!("comment-{}.", n)},
                ]},
                "created": "2024-01-01T10:00:00.000+0000",
                "updated": "2024-01-01T10:00:00.000+0000",
                "visibility": (n == 69).then(|| json!({"type": "role", "value": "Admins"})),
            })
        })
        .collect();
    api.jira_issues.lock().unwrap()[0].fields.comment = Some(serde_json::from_value(
        json!({"total": 70, "comments": comments}),
    )?);

    api.fail("get_jira_comments");
    let (first, synced) = sync(&fixture, &HashMap::new()).await?;
    let text = synced.text(&fixture, ISSUE).await?;
    assert!(text.contains("comment-20.") && !text.contains("comment-21."));

    api.recover();
    let (second, synced) = sync(&fixture, &first.indexed_projects).await?;
    let text = synced.text(&fixture, ISSUE).await?;
    for n in (1..=70).filter(|n| *n != 69) {
        assert_eq!(text.matches(&format!("comment-{}.", n)).count(), 1, "{n}");
    }
    assert!(!text.contains("comment-69."));

    let (_, synced) = sync(&fixture, &second.indexed_projects).await?;
    assert!(synced.document_ids().is_empty());
    Ok(())
}
