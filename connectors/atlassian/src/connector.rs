use std::collections::{HashMap, HashSet};
use std::sync::Arc;

use anyhow::{Result, anyhow};
use async_trait::async_trait;
use axum::http::StatusCode;
use axum::response::Response;
use omni_connector_sdk::{
    ActionCredentialScope, ActionDefinition, ActionMode, ActionRequest, ActionResponse, Connector,
    ConnectorSkillDefinition, HttpMcpServer, McpCredentials, McpServer, McpSession, McpToolPolicy,
    OAuthManifestConfig, OAuthScopeSet, OAuthTokenEndpointAuthMethod, SearchOperator,
    ServiceCredential, Source, SourceTypeAliases, SyncContext, SyncType,
};
use serde::Deserialize;
use serde_json::{Value as JsonValue, json};
use tracing::info;

use crate::auth::{AtlassianCredentials, AuthManager};
use crate::client::{AtlassianApi, AtlassianClient};
use crate::models::AtlassianSyncCheckpoint;
use crate::sync::SyncManager;

pub struct AtlassianConnector {
    pub sync_manager: Arc<SyncManager>,
}

#[derive(Deserialize)]
struct AccessibleSite {
    id: String,
}

impl AtlassianConnector {
    /// Without `tools=all`, v2 lists only a few tools and hides the rest
    /// behind its discover/execute meta-tools, which Omni can't curate.
    pub const ROVO_MCP_URL: &'static str = "https://mcp.atlassian.com/v2/mcp?tools=all";
    /// The OAuth resource v2 advertises in its protected-resource metadata.
    /// Tokens issued for v1 (`https://mcp.atlassian.com/v1/mcp`) don't work here.
    pub const ROVO_RESOURCE: &'static str = "https://mcp.atlassian.com/v2/mcp";
    /// Every Rovo tool that works on a site takes the site as `cloudId`.
    /// Models guess it wrong, so the connector fills it in.
    const ROVO_CLOUD_ID_ARGUMENT: &'static str = "cloudId";
    pub const ROVO_AUTH_URL: &'static str = "https://auth.atlassian.com/authorize";
    pub const ROVO_TOKEN_URL: &'static str = "https://auth.atlassian.com/oauth/token";
    pub const ROVO_REGISTER_URL: &'static str =
        "https://auth.atlassian.com/VCeDsk8ZHncYF1g234fKtc4lNipbBhu3/dcr/register";
    pub const ROVO_PROVIDER: &'static str = "atlassian";

