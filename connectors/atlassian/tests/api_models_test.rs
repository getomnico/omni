//! Responses as Atlassian's API reference documents them.

use anyhow::Result;
use omni_atlassian_connector::models::{
    AtlassianUserBulkItem, ConfluenceContentParent, ConfluenceContentType,
    ConfluenceGetSpacesResponse, ConfluencePage, ConfluencePageStatus, ConfluenceUserBulkItem,
    JiraFoundIssue, JiraIssue, JiraSearchResponse, JiraSecurityLevelMembersResponse,
    JiraSecurityScheme,
};
use serde_json::json;

#[test]
fn next_cursor_comes_from_the_next_link() -> Result<()> {
    let response: ConfluenceGetSpacesResponse = serde_json::from_value(json!({
        "results": [],
        "_links": {
            "next": "/wiki/api/v2/spaces?limit=250&cursor=eyJpZCI6MX0%3D",
            "base": "https://example.atlassian.net/wiki",
        },
    }))?;
    let cursor = response.links.unwrap().next_cursor()?;
    assert_eq!(cursor.as_deref(), Some("eyJpZCI6MX0="));

    let last: ConfluenceGetSpacesResponse =
        serde_json::from_value(json!({"results": [], "_links": {"base": "x"}}))?;
    assert_eq!(last.links.unwrap().next_cursor()?, None);
    Ok(())
}

#[test]
fn parent_needs_a_known_type() -> Result<()> {
    let parent: ConfluenceContentParent =
        serde_json::from_value(json!({"id": "2", "parentId": "1", "parentType": "folder"}))?;
    let parent = parent.to_ref()?.unwrap();
    assert_eq!(parent.content_type, ConfluenceContentType::Folder);

    let untyped: ConfluenceContentParent =
        serde_json::from_value(json!({"parentId": "1", "parentType": null}))?;
    assert!(untyped.to_ref().is_err());
    Ok(())
}

#[test]
fn security_scheme_and_members_parse() -> Result<()> {
    let scheme: JiraSecurityScheme = serde_json::from_value(json!({
        "id": 10000,
        "name": "Default",
        "defaultSecurityLevelId": 10021,
        "levels": [{"id": "10021", "name": "Reporter Only"}],
    }))?;
    assert_eq!(scheme.levels[0].id, "10021");

    let members: JiraSecurityLevelMembersResponse = serde_json::from_value(json!({
        "isLast": true,
        "values": [
            {
                "id": "10000",
                "issueSecurityLevelId": "10021",
                "holder": {
                    "type": "user",
                    "user": {"accountId": "5b10a2844c20165700ede21g", "displayName": "Mia"},
                },
            },
            {
                "id": "10001",
                "issueSecurityLevelId": "10021",
                "holder": {
                    "expand": "group",
                    "type": "group",
                    "parameter": "admins",
                    "value": "276f955c-63d7-42c8-9520-92d01dca0625",
                },
            },
        ],
    }))?;
    let user = members.values[0].holder.user.as_ref().unwrap();
    assert_eq!(user.account_id, "5b10a2844c20165700ede21g");
    assert_eq!(
        members.values[1].holder.identifier(),
        Some("276f955c-63d7-42c8-9520-92d01dca0625")
    );
    Ok(())
}

#[test]
fn comments_with_their_own_audience_stay_out_of_the_text() -> Result<()> {
    let comment = |text: &str, visibility: serde_json::Value| {
        json!({
            "id": "1",
            "author": {"accountId": "a", "displayName": "Mia"},
            "body": {"type": "doc", "version": 1, "content": [{"type": "text", "text": text}]},
            "created": "2024-01-01T10:00:00.000+0000",
            "updated": "2024-01-01T10:00:00.000+0000",
            "visibility": visibility,
        })
    };
    let issue: JiraIssue = serde_json::from_value(json!({
        "id": "1",
        "key": "PROJ-1",
        "self": "https://example.atlassian.net/rest/api/3/issue/1",
        "fields": {
            "summary": "Summary",
            "issuetype": {"id": "1", "name": "Bug"},
            "status": {
                "id": "1",
                "name": "Open",
                "statusCategory": {"id": 1, "name": "New", "key": "new", "colorName": "blue"},
            },
            "project": {"id": "1", "key": "PROJ", "name": "Project"},
            "created": "2024-01-01T10:00:00.000+0000",
            "updated": "2024-01-01T10:00:00.000+0000",
            "comment": {
                "total": 2,
                "comments": [
                    comment("for everyone", json!(null)),
                    comment("for admins", json!({"type": "role", "value": "Administrators"})),
                ],
            },
        },
    }))?;
    let content = issue.to_document_content();
    assert!(content.contains("for everyone"));
    assert!(!content.contains("for admins"));
    Ok(())
}

#[test]
fn one_issue_of_an_unknown_form_leaves_the_others_readable() -> Result<()> {
    let found: JiraSearchResponse = serde_json::from_value(json!({
        "issues": [{"id": "1", "key": "PROJ-1", "fields": {"project": {"key": "PROJ"}}}],
        "isLast": true,
    }))?;
    assert!(matches!(
        &found.issues[..],
        [JiraFoundIssue::Unreadable { key, project_key, .. }]
            if key == "PROJ-1" && project_key == "PROJ"
    ));
    Ok(())
}

#[test]
fn page_of_an_unknown_status_or_parent_type_parses() -> Result<()> {
    let page: ConfluencePage = serde_json::from_value(json!({
        "id": "1",
        "status": "new-status",
        "title": "Page",
        "spaceId": "100",
        "parentId": "2",
        "parentType": "new-type",
        "authorId": "alice",
        "createdAt": "2026-12-01T00:00:00Z",
        "version": {
            "createdAt": "2026-12-01T00:00:00Z",
            "message": "",
            "number": 1,
            "minorEdit": false,
            "authorId": "alice",
        },
        "_links": {"webui": "/a", "editui": "/b", "tinyui": "/c"},
    }))?;
    assert_eq!(page.status, ConfluencePageStatus::Unknown);
    // The page's readers then can't be worked out, as its parent is unknown.
    let parent = ConfluenceContentParent {
        parent_id: page.parent_id,
        parent_type: page.parent_type,
    };
    assert!(parent.to_ref().is_err());
    Ok(())
}

#[test]
fn hidden_confluence_email_counts_as_missing() -> Result<()> {
    let user = |email: &str, status: &str| -> Result<AtlassianUserBulkItem> {
        let user: ConfluenceUserBulkItem = serde_json::from_value(json!({
            "accountId": "a",
            "email": email,
            "displayName": "Ann",
            "accountType": "atlassian",
            "accountStatus": status,
        }))?;
        Ok(user.into())
    };
    assert_eq!(user("", "active")?.email_address, None);
    assert_eq!(user("a@b.c", "active")?.active, Some(true));
    assert_eq!(user("a@b.c", "closed")?.active, Some(false));
    Ok(())
}
