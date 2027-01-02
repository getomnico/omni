use std::collections::{HashMap, HashSet};
use std::result::Result as StdResult;
use std::sync::Arc;
use std::time::Duration;

use anyhow::{Result, anyhow};
use async_trait::async_trait;
use omni_connector_sdk::{
    ActionMode, Connector, HttpMcpServer, McpCredentials, McpServer, McpToolPolicy,
    OAuthManifestConfig, OAuthScopeSet, OAuthTokenEndpointAuthMethod, SearchOperator,
    ServiceCredential, Source, SyncContext, SyncRequestValidationError, SyncType,
};
use serde_json::Value as JsonValue;
use tracing::{info, warn};

use crate::models::{SlackConnectorState, SlackCredentials};
use crate::socket::SocketModeManager;
use crate::sync::SyncManager;

/// Cadence for `ctx.heartbeat()` calls inside the realtime watcher. Must be
/// well below the connector-manager's `stale_sync_timeout_minutes` so a quiet
/// Socket Mode connection isn't swept as a dead sync.
const REALTIME_HEARTBEAT_INTERVAL: Duration = Duration::from_secs(30);

/// Slack's hosted MCP server. Tools run on each user's own `xoxp-` token. The
/// bot and app tokens only power sync and Socket Mode.
const SLACK_MCP_URL: &str = "https://mcp.slack.com/mcp";

/// Tools the agent may read with. Anything not listed here or in
/// [`SLACK_WRITE_TOOLS`] is hidden, including lists and to-do editing.
const SLACK_READ_TOOLS: &[&str] = &[
    "slack_search_public",
    "slack_search_public_and_private",
    "slack_search_channels",
    "slack_search_users",
    "slack_read_channel",
    "slack_read_thread",
    "slack_read_canvas",
    "slack_read_user_profile",
];

const SLACK_WRITE_TOOLS: &[&str] = &[
    "slack_send_message",
    "slack_add_reaction",
    "slack_create_canvas",
    "slack_update_canvas",
];

pub struct SlackConnector {
    sync_manager: Arc<SyncManager>,
    socket_manager: Arc<SocketModeManager>,
}

impl SlackConnector {
    pub fn new(sync_manager: Arc<SyncManager>, socket_manager: Arc<SocketModeManager>) -> Self {
        Self {
            sync_manager,
            socket_manager,
        }
    }

    /// Long-running watcher invoked when the connector-manager triggers a
    /// `Realtime` sync. Maintains a Socket Mode connection for the source
    /// until the sync is cancelled; per-channel work is driven from the
    /// Socket Mode handler (see `socket::handle_event`).
    async fn run_realtime(&self, creds: ServiceCredential, ctx: SyncContext) -> Result<()> {
        let source_id = ctx.source_id().to_string();
        let creds: SlackCredentials = serde_json::from_value(creds.credentials)
            .map_err(|e| anyhow::anyhow!("Failed to decode Slack credentials: {}", e))?;
        let app_token = creds
            .app_token
            .filter(|token| !token.trim().is_empty())
            .ok_or_else(|| {
                anyhow::anyhow!("Slack realtime sync requires `app_token` in service credentials")
            })?;

        info!(source_id, "Starting Slack realtime watcher");
        self.socket_manager
            .start_connection(
                source_id.clone(),
                app_token,
                self.sync_manager.sdk_client().clone(),
                Some(self.sync_manager.clone()),
            )
            .await;

        let mut heartbeat_ticker = tokio::time::interval(REALTIME_HEARTBEAT_INTERVAL);
        heartbeat_ticker.tick().await;
        while !ctx.is_cancelled() {
            tokio::select! {
                _ = heartbeat_ticker.tick() => {
                    if let Err(e) = ctx.heartbeat().await {
                        warn!(source_id, error = %e, "Realtime heartbeat failed");
                    }
                }
                _ = tokio::time::sleep(Duration::from_millis(500)) => {}
            }
        }

        self.socket_manager.stop_connection(&source_id).await;
        info!(source_id, "Slack realtime watcher stopped");
        ctx.cancel().await?;
        Ok(())
    }