    /// Rovo tools the agent may read with. Everything not listed here or in
    /// [`Self::ROVO_WRITE_TOOLS`] is hidden, including Rovo's delete and
    /// project-admin tools and its credit-billed search.
    pub const ROVO_READ_TOOLS: &'static [&'static str] = &[
        "atlassianUserInfo",
        "getContentFormatGuide",
        "getJiraIssue",
        "searchJiraIssuesUsingJql",
        "listJiraProjects",
        "listJiraProjectIssueTypesMetadata",
        "getJiraIssueTypeMetaWithFields",
        "listJiraIssueTransitions",
        "listJiraIssueLinkTypes",
        "listJiraIssueRemoteIssueLinks",
        "listJiraIssueComments",
        "listJiraIssueChangelogs",
        "lookupJiraAccountId",
        "listJiraIssueAssignableUsers",
        "getJiraCurrentUser",
        "listJiraStatuses",
        "listJiraProjectComponents",
        "getJiraProjectVersions",
        "listJiraBoards",
        "listJiraBoardSprints",
        "getConfluenceContent",
        "searchConfluence",
        "listConfluenceContent",
        "listConfluenceSpaces",
        "getConfluenceSpace",
        "listConfluenceComments",
        "getConfluenceComment",
        "getConfluenceContentLabels",
        "listConfluenceContentVersions",
        "listConfluenceTemplates",
        "getConfluenceTemplate",
    ];

    pub const ROVO_WRITE_TOOLS: &'static [&'static str] = &[
        "createJiraIssue",
        "editJiraIssue",
        "transitionJiraIssue",
        "addOrEditJiraIssueComment",
        "createJiraIssueLink",
        "createConfluenceContent",
        "updateConfluenceContent",
        "createConfluenceComment",
        "updateConfluenceComment",
        "addLabelsToConfluenceContent",
    ];

    pub fn new(sync_manager: Arc<SyncManager>) -> Self {
        Self { sync_manager }
    }

    /// Delete and manage scopes are never requested, so Rovo refuses those
    /// tools even if the tool policy let one through.
    fn rovo_scopes() -> HashMap<String, OAuthScopeSet> {
        let product_scopes = |product: &str| {
            let read = vec![
                format!("read:{product}:agent-interface"),
                format!("search:{product}:agent-interface"),
            ];
            let mut write = read.clone();
            write.push(format!("write:{product}:agent-interface"));
            OAuthScopeSet { read, write }
        };
        HashMap::from([
            ("confluence".to_string(), product_scopes("confluence")),
            ("jira".to_string(), product_scopes("jira")),
        ])
    }

    fn rovo_tool_policy() -> McpToolPolicy {
        let read = Self::ROVO_READ_TOOLS
            .iter()
            .map(|name| (name, ActionMode::Read));
        let write = Self::ROVO_WRITE_TOOLS
            .iter()
            .map(|name| (name, ActionMode::Write));
        // Modes are set explicitly instead of trusting Rovo's annotations.
        let mode_overrides: HashMap<String, ActionMode> = read
            .chain(write)
            .map(|(name, mode)| (name.to_string(), mode))
            .collect();
        // Rovo serves Jira and Confluence from one tool list, but each
        // source's credential only carries its own product's scopes.
        let tool_source_types = mode_overrides
            .keys()
            .filter_map(|name| {
                let product = if name.contains("Jira") {
                    "jira"
                } else if name.contains("Confluence") {
                    "confluence"
                } else {
                    return None;
                };
                Some((name.clone(), vec![product.to_string()]))
            })
            .collect();
        McpToolPolicy {
            allowed_tools: Some(mode_overrides.keys().cloned().collect::<HashSet<_>>()),
            mode_overrides,
            tool_source_types,
            filled_arguments: HashSet::from([Self::ROVO_CLOUD_ID_ARGUMENT.to_string()]),
            ..Default::default()
        }
    }

    /// The admin's API-token credential keeps the site's hostname here.
    const SITE_DOMAIN_SETTING: &'static str = "domain";
    /// Rovo's tool that lists the sites a login can reach.
    const ROVO_SITES_TOOL: &'static str = "getAccessibleAtlassianResources";

    /// The site the admin's API token belongs to. Rovo accepts a site's
    /// hostname as its cloud ID.
    fn admin_site(request: &ActionRequest) -> Result<Option<String>> {
        match request.credential_settings.get(Self::SITE_DOMAIN_SETTING) {
            None => Ok(None),
            Some(JsonValue::String(domain)) => Ok(Some(domain.clone())),
            Some(other) => Err(anyhow!(
                "The source's Atlassian site should be text, got {other}"
            )),
        }
    }

    /// The one site a user's own login reaches, from Rovo's site list.
    fn only_site(sites: &str) -> Result<String> {
        let sites: Vec<AccessibleSite> = serde_json::from_str(sites)
            .map_err(|error| anyhow!("Rovo returned an unreadable site list: {error}"))?;
        let ids: HashSet<String> = sites.into_iter().map(|site| site.id).collect();
        match ids.len() {
            1 => Ok(ids.into_iter().next().expect("one site")),
            0 => Err(anyhow!("Your Atlassian login doesn't reach any site")),
            count => Err(anyhow!(
                "Your Atlassian login reaches {count} sites, so Omni can't tell which one this source is for. Ask an admin to add the site's API token to the source."
            )),
        }
    }

    async fn rovo_cloud_id(request: &ActionRequest, mcp: &McpSession<'_>) -> Result<String> {
        if let Some(site) = Self::admin_site(request)? {
            return Ok(site);
        }
        let response = mcp.call_tool(Self::ROVO_SITES_TOOL, json!({})).await;
        match (response.status.as_str(), response.result, response.error) {
            ("success", Some(result), _) => {
                let content = result
                    .get("content")
                    .and_then(JsonValue::as_str)
                    .ok_or_else(|| anyhow!("Rovo's site list had no text content"))?;
                Self::only_site(content)
            }
            // Passed through as is, so the SDK can tell a rejected login
            // apart and ask the user to reconnect.
            (_, _, Some(error)) => Err(anyhow!(error)),
            (status, _, None) => Err(anyhow!(
                "Rovo's site list came back {status} with no result and no error"
            )),
        }
    }

    fn rovo_oauth_config() -> OAuthManifestConfig {
        OAuthManifestConfig {
            provider: Self::ROVO_PROVIDER.to_string(),
            auth_endpoint: Self::ROVO_AUTH_URL.to_string(),
            token_endpoint: Self::ROVO_TOKEN_URL.to_string(),
            userinfo_endpoint: None,
            userinfo_email_field: "email".to_string(),
            // offline_access is what makes Atlassian issue a refresh token.
            identity_scopes: vec!["read:me".to_string(), "offline_access".to_string()],
            scopes: Self::rovo_scopes(),
            extra_auth_params: HashMap::from([(
                "resource".to_string(),
                Self::ROVO_RESOURCE.to_string(),
            )]),
            scope_separator: " ".to_string(),
            enrich_endpoint: None,
            registration_endpoint: Some(Self::ROVO_REGISTER_URL.to_string()),
            registration_requires_initial_access_token: false,
            token_response_fields: Vec::new(),
            token_endpoint_auth_method: OAuthTokenEndpointAuthMethod::None,
            resource: Some(Self::ROVO_RESOURCE.to_string()),
            issuer_source_config_key: None,
            client_config_provider_template: None,
            pkce_required: true,
            grant_types: Some(vec![
                "authorization_code".to_string(),
                "refresh_token".to_string(),
            ]),
            validate_endpoint_urls: false,
            supports_org_oauth: true,
        }
    }

    fn rovo_headers(credentials: &McpCredentials) -> Result<HashMap<String, String>> {
        let access_token = credentials
            .credentials
            .get("access_token")
            .and_then(|value| value.as_str())
            .filter(|token| !token.is_empty())
            .ok_or_else(|| anyhow!("Rovo MCP requires a per-user OAuth access_token"))?;
        Ok(HashMap::from([(
            "Authorization".to_string(),
            format!("Bearer {access_token}"),
        )]))
    }
}

