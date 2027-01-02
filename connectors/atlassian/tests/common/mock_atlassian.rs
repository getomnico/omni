use anyhow::{Result, anyhow};
use async_trait::async_trait;
use futures::stream::Stream;
use std::collections::{HashMap, HashSet};
use std::pin::Pin;
use std::sync::Mutex;

use omni_atlassian_connector::AtlassianApi;
use omni_atlassian_connector::AtlassianCredentials;
use omni_atlassian_connector::access::Principals;
use omni_atlassian_connector::client::{NotFound, Refused};
use omni_atlassian_connector::models::{
    AtlassianUserBulkItem, ConfluenceAccessClass, ConfluenceContentParent, ConfluenceContentRef,
    ConfluencePage, ConfluenceSpace, ConfluenceSpacePermission, JiraApplicationRole, JiraComments,
    JiraField, JiraFoundIssue, JiraGroupRef, JiraIssue, JiraPermissionSchemeResponse,
    JiraRoleActorsResponse, JiraSearchResponse, JiraSecurityLevelMember, JiraSecurityScheme,
};

const PEOPLE: &[&str] = &[
    "alice",
    "bob",
    "carol",
    "dave",
    "erin",
    "frank",
    "lead",
    "rita",
    "sid",
    "uma",
    "vic",
    "app-robot",
];
const APP_USERS: &str = "app-users";

#[derive(Debug, Clone)]
pub struct MethodCall {
    pub method: String,
    pub args: Vec<String>,
}

#[derive(Default)]
pub struct MockAtlassianApi {
    pub spaces: Mutex<Vec<ConfluenceSpace>>,
    pub pages: Mutex<Vec<ConfluencePage>>,
    pub space_permissions: Mutex<HashMap<String, Vec<ConfluenceSpacePermission>>>,
    /// View restrictions by content id.
    pub restrictions: Mutex<HashMap<String, Principals>>,
    /// Parents of folders and other content that isn't a page.
    pub content_parents: Mutex<HashMap<String, ConfluenceContentParent>>,
    pub jira_projects: Mutex<Vec<serde_json::Value>>,
    pub jira_issues: Mutex<Vec<JiraIssue>>,
    /// Keys of the issues that a search by update time finds.
    pub recently_updated: Mutex<HashSet<String>>,
    /// Keys of issues that exist but that no search finds.
    pub missing_from_search: Mutex<HashSet<String>>,
    /// Keys of issues that a search returns in an unknown form.
    pub unreadable_issues: Mutex<HashSet<String>>,
    pub jira_fields: Mutex<Vec<JiraField>>,
    pub permission_schemes: Mutex<HashMap<String, JiraPermissionSchemeResponse>>,
    pub role_actors: Mutex<HashMap<String, JiraRoleActorsResponse>>,
    pub application_roles: Mutex<Vec<JiraApplicationRole>>,
    /// Security schemes by project key.
    pub security_schemes: Mutex<HashMap<String, JiraSecurityScheme>>,
    /// Security level members by level id.
    pub security_level_members: Mutex<HashMap<String, Vec<JiraSecurityLevelMember>>>,
    pub group_members: Mutex<HashMap<String, Vec<String>>>,
    pub access_groups: Mutex<HashMap<ConfluenceAccessClass, Vec<String>>>,
    /// Emails in the organization's directory, by account id.
    pub org_users: Mutex<HashMap<String, String>>,
    /// Accounts whose email the site doesn't show.
    pub hidden_emails: Mutex<HashSet<String>>,
    /// People who can't use the app. Everyone in PEOPLE can, unless a test sets
    /// up the groups that give access.
    pub without_app: Mutex<HashSet<String>>,
    /// Calls that fail, as "method" or "method:first argument".
    pub failing: Mutex<HashSet<String>>,
    /// Calls that Atlassian refuses the credentials for.
    pub refused: Mutex<HashSet<String>>,
    /// Pages that someone edits after they were listed.
    pub edited_during_sync: Mutex<HashSet<String>>,
    pub calls: Mutex<Vec<MethodCall>>,
}

