use anyhow::{Result, anyhow};
use async_trait::async_trait;
use futures::stream::Stream;
use omni_connector_sdk::{RateLimiter, RetryableError};
use reqwest::{Client, Response, StatusCode};
use serde::de::DeserializeOwned;
use std::pin::Pin;
use std::time::Duration;
use tracing::debug;

use crate::access::Principals;
use crate::auth::AtlassianCredentials;
use crate::models::{
    AtlassianUserBulkItem, AtlassianUserBulkResponse, ConfluenceAccessClass,
    ConfluenceContentParent, ConfluenceContentPermissionsResponse, ConfluenceContentPrincipalType,
    ConfluenceContentRef, ConfluenceContentType, ConfluenceGetPagesResponse,
    ConfluenceGetSpacesResponse, ConfluenceGroupMembersResponse, ConfluenceGroupsResponse,
    ConfluencePage, ConfluenceResponseLinks, ConfluenceRestrictionSearchResponse,
    ConfluenceRestrictionState, ConfluenceRestrictionStateResponse, ConfluenceSpace,
    ConfluenceSpacePermission, ConfluenceSpacePermissionsResponse, ConfluenceUserBulkResponse,
    JiraApplicationRole, JiraComments, JiraField, JiraGroupMembersResponse, JiraIssue,
    JiraIssueKeysResponse, JiraPermissionSchemeResponse, JiraRoleActorsResponse,
    JiraSearchResponse, JiraSecurityLevelMember, JiraSecurityLevelMembersResponse,
    JiraSecurityScheme, OrgUserSearch, OrgUserSearchResponse, OrgUserStatus,
};
use std::collections::{HashMap, HashSet};