#[async_trait]
impl Connector for AtlassianConnector {
    type Config = JsonValue;
    type Credentials = JsonValue;
    type State = AtlassianSyncCheckpoint;

    fn name(&self) -> &'static str {
        "atlassian"
    }

    fn version(&self) -> &'static str {
        "1.0.0"
    }

    fn display_name(&self) -> String {
        "Atlassian".to_string()
    }

    fn description(&self) -> Option<String> {
        Some("Search Confluence pages and Jira issues".to_string())
    }

    fn source_types(&self) -> Vec<String> {
        vec!["confluence".to_string(), "jira".to_string()]
    }

    fn source_type_aliases(&self) -> Vec<SourceTypeAliases> {
        vec![SourceTypeAliases {
            source_type: "confluence".to_string(),
            aliases: vec!["wiki".to_string()],
        }]
    }

    fn sync_modes(&self) -> Vec<SyncType> {
        vec![SyncType::Full, SyncType::Incremental]
    }

    fn mcp_server(&self) -> Option<McpServer> {
        Some(McpServer::Http(HttpMcpServer::new(Self::ROVO_MCP_URL)))
    }

    async fn prepare_mcp_headers(
        &self,
        credentials: &McpCredentials,
    ) -> Result<HashMap<String, String>> {
        AtlassianConnector::rovo_headers(credentials)
    }

    fn oauth_config(&self) -> Option<OAuthManifestConfig> {
        Some(Self::rovo_oauth_config())
    }

    fn mcp_tool_policy(&self) -> McpToolPolicy {
        Self::rovo_tool_policy()
    }

    fn action_credential_settings(&self) -> Vec<String> {
        vec![Self::SITE_DOMAIN_SETTING.to_string()]
    }

    async fn mcp_filled_arguments(
        &self,
        request: &ActionRequest,
        mcp: &McpSession<'_>,
    ) -> Result<HashMap<String, JsonValue>> {
        Ok(HashMap::from([(
            Self::ROVO_CLOUD_ID_ARGUMENT.to_string(),
            JsonValue::String(Self::rovo_cloud_id(request, mcp).await?),
        )]))
    }

    fn skills(&self) -> Vec<ConnectorSkillDefinition> {
        vec![
            ConnectorSkillDefinition {
                id: "jira".to_string(),
                title: "Jira Skill".to_string(),
                description: Some(
                    "Guidance for filing, updating and commenting on Jira issues.".to_string(),
                ),
                source_types: vec!["jira".to_string()],
                content: Some(include_str!("../skills/jira.md").to_string()),
                mcp_prompt: None,
            },
            ConnectorSkillDefinition {
                id: "confluence".to_string(),
                title: "Confluence Skill".to_string(),
                description: Some(
                    "Guidance for creating and updating Confluence pages.".to_string(),
                ),
                source_types: vec!["confluence".to_string()],
                content: Some(include_str!("../skills/confluence.md").to_string()),
                mcp_prompt: None,
            },
        ]
    }

    fn actions(&self) -> Vec<ActionDefinition> {
        vec![
            ActionDefinition {
                origin: Default::default(),
                name: "validate_credentials".to_string(),
                description: "Check that the service account token works".to_string(),
                input_schema: json!({"type": "object", "properties": {}}),
                mode: ActionMode::Read,
                credential_scope: ActionCredentialScope::Org,
                required_scopes: None,
                source_types: Vec::new(),
                admin_only: true,
                actor_scoped: false,
                hidden: true,
            },
            ActionDefinition {
                origin: Default::default(),
                name: "search_spaces".to_string(),
                description: "Search Confluence spaces or Jira projects".to_string(),
                input_schema: json!({
                    "type": "object",
                    "properties": {
                        "query": {
                            "type": "string",
                            "description": "Search query to filter by name or key"
                        },
                        "type": {
                            "type": "string",
                            "description": "Whether to search Confluence spaces or Jira projects"
                        }
                    },
                    "required": ["type"]
                }),
                mode: ActionMode::Read,
                credential_scope: ActionCredentialScope::Org,
                required_scopes: None,
                source_types: Vec::new(),
                admin_only: true,
                actor_scoped: false,
                hidden: false,
            },
        ]
    }

    fn search_operators(&self) -> Vec<SearchOperator> {
        vec![
            SearchOperator {
                operator: "status".to_string(),
                attribute_key: "status".to_string(),
                value_type: "text".to_string(),
            },
            SearchOperator {
                operator: "label".to_string(),
                attribute_key: "labels".to_string(),
                value_type: "text".to_string(),
            },
            SearchOperator {
                operator: "project".to_string(),
                attribute_key: "project_key".to_string(),
                value_type: "text".to_string(),
            },
            SearchOperator {
                operator: "assignee".to_string(),
                attribute_key: "assignee".to_string(),
                value_type: "person".to_string(),
            },
            SearchOperator {
                operator: "reporter".to_string(),
                attribute_key: "reporter".to_string(),
                value_type: "person".to_string(),
            },
            SearchOperator {
                operator: "priority".to_string(),
                attribute_key: "priority".to_string(),
                value_type: "text".to_string(),
            },
            // "type" and "space" already mean something else in Omni: the first
            // is built in, and connectors share one list of operators, where
            // Google Chat and ClickUp use the second for different attributes.
            SearchOperator {
                operator: "issuetype".to_string(),
                attribute_key: "issue_type".to_string(),
                value_type: "text".to_string(),
            },
            SearchOperator {
                operator: "confluence_space".to_string(),
                attribute_key: "space".to_string(),
                value_type: "text".to_string(),
            },
        ]
    }

    async fn sync(
        &self,
        source: Source,
        credentials: Option<ServiceCredential>,
        state: Option<Self::State>,
        ctx: SyncContext,
    ) -> Result<()> {
        self.sync_manager
            .run_sync(source, credentials, state, ctx)
            .await
    }

    async fn execute_action(
        &self,
        action: &str,
        params: JsonValue,
        credentials: Option<ServiceCredential>,
        _source: Option<Source>,
        _actor_email: Option<String>,
    ) -> Result<Response> {
        info!("Action requested: {}", action);
        match action {
            "validate_credentials" => Ok(self
                .sync_manager
                .check_credentials(&credentials.ok_or_else(|| anyhow!("Credentials are required"))?)
                .await?
                .into_response()),
            "search_spaces" => Ok(handle_search_spaces(params, credentials)
                .await
                .into_response()),
            _ => Ok(ActionResponse::not_supported(action)
                .into_response_with_status(StatusCode::NOT_FOUND)),
        }
    }

    async fn cancel(&self, _sync_run_id: &str) -> bool {
        // SDK's own cancellation flag (via SyncContext) is the source of truth.
        true
    }
}