impl MockAtlassianApi {
    fn members(&self, group_id: &str) -> Vec<String> {
        if group_id == APP_USERS {
            let without_app = self.without_app.lock().unwrap();
            let people = PEOPLE.iter().map(|id| id.to_string());
            return people.filter(|id| !without_app.contains(id)).collect();
        }
        let groups = self.group_members.lock().unwrap();
        groups.get(group_id).cloned().unwrap_or_default()
    }

    fn users_bulk(&self, account_ids: &[String]) -> Vec<AtlassianUserBulkItem> {
        account_ids
            .iter()
            .map(|id| AtlassianUserBulkItem {
                account_id: id.clone(),
                email_address: (!self.hidden_emails.lock().unwrap().contains(id))
                    .then(|| format!("{}@Example.com", id)),
                display_name: Some(format!("Name of {}", id)),
                account_type: Some(
                    if id.starts_with("app-") {
                        "app"
                    } else {
                        "atlassian"
                    }
                    .to_string(),
                ),
                active: Some(true),
            })
            .collect()
    }

    fn call(&self, method: &str, args: &[&str]) -> Result<()> {
        self.calls.lock().unwrap().push(MethodCall {
            method: method.to_string(),
            args: args.iter().map(|arg| arg.to_string()).collect(),
        });
        if self.refused.lock().unwrap().contains(method) {
            return Err(Refused("HTTP 401".to_string()).into());
        }
        let failing = self.failing.lock().unwrap();
        let with_arg = args.first().map(|arg| format!("{}:{}", method, arg));
        if failing.contains(method) || with_arg.is_some_and(|call| failing.contains(&call)) {
            return Err(anyhow!("{} {:?} is unavailable", method, args));
        }
        Ok(())
    }

    pub fn get_calls_for(&self, method: &str) -> Vec<MethodCall> {
        self.calls
            .lock()
            .unwrap()
            .iter()
            .filter(|c| c.method == method)
            .cloned()
            .collect()
    }

    pub fn add_group(&self, id: &str, members: &[&str]) {
        let members = members.iter().map(|id| id.to_string()).collect();
        self.group_members
            .lock()
            .unwrap()
            .insert(id.to_string(), members);
    }

    pub fn restrict(&self, content_id: &str, viewers: Principals) {
        self.restrictions
            .lock()
            .unwrap()
            .insert(content_id.to_string(), viewers);
    }

    pub fn fail(&self, call: &str) {
        self.failing.lock().unwrap().insert(call.to_string());
    }

    pub fn refuse(&self, method: &str) {
        self.refused.lock().unwrap().insert(method.to_string());
    }

    pub fn recover(&self) {
        self.failing.lock().unwrap().clear();
        self.refused.lock().unwrap().clear();
    }
}