#[async_trait]
pub trait AtlassianApi: Send + Sync {
    fn get_confluence_pages<'a>(
        &'a self,
        creds: &'a AtlassianCredentials,
        space_id: &'a str,
    ) -> Pin<Box<dyn Stream<Item = Result<ConfluencePage>> + Send + 'a>>;

    /// Leaves out pages that don't exist or that the connector may not open.
    async fn get_confluence_pages_with_body(
        &self,
        creds: &AtlassianCredentials,
        page_ids: &[String],
    ) -> Result<Vec<ConfluencePage>>;

    async fn get_confluence_spaces(
        &self,
        creds: &AtlassianCredentials,
    ) -> Result<Vec<ConfluenceSpace>>;

    /// Returns Ok(None) when the page doesn't exist or the connector may not
    /// open it.
    async fn get_confluence_page_by_id(
        &self,
        creds: &AtlassianCredentials,
        page_id: &str,
    ) -> Result<Option<ConfluencePage>>;

    async fn get_jira_issues(
        &self,
        creds: &AtlassianCredentials,
        jql: &str,
        max_results: u32,
        next_page_token: Option<&str>,
        fields: &[String],
    ) -> Result<JiraSearchResponse>;

    async fn get_jira_issue_by_key(
        &self,
        creds: &AtlassianCredentials,
        issue_key: &str,
        fields: &[String],
    ) -> Result<JiraIssue>;

    /// One page of an issue's comments, oldest first.
    async fn get_jira_comments(
        &self,
        creds: &AtlassianCredentials,
        issue_key: &str,
        start_at: usize,
    ) -> Result<JiraComments>;

    /// Keys of all issues of a project that the connector can see.
    async fn get_jira_issue_keys(
        &self,
        creds: &AtlassianCredentials,
        project_key: &str,
    ) -> Result<HashSet<String>>;

    async fn get_jira_fields(&self, creds: &AtlassianCredentials) -> Result<Vec<JiraField>>;

    async fn get_jira_projects(
        &self,
        creds: &AtlassianCredentials,
        expand: &[&str],
    ) -> Result<Vec<serde_json::Value>>;

    async fn get_confluence_space_permissions(
        &self,
        creds: &AtlassianCredentials,
        space_id: &str,
    ) -> Result<Vec<ConfluenceSpacePermission>>;

    /// Ids of the groups that give this access to Confluence.
    async fn get_confluence_access_groups(
        &self,
        creds: &AtlassianCredentials,
        class: ConfluenceAccessClass,
    ) -> Result<Vec<String>>;

    async fn get_confluence_group_members(
        &self,
        creds: &AtlassianCredentials,
        group_id: &str,
    ) -> Result<Vec<String>>;

    async fn get_jira_group_members(
        &self,
        creds: &AtlassianCredentials,
        group_id: &str,
    ) -> Result<Vec<String>>;

    async fn get_jira_project_role_actors(
        &self,
        creds: &AtlassianCredentials,
        project_key: &str,
        role_id: &str,
    ) -> Result<JiraRoleActorsResponse>;

    async fn get_jira_users_bulk(
        &self,
        creds: &AtlassianCredentials,
        account_ids: &[String],
    ) -> Result<Vec<AtlassianUserBulkItem>>;

    async fn get_confluence_users_bulk(
        &self,
        creds: &AtlassianCredentials,
        account_ids: &[String],
    ) -> Result<Vec<AtlassianUserBulkItem>>;

    /// Returns who may view a content item according to the restrictions set
    /// on the item itself, or Ok(None) when it has none. Restrictions of its
    /// parents are not included.
    async fn get_confluence_content_viewers(
        &self,
        creds: &AtlassianCredentials,
        content: &ConfluenceContentRef,
    ) -> Result<Option<Principals>>;

    /// Same as [`Self::get_confluence_content_viewers`] for all pages in a
    /// space at once, by page id. Leaves out pages it can't describe fully.
    async fn get_confluence_space_page_viewers(
        &self,
        creds: &AtlassianCredentials,
        space_key: &str,
    ) -> Result<HashMap<String, Option<Principals>>>;

    async fn get_confluence_content_parent(
        &self,
        creds: &AtlassianCredentials,
        content: &ConfluenceContentRef,
    ) -> Result<ConfluenceContentParent>;

    /// Returns the issue security scheme attached to a project, or Ok(None)
    /// if the project has no security scheme configured (any issue is
    /// readable to anyone with project access).
    async fn get_project_issue_security_scheme(
        &self,
        creds: &AtlassianCredentials,
        project_key: &str,
    ) -> Result<Option<JiraSecurityScheme>>;

    /// Paginates the holders of a single issue security level.
    async fn get_issue_security_level_members(
        &self,
        creds: &AtlassianCredentials,
        scheme_id: i64,
        level_id: &str,
    ) -> Result<Vec<JiraSecurityLevelMember>>;

    /// Returns the project's full permission scheme with all grants expanded.
    async fn get_project_permission_scheme(
        &self,
        creds: &AtlassianCredentials,
        project_key: &str,
    ) -> Result<JiraPermissionSchemeResponse>;

    async fn get_jira_application_roles(
        &self,
        creds: &AtlassianCredentials,
    ) -> Result<Vec<JiraApplicationRole>>;

    /// Fails as `get_org_user_directory` does, without reading all of it.
    async fn check_org_user_directory(&self, creds: &AtlassianCredentials) -> Result<()>;

    /// Returns `accountId → email` for the active users of the organization,
    /// including those who hide their email from the site. Empty when the
    /// organization's credentials are not configured on `creds`.
    async fn get_org_user_directory(
        &self,
        creds: &AtlassianCredentials,
    ) -> Result<HashMap<String, String>>;
}

/// The item doesn't exist, or the service account may not see it. Atlassian
/// answers 404 to both.
#[derive(Debug)]
pub struct NotFound(pub String);

impl std::fmt::Display for NotFound {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        write!(f, "Resource not found: {}", self.0)
    }
}

impl std::error::Error for NotFound {}

/// Atlassian doesn't accept the key or token for this request.
#[derive(Debug)]
pub struct Refused(pub String);

impl std::fmt::Display for Refused {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        write!(f, "{}", self.0)
    }
}

impl std::error::Error for Refused {}

/// Leaves out the response's body, which can hold content or personal data and
/// would end up in logs.
pub fn response_error(response: &Response) -> anyhow::Error {
    let message = format!("HTTP {} from {}", response.status(), response.url().path());
    match response.status() {
        StatusCode::UNAUTHORIZED | StatusCode::FORBIDDEN => Refused(message).into(),
        StatusCode::NOT_FOUND => NotFound(message).into(),
        _ => anyhow!(message),
    }
}

