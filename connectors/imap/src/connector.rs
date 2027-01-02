use anyhow::{Context, Result, anyhow};
use async_imap::error::Error as ImapError;
use async_trait::async_trait;
use axum::http::StatusCode;
use axum::response::Response;
use omni_connector_sdk::{
    ActionCredentialScope, ActionDefinition, ActionResponse, Connector, SearchOperator,
    ServiceCredential, Source, SourceTypeAliases, SyncContext, SyncType,
};
use serde_json::{Value as JsonValue, json};
use std::sync::Arc;
use std::time::Duration;
use tokio::time::timeout;
use tracing::warn;

use crate::client::ImapSession;
use crate::config::{ImapAccountConfig, ImapCredentials};
use crate::models::ImapConnectorState;
use crate::sync::SyncManager;

/// The connector manager gives up on an action after 30 seconds, so a server that never
/// answers has to be reported before then.
const ACTION_CONNECT_TIMEOUT: Duration = Duration::from_secs(20);

pub struct ImapConnector {
    sync_manager: Arc<SyncManager>,
}

impl ImapConnector {
    pub fn new(sync_manager: Arc<SyncManager>) -> Self {
        Self { sync_manager }
    }

    async fn run_action(
        action: &str,
        config: &ImapAccountConfig,
        credentials: &ImapCredentials,
    ) -> Result<JsonValue> {
        let connected = timeout(
            ACTION_CONNECT_TIMEOUT,
            ImapSession::connect(config, &credentials.username, &credentials.password),
        )
        .await
        .unwrap_or_else(|_| Err(anyhow!("Timed out connecting to the IMAP server")));
        let mut session = match connected {
            Ok(session) => session,
            // The check itself worked, so its answer is a result and not a failed action.
            Err(e) if action == "validate_credentials" => {
                warn!("IMAP credentials check failed: {:#}", e);
                let refused = matches!(
                    e.downcast_ref::<ImapError>(),
                    Some(ImapError::No(_) | ImapError::Bad(_))
                );
                let reason = if refused { "login" } else { "server" };
                return Ok(json!({ "authenticated": false, "reason": reason }));
            }
            Err(e) => return Err(e),
        };
        let result = match action {
            "validate_credentials" => Ok(json!({ "authenticated": true })),
            "list_folders" => session
                .list_folders()
                .await
                .map(|f| json!({ "folders": f.into_iter().map(|f| f.name).collect::<Vec<_>>() })),
            other => Err(anyhow!("Action not supported: {}", other)),
        };
        session.logout().await;
        result
    }
}

#[async_trait]
impl Connector for ImapConnector {
    type Config = ImapAccountConfig;
    type Credentials = ImapCredentials;
    type State = ImapConnectorState;

    fn name(&self) -> &'static str {
        "imap"
    }

    fn version(&self) -> &'static str {
        env!("CARGO_PKG_VERSION")
    }

    fn display_name(&self) -> String {
        "IMAP".to_string()
    }

    fn description(&self) -> Option<String> {
        Some("Index emails from any IMAP-compatible mailbox".to_string())
    }

    fn source_types(&self) -> Vec<String> {
        vec!["imap".to_string()]
    }

    fn source_type_aliases(&self) -> Vec<SourceTypeAliases> {
        vec![SourceTypeAliases {
            source_type: "imap".to_string(),
            aliases: vec!["email".to_string(), "mail".to_string()],
        }]
    }

    fn sync_modes(&self) -> Vec<SyncType> {
        vec![SyncType::Full, SyncType::Incremental]
    }

    fn read_only(&self) -> bool {
        true
    }

    fn actions(&self) -> Vec<ActionDefinition> {
        vec![
            ActionDefinition {
                origin: Default::default(),
                name: "validate_credentials".to_string(),
                description: "Test IMAP connection with the provided credentials".to_string(),
                mode: omni_connector_sdk::ActionMode::Read,
                credential_scope: ActionCredentialScope::Org,
                input_schema: json!({ "type": "object", "properties": {} }),
                // Setup/util action with no chat-facing use: hidden from every
                // chat/MCP tool surface, admins included, but still in the
                // manifest (Read mode) and dispatchable by name.
                required_scopes: None,
                source_types: Vec::new(),
                admin_only: false,
                actor_scoped: false,
                hidden: true,
            },
            ActionDefinition {
                origin: Default::default(),
                name: "list_folders".to_string(),
                description: "List accessible IMAP mailbox folders".to_string(),
                mode: omni_connector_sdk::ActionMode::Read,
                credential_scope: ActionCredentialScope::Org,
                input_schema: json!({ "type": "object", "properties": {} }),
                // Setup/util action with no chat-facing use: hidden from every
                // chat/MCP tool surface, admins included, but still in the
                // manifest (Read mode) and dispatchable by name.
                required_scopes: None,
                source_types: Vec::new(),
                admin_only: false,
                actor_scoped: false,
                hidden: true,
            },
        ]
    }

    fn search_operators(&self) -> Vec<SearchOperator> {
        vec![
            SearchOperator {
                operator: "from".to_string(),
                attribute_key: "from".to_string(),
                value_type: "person".to_string(),
            },
            SearchOperator {
                operator: "folder".to_string(),
                attribute_key: "folder".to_string(),
                value_type: "text".to_string(),
            },
            SearchOperator {
                operator: "subject".to_string(),
                attribute_key: "subject".to_string(),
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
        let config = ImapAccountConfig::from_source_config(&source.config)?;
        let creds = credentials.ok_or_else(|| anyhow!("IMAP sync requires credentials"))?;
        let typed_creds: ImapCredentials = serde_json::from_value(creds.credentials)
            .context("Failed to decode IMAP credentials")?;
        self.sync_manager
            .run_sync(config, typed_creds, state, ctx)
            .await
    }

    async fn execute_action(
        &self,
        action: &str,
        _params: JsonValue,
        credentials: Option<ServiceCredential>,
        source: Option<Source>,
        _actor_email: Option<String>,
    ) -> Result<Response> {
        match action {
            "validate_credentials" | "list_folders" => {
                let Some(source) = source else {
                    return Ok(ActionResponse::failure(
                        "IMAP actions require a saved source".to_string(),
                    )
                    .into_response());
                };
                // The login goes to the host in this config, so it never comes from the
                // caller's params.
                let config = match ImapAccountConfig::from_source_config(&source.config) {
                    Ok(c) => c,
                    Err(e) => return Ok(ActionResponse::failure(e.to_string()).into_response()),
                };
                let creds = match credentials {
                    Some(c) => c,
                    None => {
                        return Ok(ActionResponse::failure(
                            "IMAP action requires credentials".to_string(),
                        )
                        .into_response());
                    }
                };
                let typed_creds: ImapCredentials = match serde_json::from_value(creds.credentials)
                    .context("Failed to decode IMAP credentials")
                {
                    Ok(c) => c,
                    Err(e) => return Ok(ActionResponse::failure(e.to_string()).into_response()),
                };
                match Self::run_action(action, &config, &typed_creds).await {
                    Ok(result) => Ok(ActionResponse::success(result).into_response()),
                    Err(e) => Ok(ActionResponse::failure(e.to_string()).into_response()),
                }
            }
            _ => Ok(ActionResponse::not_supported(action)
                .into_response_with_status(StatusCode::NOT_FOUND)),
        }
    }

    async fn cancel(&self, _sync_run_id: &str) -> bool {
        // The SDK's own cancellation flag (exposed via SyncContext) is the
        // source of truth; we just acknowledge the request.
        true
    }
}