#[async_trait]
impl AtlassianApi for MockAtlassianApi {
    fn get_confluence_pages<'a>(
        &'a self,
        _creds: &'a AtlassianCredentials,
        space_id: &'a str,
    ) -> Pin<Box<dyn Stream<Item = Result<ConfluencePage>> + Send + 'a>> {
        if let Err(e) = self.call("get_confluence_pages", &[space_id]) {
            return Box::pin(futures::stream::iter([Err(e)]));
        }
        let pages: Vec<Result<ConfluencePage>> = self
            .pages
            .lock()
            .unwrap()
            .iter()
            .filter(|page| page.space_id == space_id)
            .cloned()
            .map(|mut page| {
                page.body = None;
                Ok(page)
            })
            .collect();
        Box::pin(futures::stream::iter(pages))
    }

    async fn get_confluence_spaces(
        &self,
        _creds: &AtlassianCredentials,
    ) -> Result<Vec<ConfluenceSpace>> {
        self.call("get_confluence_spaces", &[])?;
        Ok(self.spaces.lock().unwrap().clone())
    }

    async fn get_confluence_pages_with_body(
        &self,
        _creds: &AtlassianCredentials,
        page_ids: &[String],
    ) -> Result<Vec<ConfluencePage>> {
        let ids: Vec<&str> = page_ids.iter().map(String::as_str).collect();
        self.call("get_confluence_pages_with_body", &ids)?;
        let pages = self.pages.lock().unwrap();
        let wanted = pages.iter().filter(|page| page_ids.contains(&page.id));
        let edited = self.edited_during_sync.lock().unwrap();
        Ok(wanted
            .cloned()
            .map(|mut page| {
                page.version.number += i32::from(edited.contains(&page.id));
                page
            })
            .collect())
    }

    async fn get_confluence_page_by_id(
        &self,
        _creds: &AtlassianCredentials,
        page_id: &str,
    ) -> Result<Option<ConfluencePage>> {
        self.call("get_confluence_page_by_id", &[page_id])?;
        let pages = self.pages.lock().unwrap();
        Ok(pages.iter().find(|page| page.id == page_id).cloned())
    }

    async fn get_jira_issues(
        &self,
        _creds: &AtlassianCredentials,
        jql: &str,
        _max_results: u32,
        _next_page_token: Option<&str>,
        _fields: &[String],
    ) -> Result<JiraSearchResponse> {
        self.call("get_jira_issues", &[jql])?;
        let recently_updated = self.recently_updated.lock().unwrap();
        let missing = self.missing_from_search.lock().unwrap();
        let unreadable = self.unreadable_issues.lock().unwrap();
        let issues = self
            .jira_issues
            .lock()
            .unwrap()
            .iter()
            .filter(|issue| !missing.contains(&issue.key))
            .filter(|issue| {
                !jql.starts_with("project = ")
                    || jql.contains(&format!("\"{}\"", issue.fields.project.key))
            })
            .filter(|issue| !jql.contains("updated >=") || recently_updated.contains(&issue.key))
            .filter(|issue| {
                !jql.starts_with("key IN") || jql.contains(&format!("\"{}\"", issue.key))
            })
            .filter(|issue| {
                !jql.contains("level IS NOT EMPTY")
                    || matches!(issue.fields.security, Some(Some(_)))
            })
            .cloned()
            .map(|mut issue| {
                if let Some(found) = &mut issue.fields.comment {
                    found.comments.truncate(20);
                }
                issue
            })
            .map(|issue| match unreadable.contains(&issue.key) {
                true => JiraFoundIssue::Unreadable {
                    key: issue.key,
                    project_key: issue.fields.project.key,
                    error: "unknown form".to_string(),
                },
                false => JiraFoundIssue::Readable(Box::new(issue)),
            })
            .collect();
        Ok(JiraSearchResponse {
            issues,
            is_last: true,
            next_page_token: None,
        })
    }

    async fn get_jira_issue_by_key(
        &self,
        _creds: &AtlassianCredentials,
        issue_key: &str,
        _fields: &[String],
    ) -> Result<JiraIssue> {
        self.call("get_jira_issue_by_key", &[issue_key])?;
        let issues = self.jira_issues.lock().unwrap();
        let issue = issues.iter().find(|issue| issue.key == issue_key).cloned();
        issue.ok_or_else(|| NotFound(issue_key.to_string()).into())
    }

    async fn get_jira_comments(
        &self,
        _creds: &AtlassianCredentials,
        issue_key: &str,
        start_at: usize,
    ) -> Result<JiraComments> {
        self.call("get_jira_comments", &[issue_key, &start_at.to_string()])?;
        let issues = self.jira_issues.lock().unwrap();
        let issue = issues.iter().find(|issue| issue.key == issue_key).unwrap();
        let found = issue.fields.comment.clone().unwrap();
        let comments = found.comments.into_iter().skip(start_at).take(30).collect();
        Ok(JiraComments {
            comments,
            total: found.total,
        })
    }

    async fn get_jira_issue_keys(
        &self,
        _creds: &AtlassianCredentials,
        project_key: &str,
    ) -> Result<HashSet<String>> {
        self.call("get_jira_issue_keys", &[project_key])?;
        let issues = self.jira_issues.lock().unwrap();
        Ok(issues
            .iter()
            .filter(|issue| issue.fields.project.key == project_key)
            .map(|issue| issue.key.clone())
            .collect())
    }

    async fn get_jira_fields(&self, _creds: &AtlassianCredentials) -> Result<Vec<JiraField>> {
        self.call("get_jira_fields", &[])?;
        Ok(self.jira_fields.lock().unwrap().clone())
    }

    async fn get_jira_projects(
        &self,
        _creds: &AtlassianCredentials,
        _expand: &[&str],
    ) -> Result<Vec<serde_json::Value>> {
        self.call("get_jira_projects", &[])?;
        Ok(self.jira_projects.lock().unwrap().clone())
    }

    async fn get_confluence_space_permissions(
        &self,
        _creds: &AtlassianCredentials,
        space_id: &str,
    ) -> Result<Vec<ConfluenceSpacePermission>> {
        self.call("get_confluence_space_permissions", &[space_id])?;
        let permissions = self.space_permissions.lock().unwrap();
        Ok(permissions.get(space_id).cloned().unwrap_or_default())
    }

    async fn get_confluence_access_groups(
        &self,
        _creds: &AtlassianCredentials,
        class: ConfluenceAccessClass,
    ) -> Result<Vec<String>> {
        self.call("get_confluence_access_groups", &[class.access_type()])?;
        let groups = self.access_groups.lock().unwrap();
        Ok(match (groups.get(&class), class) {
            (Some(groups), _) => groups.clone(),
            (None, ConfluenceAccessClass::LicensedUsers) => vec![APP_USERS.to_string()],
            (None, ConfluenceAccessClass::ProductAdmins) => vec![],
        })
    }

    async fn get_confluence_group_members(
        &self,
        _creds: &AtlassianCredentials,
        group_id: &str,
    ) -> Result<Vec<String>> {
        self.call("get_confluence_group_members", &[group_id])?;
        Ok(self.members(group_id))
    }

    async fn get_jira_group_members(
        &self,
        _creds: &AtlassianCredentials,
        group_id: &str,
    ) -> Result<Vec<String>> {
        self.call("get_jira_group_members", &[group_id])?;
        Ok(self.members(group_id))
    }

    async fn get_jira_project_role_actors(
        &self,
        _creds: &AtlassianCredentials,
        _project_key: &str,
        role_id: &str,
    ) -> Result<JiraRoleActorsResponse> {
        self.call("get_jira_project_role_actors", &[role_id])?;
        let actors = self.role_actors.lock().unwrap();
        let role = actors.get(role_id).cloned();
        role.ok_or_else(|| anyhow!("Role not found"))
    }

    async fn get_jira_users_bulk(
        &self,
        _creds: &AtlassianCredentials,
        account_ids: &[String],
    ) -> Result<Vec<AtlassianUserBulkItem>> {
        let ids: Vec<&str> = account_ids.iter().map(String::as_str).collect();
        self.call("get_jira_users_bulk", &ids)?;
        Ok(self.users_bulk(account_ids))
    }

    async fn get_confluence_users_bulk(
        &self,
        _creds: &AtlassianCredentials,
        account_ids: &[String],
    ) -> Result<Vec<AtlassianUserBulkItem>> {
        let ids: Vec<&str> = account_ids.iter().map(String::as_str).collect();
        self.call("get_confluence_users_bulk", &ids)?;
        Ok(self.users_bulk(account_ids))
    }

    async fn get_confluence_content_viewers(
        &self,
        _creds: &AtlassianCredentials,
        content: &ConfluenceContentRef,
    ) -> Result<Option<Principals>> {
        self.call("get_confluence_content_viewers", &[&content.id])?;
        Ok(self.restrictions.lock().unwrap().get(&content.id).cloned())
    }

    async fn get_confluence_space_page_viewers(
        &self,
        _creds: &AtlassianCredentials,
        space_key: &str,
    ) -> Result<HashMap<String, Option<Principals>>> {
        self.call("get_confluence_space_page_viewers", &[space_key])?;
        let spaces = self.spaces.lock().unwrap();
        let space = spaces.iter().find(|space| space.key == space_key);
        let space_id = &space.ok_or_else(|| anyhow!("Space not found"))?.id;
        let restrictions = self.restrictions.lock().unwrap();
        let pages = self.pages.lock().unwrap();
        Ok(pages
            .iter()
            .filter(|page| &page.space_id == space_id)
            .map(|page| (page.id.clone(), restrictions.get(&page.id).cloned()))
            .collect())
    }

    async fn get_confluence_content_parent(
        &self,
        _creds: &AtlassianCredentials,
        content: &ConfluenceContentRef,
    ) -> Result<ConfluenceContentParent> {
        self.call("get_confluence_content_parent", &[&content.id])?;
        let parents = self.content_parents.lock().unwrap();
        let parent = parents.get(&content.id).cloned();
        parent.ok_or_else(|| anyhow!("Content not found"))
    }

    async fn get_project_issue_security_scheme(
        &self,
        _creds: &AtlassianCredentials,
        project_key: &str,
    ) -> Result<Option<JiraSecurityScheme>> {
        self.call("get_project_issue_security_scheme", &[project_key])?;
        let schemes = self.security_schemes.lock().unwrap();
        Ok(schemes.get(project_key).cloned())
    }

    async fn get_issue_security_level_members(
        &self,
        _creds: &AtlassianCredentials,
        _scheme_id: i64,
        level_id: &str,
    ) -> Result<Vec<JiraSecurityLevelMember>> {
        self.call("get_issue_security_level_members", &[level_id])?;
        let members = self.security_level_members.lock().unwrap();
        match members.get(level_id) {
            Some(members) if !members.is_empty() => Ok(members.clone()),
            _ => Err(NotFound(level_id.to_string()).into()),
        }
    }

    async fn get_project_permission_scheme(
        &self,
        _creds: &AtlassianCredentials,
        project_key: &str,
    ) -> Result<JiraPermissionSchemeResponse> {
        self.call("get_project_permission_scheme", &[project_key])?;
        let schemes = self.permission_schemes.lock().unwrap();
        let scheme = schemes.get(project_key).cloned();
        scheme.ok_or_else(|| anyhow!("Permission scheme not found"))
    }

    async fn get_jira_application_roles(
        &self,
        _creds: &AtlassianCredentials,
    ) -> Result<Vec<JiraApplicationRole>> {
        self.call("get_jira_application_roles", &[])?;
        let roles = self.application_roles.lock().unwrap().clone();
        if !roles.is_empty() {
            return Ok(roles);
        }
        Ok(vec![JiraApplicationRole {
            key: "jira-software".to_string(),
            name: "Jira Software".to_string(),
            group_details: vec![JiraGroupRef {
                group_id: APP_USERS.to_string(),
                name: APP_USERS.to_string(),
            }],
        }])
    }

    async fn check_org_user_directory(&self, _creds: &AtlassianCredentials) -> Result<()> {
        self.call("check_org_user_directory", &[])
    }

    async fn get_org_user_directory(
        &self,
        _creds: &AtlassianCredentials,
    ) -> Result<HashMap<String, String>> {
        self.call("get_org_user_directory", &[])?;
        Ok(self.org_users.lock().unwrap().clone())
    }
}