fn failed_request(response: &Response) -> RetryableError {
    let error = response_error(response);
    match response.status() {
        StatusCode::INTERNAL_SERVER_ERROR
        | StatusCode::BAD_GATEWAY
        | StatusCode::SERVICE_UNAVAILABLE
        | StatusCode::GATEWAY_TIMEOUT => RetryableError::Transient(error),
        _ => RetryableError::Permanent(error),
    }
}

fn none_if_not_found<T>(result: Result<T>) -> Result<Option<T>> {
    match result {
        Ok(value) => Ok(Some(value)),
        Err(e) if e.is::<NotFound>() => Ok(None),
        Err(e) => Err(e),
    }
}

fn next_cursor(links: &Option<ConfluenceResponseLinks>) -> Result<Option<String>> {
    match links {
        Some(links) => links.next_cursor(),
        None => Ok(None),
    }
}

pub struct AtlassianClient {
    client: Client,
    rate_limiter: RateLimiter,
    org_admin_base: String,
}

impl AtlassianClient {
    pub fn new() -> Self {
        let client = Client::builder()
            .timeout(Duration::from_secs(30))
            .user_agent("Omni/1.0 (Atlassian Connector)")
            .build()
            .expect("Failed to create HTTP client");

        // Atlassian API rate limits: ~10 requests per second for Cloud
        Self {
            client,
            rate_limiter: RateLimiter::new(10, 5),
            org_admin_base: "https://api.atlassian.com/admin".to_string(),
        }
    }

    pub fn with_org_admin_base(mut self, url: String) -> Self {
        self.org_admin_base = url;
        self
    }

    async fn make_request<T>(&self, request_fn: impl Fn() -> reqwest::RequestBuilder) -> Result<T>
    where
        T: DeserializeOwned,
    {
        self.rate_limiter
            .execute_with_retry(|| async {
                let request = request_fn();
                let response = request
                    .send()
                    .await
                    .map_err(|e| RetryableError::Transient(e.into()))?;

                match response.status() {
                    StatusCode::OK => {
                        let body = response
                            .text()
                            .await
                            .map_err(|e| RetryableError::Transient(e.into()))?;
                        match serde_json::from_str::<T>(&body) {
                            Ok(data) => Ok(data),
                            Err(e) => Err(RetryableError::Permanent(anyhow!(
                                "Failed to decode response body: {}",
                                e
                            ))),
                        }
                    }
                    StatusCode::TOO_MANY_REQUESTS => {
                        let retry_after = Self::extract_retry_after(&response);
                        Err(RetryableError::RateLimited {
                            retry_after,
                            message: "Atlassian API rate limit exceeded".to_string(),
                        })
                    }
                    _ => Err(failed_request(&response)),
                }
            })
            .await
    }

    async fn get<T: DeserializeOwned>(
        &self,
        creds: &AtlassianCredentials,
        url: &str,
        params: &[(&str, String)],
    ) -> Result<T> {
        debug!("GET {} {:?}", url, params);
        let auth_header = creds.get_bearer_auth_header();
        self.make_request(|| {
            self.client
                .get(url)
                .query(params)
                .header("Authorization", &auth_header)
                .header("Accept", "application/json")
        })
        .await
    }

    /// One page of the organization's directory. None without an organization key.
    async fn search_org_users(
        &self,
        creds: &AtlassianCredentials,
        cursor: Option<String>,
    ) -> Result<Option<OrgUserSearchResponse>> {
        let (Some(org_id), Some(bearer)) = (&creds.org_id, creds.get_org_admin_bearer_header())
        else {
            return Ok(None);
        };
        // "-" stands for every directory the key can read.
        let url = format!(
            "{}/v2/orgs/{}/directories/-/users/search",
            self.org_admin_base, org_id
        );
        let search = OrgUserSearch {
            limit: 100,
            status: [OrgUserStatus::Active],
            cursor,
        };
        self.make_request(|| {
            self.client
                .post(&url)
                .header("Authorization", &bearer)
                .header("Accept", "application/json")
                .json(&search)
        })
        .await
        .map(Some)
    }