pub async fn handle_search_spaces(
    params: JsonValue,
    credentials: Option<ServiceCredential>,
) -> ActionResponse {
    let query = params
        .get("query")
        .and_then(|v| v.as_str())
        .unwrap_or("")
        .to_lowercase();
    let search_type = match params.get("type").and_then(|v| v.as_str()) {
        Some(t) => t.to_string(),
        None => return ActionResponse::failure("Missing required parameter: type"),
    };

    let creds = match credentials {
        Some(c) => c,
        None => return ActionResponse::failure("Atlassian action requires credentials"),
    };

    let domain = match creds.config.get("domain").and_then(|v| v.as_str()) {
        Some(u) => u.to_string(),
        None => return ActionResponse::failure("Missing domain in credentials config"),
    };
    let sa_token = match creds.credentials.get("sa_token").and_then(|v| v.as_str()) {
        Some(t) => t.to_string(),
        None => return ActionResponse::failure("Missing sa_token in credentials"),
    };

    let cloud_id = match AuthManager::new().fetch_cloud_id(&domain).await {
        Ok(id) => id,
        Err(e) => return ActionResponse::failure(format!("Failed to resolve cloud_id: {}", e)),
    };

    let creds = AtlassianCredentials::new(domain, cloud_id, sa_token);
    let client = AtlassianClient::new();

    match search_type.as_str() {
        "confluence" => match client.get_confluence_spaces(&creds).await {
            Ok(spaces) => {
                let results: Vec<JsonValue> = spaces
                    .into_iter()
                    .filter(|s| {
                        s.r#type != "personal"
                            && (query.is_empty()
                                || s.key.to_lowercase().contains(&query)
                                || s.name.to_lowercase().contains(&query))
                    })
                    .map(|s| {
                        json!({
                            "key": s.key,
                            "name": s.name,
                            "type": "confluence"
                        })
                    })
                    .collect();
                ActionResponse::success(json!(results))
            }
            Err(e) => ActionResponse::failure(format!("Failed to fetch Confluence spaces: {}", e)),
        },
        "jira" => match client.get_jira_projects(&creds, &[]).await {
            Ok(projects) => {
                let results: Vec<JsonValue> = projects
                    .into_iter()
                    .filter(|p| {
                        if query.is_empty() {
                            return true;
                        }
                        let key = p
                            .get("key")
                            .and_then(|v| v.as_str())
                            .unwrap_or("")
                            .to_lowercase();
                        let name = p
                            .get("name")
                            .and_then(|v| v.as_str())
                            .unwrap_or("")
                            .to_lowercase();
                        key.contains(&query) || name.contains(&query)
                    })
                    .map(|p| {
                        json!({
                            "key": p.get("key").and_then(|v| v.as_str()).unwrap_or(""),
                            "name": p.get("name").and_then(|v| v.as_str()).unwrap_or(""),
                            "type": "jira"
                        })
                    })
                    .collect();
                ActionResponse::success(json!(results))
            }
            Err(e) => ActionResponse::failure(format!("Failed to fetch Jira projects: {}", e)),
        },
        _ => ActionResponse::failure(format!(
            "Invalid type: {}. Must be 'confluence' or 'jira'",
            search_type
        )),
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn rovo_oauth_uses_direct_public_client_endpoints() {
        let config = AtlassianConnector::rovo_oauth_config();
        assert_eq!(config.provider, "atlassian");
        assert_eq!(config.auth_endpoint, AtlassianConnector::ROVO_AUTH_URL);
        assert_eq!(config.token_endpoint, AtlassianConnector::ROVO_TOKEN_URL);
        assert_eq!(
            config.registration_endpoint.as_deref(),
            Some(AtlassianConnector::ROVO_REGISTER_URL)
        );
        assert_eq!(
            config.resource.as_deref(),
            Some(AtlassianConnector::ROVO_RESOURCE)
        );
        assert!(config.pkce_required);
        assert!(
            config
                .identity_scopes
                .contains(&"offline_access".to_string())
        );
        assert_eq!(config.userinfo_endpoint, None);
        assert_eq!(
            config.token_endpoint_auth_method,
            OAuthTokenEndpointAuthMethod::None
        );
        assert_eq!(
            config.extra_auth_params.get("resource").map(String::as_str),
            Some(AtlassianConnector::ROVO_RESOURCE)
        );
    }

    #[test]
    fn rovo_uses_the_v2_flat_tool_list() {
        assert_eq!(
            AtlassianConnector::ROVO_MCP_URL,
            "https://mcp.atlassian.com/v2/mcp?tools=all"
        );
        assert!(AtlassianConnector::ROVO_MCP_URL.starts_with(AtlassianConnector::ROVO_RESOURCE));
    }

    #[test]
    fn rovo_scopes_never_include_delete_or_manage() {
        let config = AtlassianConnector::rovo_oauth_config();
        let jira = &config.scopes["jira"];
        assert!(
            jira.write
                .contains(&"write:jira:agent-interface".to_string())
        );
        assert!(!jira.read.iter().any(|scope| scope.starts_with("write:")));
        for set in config.scopes.values() {
            for scope in set.read.iter().chain(&set.write) {
                assert!(!scope.starts_with("delete:") && !scope.starts_with("manage:"));
            }
        }
    }

    #[test]
    fn rovo_policy_keeps_everyday_tools_and_hides_the_rest() {
        let policy = AtlassianConnector::rovo_tool_policy();
        // Everyday writes stay available even if Rovo marks them destructive.
        for tool in [
            "createJiraIssue",
            "transitionJiraIssue",
            "addOrEditJiraIssueComment",
            "createConfluenceContent",
            "updateConfluenceContent",
        ] {
            assert_eq!(
                policy.tool_mode(tool, Some(false), Some(true)),
                Some(ActionMode::Write),
                "{tool}"
            );
        }
        // Reads stay reads even if Rovo leaves out readOnlyHint.
        assert_eq!(
            policy.tool_mode("searchJiraIssuesUsingJql", None, None),
            Some(ActionMode::Read)
        );
        assert_eq!(
            policy.tool_mode("getConfluenceContent", Some(false), None),
            Some(ActionMode::Read)
        );
        for hidden in [
            "deleteJiraIssue",
            "deleteJiraComment",
            "createJiraProject",
            "updateJiraScreen",
            "removeConfluenceContentPermissions",
            "enableConfluencePublicLink",
            "search",
            "discover",
            "executeDestructive",
        ] {
            assert_eq!(
                policy.tool_mode(hidden, Some(false), None),
                None,
                "{hidden}"
            );
        }
    }

    #[test]
    fn rovo_headers_require_only_the_per_user_access_token() {
        let headers = AtlassianConnector::rovo_headers(&McpCredentials {
            credentials: json!({"access_token": "user-token", "sa_token": "must-not-be-used"}),
            ..Default::default()
        })
        .unwrap();
        assert_eq!(headers.get("Authorization").unwrap(), "Bearer user-token");
        assert!(
            AtlassianConnector::rovo_headers(&McpCredentials {
                credentials: json!({"sa_token": "service-token"}),
                ..Default::default()
            })
            .unwrap_err()
            .to_string()
            .contains("per-user OAuth access_token")
        );
    }

    #[test]
    fn rovo_cloud_id_comes_from_the_admin_credential_site() {
        assert!(
            AtlassianConnector::rovo_tool_policy()
                .filled_arguments
                .contains("cloudId")
        );
        let request = |settings: JsonValue| -> ActionRequest {
            serde_json::from_value(json!({
                "action": "getJiraIssue",
                "credential_settings": settings,
            }))
            .unwrap()
        };
        assert_eq!(
            AtlassianConnector::admin_site(&request(json!({"domain": "acme.atlassian.net"})))
                .unwrap(),
            Some("acme.atlassian.net".to_string())
        );
        assert_eq!(
            AtlassianConnector::admin_site(&request(json!({}))).unwrap(),
            None
        );
        assert!(AtlassianConnector::admin_site(&request(json!({"domain": 7}))).is_err());
    }

    #[test]
    fn a_user_login_without_an_admin_site_uses_its_only_site() {
        let site =
            |id: &str| json!({"id": id, "url": format!("https://{id}.atlassian.net"), "name": id});
        assert_eq!(
            AtlassianConnector::only_site(&json!([site("one"), site("one")]).to_string()).unwrap(),
            "one"
        );
        assert!(
            AtlassianConnector::only_site(&json!([site("one"), site("two")]).to_string()).is_err()
        );
        assert!(AtlassianConnector::only_site("[]").is_err());
        assert!(AtlassianConnector::only_site("not json").is_err());
    }

    #[test]
    fn rovo_tools_belong_to_their_own_product() {
        let policy = AtlassianConnector::rovo_tool_policy();
        let product = |tool: &str| policy.tool_source_types.get(tool).cloned();
        assert_eq!(product("createJiraIssue"), Some(vec!["jira".to_string()]));
        assert_eq!(
            product("createConfluenceContent"),
            Some(vec!["confluence".to_string()])
        );
        assert_eq!(product("atlassianUserInfo"), None);
    }
}