    /// Slack hides tools whose scopes the token lacks, so this covers every
    /// tool in the allowlist and nothing that deletes or administers.
    fn slack_scopes() -> OAuthScopeSet {
        let scopes = |list: &[&str]| list.iter().map(|s| s.to_string()).collect::<Vec<_>>();
        OAuthScopeSet {
            read: scopes(&[
                "search:read.public",
                "search:read.private",
                "search:read.im",
                "search:read.mpim",
                "search:read.files",
                "search:read.users",
                "channels:history",
                "groups:history",
                "im:history",
                "mpim:history",
                "channels:read",
                "groups:read",
                "im:read",
                "mpim:read",
                "users:read",
                "users:read.email",
                "canvases:read",
                "reactions:read",
            ]),
            write: scopes(&["chat:write", "reactions:write", "canvases:write"]),
        }
    }

    fn slack_tool_policy() -> McpToolPolicy {
        let read = SLACK_READ_TOOLS.iter().map(|n| (*n, ActionMode::Read));
        let write = SLACK_WRITE_TOOLS.iter().map(|n| (*n, ActionMode::Write));
        let mode_overrides: HashMap<String, ActionMode> = read
            .chain(write)
            .map(|(name, mode)| (name.to_string(), mode))
            .collect();
        McpToolPolicy {
            allowed_tools: Some(mode_overrides.keys().cloned().collect::<HashSet<_>>()),
            mode_overrides,
            ..Default::default()
        }
    }

    fn slack_oauth_config() -> OAuthManifestConfig {
        OAuthManifestConfig {
            provider: "slack".to_string(),
            auth_endpoint: "https://slack.com/oauth/v2_user/authorize".to_string(),
            token_endpoint: "https://slack.com/api/oauth.v2.user.access".to_string(),
            userinfo_endpoint: None,
            userinfo_email_field: "email".to_string(),
            identity_scopes: Vec::new(),
            scopes: HashMap::from([("slack".to_string(), Self::slack_scopes())]),
            extra_auth_params: HashMap::new(),
            scope_separator: ",".to_string(),
            enrich_endpoint: None,
            // Slack's MCP server has no dynamic client registration, so the
            // admin enters the client ID and secret of their own Slack app.
            registration_endpoint: None,
            registration_requires_initial_access_token: false,
            token_response_fields: Vec::new(),
            token_endpoint_auth_method: OAuthTokenEndpointAuthMethod::ClientSecretPost,
            resource: None,
            issuer_source_config_key: None,
            client_config_provider_template: None,
            pkce_required: false,
            grant_types: None,
            validate_endpoint_urls: false,
            supports_org_oauth: true,
        }
    }

    fn slack_mcp_headers(credentials: &McpCredentials) -> Result<HashMap<String, String>> {
        let token = credentials
            .credentials
            .get("access_token")
            .and_then(JsonValue::as_str)
            .ok_or_else(|| anyhow!("Slack MCP requires a per-user OAuth access_token"))?;
        if !token.starts_with("xoxp-") {
            return Err(anyhow!(
                "Slack MCP requires a user token (xoxp-); bot and app tokens only power sync"
            ));
        }
        Ok(HashMap::from([(
            "Authorization".to_string(),
            format!("Bearer {token}"),
        )]))
    }
}

#[async_trait]
impl Connector for SlackConnector {
    type Config = JsonValue;
    type Credentials = SlackCredentials;
    type State = SlackConnectorState;