    fn extract_retry_after(response: &Response) -> Duration {
        if let Some(retry_after) = response.headers().get("Retry-After") {
            if let Ok(retry_after_str) = retry_after.to_str() {
                if let Ok(seconds) = retry_after_str.parse::<u64>() {
                    return Duration::from_secs(seconds);
                }
            }
        }
        Duration::from_secs(60)
    }
}

#[async_trait]
impl AtlassianApi for AtlassianClient {
    fn get_confluence_pages<'a>(
        &'a self,
        creds: &'a AtlassianCredentials,
        space_id: &'a str,
    ) -> Pin<Box<dyn Stream<Item = Result<ConfluencePage>> + Send + 'a>> {
        Box::pin(async_stream::try_stream! {
            let url = format!("{}/api/v2/spaces/{}/pages", creds.confluence_base(), space_id);
            let mut cursor: Option<String> = None;
            loop {
                let mut params = vec![("limit", "250".to_string())];
                params.extend(cursor.take().map(|cursor| ("cursor", cursor)));
                let resp: ConfluenceGetPagesResponse = self.get(creds, &url, &params).await?;
                for page in resp.results {
                    yield page;
                }
                cursor = next_cursor(&resp.links)?;
                if cursor.is_none() {
                    return;
                }
            }
        })
    }

    async fn get_confluence_pages_with_body(
        &self,
        creds: &AtlassianCredentials,
        page_ids: &[String],
    ) -> Result<Vec<ConfluencePage>> {
        let url = format!("{}/api/v2/pages", creds.confluence_base());
        let mut pages = Vec::new();
        let mut cursor: Option<String> = None;
        loop {
            let mut params = vec![
                ("id", page_ids.join(",")),
                ("body-format", "storage".to_string()),
                ("limit", page_ids.len().to_string()),
            ];
            params.extend(cursor.take().map(|cursor| ("cursor", cursor)));
            let resp: ConfluenceGetPagesResponse = self.get(creds, &url, &params).await?;
            pages.extend(resp.results);
            cursor = next_cursor(&resp.links)?;
            if cursor.is_none() {
                return Ok(pages);
            }
        }
    }

    async fn get_confluence_page_by_id(
        &self,
        creds: &AtlassianCredentials,
        page_id: &str,
    ) -> Result<Option<ConfluencePage>> {
        let url = format!("{}/api/v2/pages/{}", creds.confluence_base(), page_id);
        let params = [("body-format", "storage".to_string())];
        none_if_not_found(self.get(creds, &url, &params).await)
    }

    async fn get_jira_issues(
        &self,
        creds: &AtlassianCredentials,
        jql: &str,
        max_results: u32,
        next_page_token: Option<&str>,
        fields: &[String],
    ) -> Result<JiraSearchResponse> {
        let auth_header = creds.get_bearer_auth_header();
        let url = format!("{}/rest/api/3/search/jql", creds.jira_base());

        let fields_str = fields.join(",");
        let max_results_str = max_results.to_string();
        let mut params = vec![
            ("jql", jql.to_string()),
            ("maxResults", max_results_str),
            ("fields", fields_str),
            ("expand", "renderedFields".to_string()),
        ];

        if let Some(token) = next_page_token {
            params.push(("nextPageToken", token.to_string()));
        }

        debug!("Searching JIRA issues with JQL: {}", jql);

        let client = self.client.clone();
        self.make_request(move || {
            client
                .get(&url)
                .header("Authorization", &auth_header)
                .header("Accept", "application/json")
                .query(&params)
        })
        .await
    }

    async fn get_jira_issue_by_key(
        &self,
        creds: &AtlassianCredentials,
        issue_key: &str,
        fields: &[String],
    ) -> Result<JiraIssue> {
        let auth_header = creds.get_bearer_auth_header();
        let fields_param = if fields.is_empty() {
            "*all".to_string()
        } else {
            fields.join(",")
        };

        let url = format!(
            "{}/rest/api/3/issue/{}?fields={}&expand=renderedFields",
            creds.jira_base(),
            issue_key,
            urlencoding::encode(&fields_param)
        );

        debug!("Fetching JIRA issue: {}", url);

        let client = self.client.clone();
        self.make_request(move || {
            client
                .get(&url)
                .header("Authorization", &auth_header)
                .header("Accept", "application/json")
        })
        .await
    }

    async fn get_jira_comments(
        &self,
        creds: &AtlassianCredentials,
        issue_key: &str,
        start_at: usize,
    ) -> Result<JiraComments> {
        let url = format!(
            "{}/rest/api/3/issue/{}/comment",
            creds.jira_base(),
            issue_key
        );
        let params = [
            ("startAt", start_at.to_string()),
            ("maxResults", "100".to_string()),
            ("orderBy", "created".to_string()),
        ];
        self.get(creds, &url, &params).await
    }

    async fn get_jira_issue_keys(
        &self,
        creds: &AtlassianCredentials,
        project_key: &str,
    ) -> Result<HashSet<String>> {
        let url = format!("{}/rest/api/3/search/jql", creds.jira_base());
        let mut keys = HashSet::new();
        let mut page_token: Option<String> = None;
        loop {
            let mut params = vec![
                ("jql", format!("project = \"{}\"", project_key)),
                ("maxResults", "5000".to_string()),
                ("fields", "key".to_string()),
            ];
            params.extend(page_token.take().map(|token| ("nextPageToken", token)));
            let resp: JiraIssueKeysResponse = self.get(creds, &url, &params).await?;
            keys.extend(resp.issues.into_iter().map(|issue| issue.key));
            page_token = resp.next_page_token;
            if page_token.is_none() {
                return Ok(keys);
            }
        }
    }

    async fn get_jira_fields(&self, creds: &AtlassianCredentials) -> Result<Vec<JiraField>> {
        let auth_header = creds.get_bearer_auth_header();
        let url = format!("{}/rest/api/3/field", creds.jira_base());

        debug!("Fetching JIRA fields: {}", url);

        let client = self.client.clone();
        self.make_request(move || {
            client
                .get(&url)
                .header("Authorization", &auth_header)
                .header("Accept", "application/json")
        })
        .await
    }

    async fn get_confluence_spaces(
        &self,
        creds: &AtlassianCredentials,
    ) -> Result<Vec<ConfluenceSpace>> {
        let url = format!("{}/api/v2/spaces", creds.confluence_base());
        let mut spaces = Vec::new();
        let mut cursor: Option<String> = None;
        loop {
            let mut params = vec![("limit", "250".to_string())];
            params.extend(cursor.take().map(|cursor| ("cursor", cursor)));
            let resp: ConfluenceGetSpacesResponse = self.get(creds, &url, &params).await?;
            spaces.extend(resp.results);
            cursor = next_cursor(&resp.links)?;
            if cursor.is_none() {
                return Ok(spaces);
            }
        }
    }

    async fn get_jira_projects(
        &self,
        creds: &AtlassianCredentials,
        expand: &[&str],
    ) -> Result<Vec<serde_json::Value>> {
        let auth_header = creds.get_bearer_auth_header();
        let mut url = format!("{}/rest/api/3/project", creds.jira_base());

        if !expand.is_empty() {
            url.push_str(&format!("?expand={}", expand.join(",")));
        }

        debug!("Fetching JIRA projects: {}", url);

        let client = self.client.clone();
        self.make_request(move || {
            client
                .get(&url)
                .header("Authorization", &auth_header)
                .header("Accept", "application/json")
        })
        .await
    }

    async fn get_confluence_space_permissions(
        &self,
        creds: &AtlassianCredentials,
        space_id: &str,
    ) -> Result<Vec<ConfluenceSpacePermission>> {
        let url = format!(
            "{}/api/v2/spaces/{}/permissions",
            creds.confluence_base(),
            space_id
        );
        let mut permissions = Vec::new();
        let mut cursor: Option<String> = None;
        loop {
            let mut params = vec![("limit", "250".to_string())];
            params.extend(cursor.take().map(|cursor| ("cursor", cursor)));
            let resp: ConfluenceSpacePermissionsResponse = self.get(creds, &url, &params).await?;
            permissions.extend(resp.results);
            cursor = next_cursor(&resp.links)?;
            if cursor.is_none() {
                return Ok(permissions);
            }
        }
    }

    async fn get_confluence_access_groups(
        &self,
        creds: &AtlassianCredentials,
        class: ConfluenceAccessClass,
    ) -> Result<Vec<String>> {
        let url = format!("{}/rest/api/group", creds.confluence_base());
        let mut groups = Vec::new();
        loop {
            let params = [
                ("accessType", class.access_type().to_string()),
                ("limit", "200".to_string()),
                ("start", groups.len().to_string()),
            ];
            let resp: ConfluenceGroupsResponse = self.get(creds, &url, &params).await?;
            let count = resp.results.len() as i64;
            groups.extend(resp.results.into_iter().map(|group| group.id));
            if count < resp.limit {
                return Ok(groups);
            }
        }
    }

    async fn get_confluence_group_members(
        &self,
        creds: &AtlassianCredentials,
        group_id: &str,
    ) -> Result<Vec<String>> {
        let auth_header = creds.get_bearer_auth_header();
        let url = format!(
            "{}/rest/api/group/{}/membersByGroupId",
            creds.confluence_base(),
            group_id
        );
        let page_size: i64 = 200;
        let mut start: i64 = 0;
        let mut all_account_ids = Vec::new();

        loop {
            let params = vec![
                ("limit", page_size.to_string()),
                ("start", start.to_string()),
            ];

            debug!(
                "Fetching Confluence group {} members (start={})",
                group_id, start
            );

            let client = self.client.clone();
            let resp: ConfluenceGroupMembersResponse = self
                .make_request(|| {
                    client
                        .get(&url)
                        .query(&params)
                        .header("Authorization", &auth_header)
                        .header("Accept", "application/json")
                })
                .await?;

            let result_count = resp.results.len() as i64;
            all_account_ids.extend(resp.results.into_iter().map(|m| m.account_id));

            if result_count < resp.limit {
                break;
            }
            start += result_count;
        }

        Ok(all_account_ids)
    }

    async fn get_jira_group_members(
        &self,
        creds: &AtlassianCredentials,
        group_id: &str,
    ) -> Result<Vec<String>> {
        let auth_header = creds.get_bearer_auth_header();
        let url = format!("{}/rest/api/3/group/member", creds.jira_base());
        let page_size: u32 = 50;
        let mut start_at: u32 = 0;
        let mut all_account_ids = Vec::new();

        loop {
            let params = vec![
                ("groupId", group_id.to_string()),
                ("maxResults", page_size.to_string()),
                ("startAt", start_at.to_string()),
            ];

            debug!(
                "Fetching JIRA group {} members (startAt={})",
                group_id, start_at
            );

            let client = self.client.clone();
            let resp: JiraGroupMembersResponse = self
                .make_request(|| {
                    client
                        .get(&url)
                        .query(&params)
                        .header("Authorization", &auth_header)
                        .header("Accept", "application/json")
                })
                .await?;

            let result_count = resp.values.len() as u32;
            all_account_ids.extend(resp.values.into_iter().map(|m| m.account_id));

            if resp.is_last || result_count == 0 {
                break;
            }
            start_at += result_count;
        }

        Ok(all_account_ids)
    }

    async fn get_jira_project_role_actors(
        &self,
        creds: &AtlassianCredentials,
        project_key: &str,
        role_id: &str,
    ) -> Result<JiraRoleActorsResponse> {
        let auth_header = creds.get_bearer_auth_header();
        let url = format!(
            "{}/rest/api/3/project/{}/role/{}",
            creds.jira_base(),
            project_key,
            role_id
        );

        debug!(
            "Fetching JIRA project {} role {} actors",
            project_key, role_id
        );

        let client = self.client.clone();
        self.make_request(move || {
            client
                .get(&url)
                .header("Authorization", &auth_header)
                .header("Accept", "application/json")
        })
        .await
    }

    async fn get_jira_users_bulk(
        &self,
        creds: &AtlassianCredentials,
        account_ids: &[String],
    ) -> Result<Vec<AtlassianUserBulkItem>> {
        if account_ids.is_empty() {
            return Ok(vec![]);
        }

        let auth_header = creds.get_bearer_auth_header();
        let mut results = Vec::new();

        // Jira bulk user API accepts up to 10 accountIds per request
        for chunk in account_ids.chunks(10) {
            let url = format!("{}/rest/api/3/user/bulk", creds.jira_base());
            let params: Vec<(&str, String)> =
                chunk.iter().map(|id| ("accountId", id.clone())).collect();

            debug!("Fetching {} users in bulk", chunk.len());

            let client = self.client.clone();
            let resp: AtlassianUserBulkResponse = self
                .make_request(|| {
                    client
                        .get(&url)
                        .query(&params)
                        .header("Authorization", &auth_header)
                        .header("Accept", "application/json")
                })
                .await?;

            results.extend(resp.values);
        }

        Ok(results)
    }

    async fn get_confluence_users_bulk(
        &self,
        creds: &AtlassianCredentials,
        account_ids: &[String],
    ) -> Result<Vec<AtlassianUserBulkItem>> {
        let url = format!("{}/rest/api/user/bulk", creds.confluence_base());
        let mut users = Vec::new();
        // Up to 200 are allowed, but their ids have to fit into the address.
        for chunk in account_ids.chunks(50) {
            let mut params = vec![("limit", chunk.len().to_string())];
            params.extend(chunk.iter().map(|id| ("accountId", id.clone())));
            let resp: ConfluenceUserBulkResponse = self.get(creds, &url, &params).await?;
            users.extend(resp.results.into_iter().map(AtlassianUserBulkItem::from));
        }
        Ok(users)
    }

    async fn get_confluence_content_viewers(
        &self,
        creds: &AtlassianCredentials,
        content: &ConfluenceContentRef,
    ) -> Result<Option<Principals>> {
        if content.content_type == ConfluenceContentType::Embed {
            return Err(anyhow!(
                "Atlassian's API doesn't return restrictions of smart links ({})",
                content.id
            ));
        }
        let item_url = format!(
            "{}/api/v2/{}/{}",
            creds.confluence_base(),
            content.content_type.api_path(),
            content.id
        );
        let restriction: ConfluenceRestrictionStateResponse = self
            .get(creds, &format!("{}/restriction-state", item_url), &[])
            .await?;
        if restriction.state != ConfluenceRestrictionState::ViewRestricted {
            return Ok(None);
        }

        // Each principal is listed once, as a reader or as an editor. Editors
        // can read too, so the operation doesn't matter.
        let url = format!("{}/permissions", item_url);
        let mut viewers = Principals::default();
        let mut cursor: Option<String> = None;
        loop {
            let mut params = vec![("limit", "250".to_string())];
            params.extend(cursor.take().map(|cursor| ("cursor", cursor)));
            let resp: ConfluenceContentPermissionsResponse = self.get(creds, &url, &params).await?;
            for permission in resp.results {
                let id = permission.principal.principal_id;
                match permission.principal.principal_type {
                    ConfluenceContentPrincipalType::User => viewers.users.insert(id),
                    ConfluenceContentPrincipalType::Group => viewers.groups.insert(id),
                };
            }
            cursor = next_cursor(&resp.links)?;
            if cursor.is_none() {
                return Ok(Some(viewers));
            }
        }
    }

    async fn get_confluence_space_page_viewers(
        &self,
        creds: &AtlassianCredentials,
        space_key: &str,
    ) -> Result<HashMap<String, Option<Principals>>> {
        let url = format!("{}/rest/api/content/search", creds.confluence_base());
        let mut viewers = HashMap::new();
        let mut cursor: Option<String> = None;
        loop {
            let mut params = vec![
                ("cql", format!("space = \"{}\" AND type = page", space_key)),
                ("limit", "200".to_string()),
                (
                    "expand",
                    "restrictions.read.restrictions.user,restrictions.read.restrictions.group"
                        .to_string(),
                ),
            ];
            params.extend(cursor.take().map(|cursor| ("cursor", cursor)));
            let resp: ConfluenceRestrictionSearchResponse = self.get(creds, &url, &params).await?;
            for page in resp.results {
                let listed = page.restrictions.read.restrictions;
                if listed.user.may_be_cut_off() || listed.group.may_be_cut_off() {
                    continue;
                }
                let principals = Principals {
                    anyone: false,
                    users: listed
                        .user
                        .results
                        .into_iter()
                        .map(|user| user.account_id)
                        .collect(),
                    groups: listed
                        .group
                        .results
                        .into_iter()
                        .map(|group| group.id)
                        .collect(),
                };
                let restricted = !principals.is_empty();
                viewers.insert(page.id, restricted.then_some(principals));
            }
            cursor = next_cursor(&resp.links)?;
            if cursor.is_none() {
                return Ok(viewers);
            }
        }
    }

    async fn get_confluence_content_parent(
        &self,
        creds: &AtlassianCredentials,
        content: &ConfluenceContentRef,
    ) -> Result<ConfluenceContentParent> {
        let url = format!(
            "{}/api/v2/{}/{}",
            creds.confluence_base(),
            content.content_type.api_path(),
            content.id
        );
        self.get(creds, &url, &[]).await
    }

    async fn get_project_issue_security_scheme(
        &self,
        creds: &AtlassianCredentials,
        project_key: &str,
    ) -> Result<Option<JiraSecurityScheme>> {
        let url = format!(
            "{}/rest/api/3/project/{}/issuesecuritylevelscheme",
            creds.jira_base(),
            project_key
        );
        none_if_not_found(self.get(creds, &url, &[]).await)
    }

    async fn get_issue_security_level_members(
        &self,
        creds: &AtlassianCredentials,
        scheme_id: i64,
        level_id: &str,
    ) -> Result<Vec<JiraSecurityLevelMember>> {
        let auth_header = creds.get_bearer_auth_header();
        let url = format!(
            "{}/rest/api/3/issuesecurityschemes/{}/members",
            creds.jira_base(),
            scheme_id
        );
        let page_size: i64 = 50;
        let mut start_at: i64 = 0;
        let mut all = Vec::new();

        loop {
            debug!(
                "Fetching members for security scheme {} level {} (startAt={})",
                scheme_id, level_id, start_at
            );

            let client = self.client.clone();
            let resp: JiraSecurityLevelMembersResponse = self
                .make_request(|| {
                    client
                        .get(&url)
                        .query(&[
                            ("issueSecurityLevelId", level_id.to_string()),
                            ("maxResults", page_size.to_string()),
                            ("startAt", start_at.to_string()),
                            ("expand", "all".to_string()),
                        ])
                        .header("Authorization", &auth_header)
                        .header("Accept", "application/json")
                })
                .await?;

            let count = resp.values.len() as i64;
            let is_last = resp.is_last;
            all.extend(resp.values);

            if is_last || count == 0 {
                break;
            }
            start_at += count;
        }

        Ok(all)
    }

    async fn get_project_permission_scheme(
        &self,
        creds: &AtlassianCredentials,
        project_key: &str,
    ) -> Result<JiraPermissionSchemeResponse> {
        let auth_header = creds.get_bearer_auth_header();
        let url = format!(
            "{}/rest/api/3/project/{}/permissionscheme",
            creds.jira_base(),
            project_key
        );

        debug!("Fetching permission scheme for project {}", project_key);

        let client = self.client.clone();
        self.make_request(move || {
            client
                .get(&url)
                .query(&[("expand", "permissions,user,group")])
                .header("Authorization", &auth_header)
                .header("Accept", "application/json")
        })
        .await
    }

    async fn get_jira_application_roles(
        &self,
        creds: &AtlassianCredentials,
    ) -> Result<Vec<JiraApplicationRole>> {
        let url = format!("{}/rest/api/3/applicationrole", creds.jira_base());
        self.get(creds, &url, &[]).await
    }

    async fn check_org_user_directory(&self, creds: &AtlassianCredentials) -> Result<()> {
        self.search_org_users(creds, None).await.map(|_| ())
    }

    async fn get_org_user_directory(
        &self,
        creds: &AtlassianCredentials,
    ) -> Result<HashMap<String, String>> {
        let mut directory = HashMap::new();
        let mut cursor: Option<String> = None;
        loop {
            let Some(resp) = self.search_org_users(creds, cursor.take()).await? else {
                return Ok(directory);
            };
            directory.extend(resp.active_emails());
            cursor = resp.links.and_then(|links| links.next);
            if cursor.is_none() {
                return Ok(directory);
            }
        }
    }
}
