use anyhow::{Context, Result, anyhow};
use async_trait::async_trait;
use omni_connector_sdk::{
    Connector, HttpMcpServer, McpCredentials, McpServer, OAuthManifestConfig, OAuthScopeSet,
    OAuthTokenEndpointAuthMethod, SearchOperator, ServiceCredential, Source, SyncContext, SyncType,
};
use serde::{Deserialize, Serialize};
use serde_json::Value as JsonValue;
use std::collections::HashMap;

use crate::client::FirefliesClient;
use crate::config::FIREFLIES_MCP_URL;
use crate::sync::run_sync;

#[derive(Debug, Deserialize)]
pub struct FirefliesCredentials {
    pub api_key: String,
}

#[derive(Debug, Default, Deserialize, Serialize)]
pub struct FirefliesState {
    pub last_sync_time: Option<String>,
}

pub struct FirefliesConnector {
    client: FirefliesClient,
}

impl FirefliesConnector {
    pub fn new() -> Self {
        Self {
            client: FirefliesClient::new(),
        }
    }
}

impl Default for FirefliesConnector {
    fn default() -> Self {
        Self::new()
    }
}

#[async_trait]
impl Connector for FirefliesConnector {
    type Config = JsonValue;
    type Credentials = FirefliesCredentials;
    type State = FirefliesState;

    fn name(&self) -> &'static str {
        "fireflies"
    }

    fn version(&self) -> &'static str {
        env!("CARGO_PKG_VERSION")
    }

    fn display_name(&self) -> String {
        "Fireflies".to_string()
    }

    fn description(&self) -> Option<String> {
        Some("Search your meeting transcripts".to_string())
    }

    fn source_types(&self) -> Vec<String> {
        vec!["fireflies".to_string()]
    }

    fn sync_modes(&self) -> Vec<SyncType> {
        vec![SyncType::Full, SyncType::Incremental]
    }

    fn search_operators(&self) -> Vec<SearchOperator> {
        [("organizer", "organizer"), ("participant", "participants")]
            .into_iter()
            .map(|(operator, attribute_key)| SearchOperator {
                operator: operator.to_string(),
                attribute_key: attribute_key.to_string(),
                value_type: "person".to_string(),
            })
            .collect()
    }

    fn mcp_server(&self) -> Option<McpServer> {
        Some(McpServer::Http(HttpMcpServer::new(FIREFLIES_MCP_URL)))
    }

    /// Tool calls get the person's own token. The organization's API key comes
    /// here only to list the tools: the connector manager never runs a tool
    /// with it, as the connector has a sign-in of its own.
    async fn prepare_mcp_headers(
        &self,
        credentials: &McpCredentials,
    ) -> Result<HashMap<String, String>> {
        let token = ["access_token", "api_key"]
            .iter()
            .find_map(|key| credentials.credentials.get(key)?.as_str())
            .ok_or_else(|| anyhow!("Fireflies MCP needs a sign-in or an API key"))?;
        Ok(HashMap::from([(
            "Authorization".to_string(),
            format!("Bearer {token}"),
        )]))
    }

    fn oauth_config(&self) -> Option<OAuthManifestConfig> {
        Some(oauth_config())
    }

    async fn sync(
        &self,
        _source: Source,
        credentials: Option<ServiceCredential>,
        state: Option<Self::State>,
        ctx: SyncContext,
    ) -> Result<()> {
        let creds = credentials.ok_or_else(|| anyhow!("Fireflies sync requires credentials"))?;
        let typed: FirefliesCredentials = serde_json::from_value(creds.credentials)
            .context("Failed to decode Fireflies credentials")?;
        run_sync(&self.client, &typed.api_key, state, ctx).await
    }

    async fn cancel(&self, _sync_run_id: &str) -> bool {
        // SDK owns the cancellation flag (exposed via SyncContext); just ack.
        true
    }
}

fn oauth_config() -> OAuthManifestConfig {
    OAuthManifestConfig {
        provider: "fireflies".to_string(),
        auth_endpoint: "https://api.fireflies.ai/authorize".to_string(),
        token_endpoint: "https://api.fireflies.ai/token".to_string(),
        userinfo_endpoint: None,
        userinfo_email_field: "email".to_string(),
        identity_scopes: vec!["profile".to_string(), "email".to_string()],
        scopes: HashMap::from([(
            "fireflies".to_string(),
            // Omni offers a sign-in only for a tool mode that has a scope, and
            // Fireflies has no scope for reading meetings. meetings.upload is
            // its only one for changing them.
            OAuthScopeSet {
                read: vec!["email".to_string()],
                write: vec!["meetings.upload".to_string()],
            },
        )]),
        extra_auth_params: HashMap::from([("resource".to_string(), FIREFLIES_MCP_URL.to_string())]),
        scope_separator: " ".to_string(),
        enrich_endpoint: None,
        registration_endpoint: Some("https://api.fireflies.ai/register".to_string()),
        registration_requires_initial_access_token: false,
        token_response_fields: Vec::new(),
        token_endpoint_auth_method: OAuthTokenEndpointAuthMethod::None,
        resource: Some(FIREFLIES_MCP_URL.to_string()),
        issuer_source_config_key: None,
        client_config_provider_template: None,
        pkce_required: true,
        grant_types: Some(vec![
            "authorization_code".to_string(),
            "refresh_token".to_string(),
        ]),
        validate_endpoint_urls: false,
        supports_org_oauth: false,
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    async fn authorization(credentials: JsonValue) -> Result<String> {
        let credentials = McpCredentials {
            credentials,
            ..Default::default()
        };
        let mut headers = FirefliesConnector::new()
            .prepare_mcp_headers(&credentials)
            .await?;
        headers
            .remove("Authorization")
            .context("no Authorization header")
    }

    #[tokio::test]
    async fn mcp_uses_the_persons_token_before_an_api_key() -> Result<()> {
        let both = json!({"access_token": "person", "api_key": "organization"});
        assert_eq!(authorization(both).await?, "Bearer person");
        let key = json!({"api_key": "organization"});
        assert_eq!(authorization(key).await?, "Bearer organization");
        assert!(authorization(json!({})).await.is_err());
        Ok(())
    }

    #[test]
    fn people_can_sign_in_to_read_and_to_write() {
        let scopes = &oauth_config().scopes["fireflies"];
        assert!(!scopes.read.is_empty());
        assert!(!scopes.write.is_empty());
    }
}