    fn name(&self) -> &'static str {
        "slack"
    }

    fn version(&self) -> &'static str {
        env!("CARGO_PKG_VERSION")
    }

    fn display_name(&self) -> String {
        "Slack".to_string()
    }

    fn description(&self) -> Option<String> {
        Some("Connect to Slack messages and files".to_string())
    }

    fn source_types(&self) -> Vec<String> {
        vec!["slack".to_string()]
    }

    fn sync_modes(&self) -> Vec<SyncType> {
        vec![SyncType::Full, SyncType::Incremental, SyncType::Realtime]
    }

    fn mcp_server(&self) -> Option<McpServer> {
        Some(McpServer::Http(HttpMcpServer::new(SLACK_MCP_URL)))
    }

    async fn prepare_mcp_headers(
        &self,
        credentials: &McpCredentials,
    ) -> Result<HashMap<String, String>> {
        Self::slack_mcp_headers(credentials)
    }

    fn oauth_config(&self) -> Option<OAuthManifestConfig> {
        Some(Self::slack_oauth_config())
    }

    fn mcp_tool_policy(&self) -> McpToolPolicy {
        Self::slack_tool_policy()
    }

    fn search_operators(&self) -> Vec<SearchOperator> {
        vec![SearchOperator {
            operator: "channel".to_string(),
            attribute_key: "channel_name".to_string(),
            value_type: "text".to_string(),
        }]
    }

    async fn validate_sync_request(
        &self,
        _source: &Source,
        credentials: Option<&ServiceCredential>,
        sync_type: SyncType,
    ) -> StdResult<(), SyncRequestValidationError> {
        if sync_type != SyncType::Realtime {
            return Ok(());
        }

        let Some(credentials) = credentials else {
            return Err(SyncRequestValidationError::BadRequest(
                "Slack realtime sync requires credentials".to_string(),
            ));
        };
        let creds: SlackCredentials =
            serde_path_to_error::deserialize(credentials.credentials.clone()).map_err(|e| {
                SyncRequestValidationError::BadRequest(format!(
                    "Failed to decode Slack credentials: {}",
                    e
                ))
            })?;

        if creds
            .app_token
            .as_deref()
            .is_some_and(|token| !token.trim().is_empty())
        {
            Ok(())
        } else {
            Err(SyncRequestValidationError::Unavailable(
                "Slack realtime sync is not available because no app token is configured"
                    .to_string(),
            ))
        }
    }

    async fn sync(
        &self,
        source: Source,
        credentials: Option<ServiceCredential>,
        state: Option<Self::State>,
        ctx: SyncContext,
    ) -> Result<()> {
        let creds =
            credentials.ok_or_else(|| anyhow::anyhow!("Slack sync requires credentials"))?;

        match ctx.sync_mode() {
            SyncType::Full | SyncType::Incremental => {
                self.sync_manager.run_sync(source, creds, state, ctx).await
            }
            SyncType::Realtime => self.run_realtime(creds, ctx).await,
        }
    }

    async fn cancel(&self, _sync_run_id: &str) -> bool {
        // SDK owns the cancellation flag (exposed via SyncContext); just ack.
        true
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use omni_connector_sdk::SdkClient;
    use serde_json::json;
    use shared::models::{AuthType, IntegrationType, SourceScope, UserFilterMode};
    use shared::test_utils::TEST_CALLER_SECRET;
    use time::OffsetDateTime;

    fn connector() -> SlackConnector {
        SlackConnector::new(
            Arc::new(SyncManager::new(
                SdkClient::new("http://127.0.0.1:0", TEST_CALLER_SECRET).unwrap(),
            )),
            Arc::new(SocketModeManager::new()),
        )
    }

    fn source() -> Source {
        let now = OffsetDateTime::now_utc();
        Source {
            id: "source-1".to_string(),
            name: "Slack".to_string(),
            source_type: "slack".to_string(),
            integration_type: IntegrationType::Connector,
            config: json!({}),
            is_active: true,
            is_deleted: false,
            scope: SourceScope::Org,
            user_filter_mode: UserFilterMode::All,
            user_whitelist: None,
            user_blacklist: None,
            connector_state: None,
            checkpoint: None,
            sync_interval_seconds: Some(3600),
            created_at: now,
            updated_at: now,
            created_by: "01JGF7V3E0Y2R1X8P5Q7W9T4N6".to_string(),
        }
    }

    fn credentials(credentials: serde_json::Value) -> ServiceCredential {
        let now = OffsetDateTime::now_utc();
        ServiceCredential {
            id: "creds-1".to_string(),
            source_id: "source-1".to_string(),
            user_id: None,
            provider: "slack".to_string(),
            auth_type: AuthType::BotToken,
            principal_email: None,
            credentials,
            config: json!({}),
            expires_at: None,
            last_validated_at: None,
            created_at: now,
            updated_at: now,
        }
    }

    #[test]
    fn slack_oauth_uses_the_user_token_flow_with_a_customer_app() {
        let config = SlackConnector::slack_oauth_config();
        assert_eq!(
            config.auth_endpoint,
            "https://slack.com/oauth/v2_user/authorize"
        );
        assert_eq!(
            config.token_endpoint,
            "https://slack.com/api/oauth.v2.user.access"
        );
        assert!(config.registration_endpoint.is_none());
        assert_eq!(config.scope_separator, ",");
        assert_eq!(
            config.token_endpoint_auth_method,
            OAuthTokenEndpointAuthMethod::ClientSecretPost
        );
        let scopes = &config.scopes["slack"];
        assert!(scopes.write.contains(&"chat:write".to_string()));
        assert!(scopes.write.contains(&"reactions:write".to_string()));
        assert!(
            !scopes.read.iter().any(|s| s.ends_with(":write")),
            "read set must not grant writes"
        );
    }

    #[test]
    fn slack_policy_marks_writes_and_hides_the_rest() {
        let policy = SlackConnector::slack_tool_policy();
        for tool in ["slack_send_message", "slack_add_reaction"] {
            assert_eq!(
                policy.tool_mode(tool, None, None),
                Some(ActionMode::Write),
                "{tool}"
            );
        }
        assert_eq!(
            policy.tool_mode("slack_read_thread", None, None),
            Some(ActionMode::Read)
        );
        for hidden in [
            "slack_create_todo",
            "slack_update_list_item",
            "slack_delete_message",
        ] {
            assert_eq!(
                policy.tool_mode(hidden, Some(false), None),
                None,
                "{hidden}"
            );
        }
    }

    #[test]
    fn slack_headers_accept_only_user_tokens() {
        let creds = |value: JsonValue| McpCredentials {
            credentials: value,
            ..Default::default()
        };
        let headers =
            SlackConnector::slack_mcp_headers(&creds(json!({"access_token": "xoxp-1"}))).unwrap();
        assert_eq!(headers["Authorization"], "Bearer xoxp-1");
        for bad in [
            json!({"access_token": "xoxb-1"}),
            json!({"bot_token": "xoxb-1", "app_token": "xapp-1"}),
        ] {
            assert!(SlackConnector::slack_mcp_headers(&creds(bad)).is_err());
        }
    }

    #[tokio::test]
    async fn realtime_requires_app_token() {
        let connector = connector();
        let source = source();
        let creds = credentials(json!({ "bot_token": "xoxb-test" }));

        assert!(
            connector
                .validate_sync_request(&source, Some(&creds), SyncType::Realtime)
                .await
                .is_err()
        );
        assert!(
            connector
                .validate_sync_request(&source, Some(&creds), SyncType::Full)
                .await
                .is_ok()
        );
    }

    #[tokio::test]
    async fn malformed_credentials_are_bad_request() {
        let connector = connector();
        let source = source();
        let creds = credentials(json!({ "bot_token": 123 }));

        let error = connector
            .validate_sync_request(&source, Some(&creds), SyncType::Realtime)
            .await
            .expect_err("malformed credentials should fail before starting");

        assert!(matches!(error, SyncRequestValidationError::BadRequest(_)));
    }
}
