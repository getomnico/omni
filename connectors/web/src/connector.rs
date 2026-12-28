use anyhow::{Context, Result};
use async_trait::async_trait;
use omni_connector_sdk::{
    Connector, SdkClient, ServiceCredential, Source, SourceScope, SourceTypeAliases, SyncContext,
    SyncType,
};
use serde_json::Value as JsonValue;
use std::sync::Arc;

use crate::config::WebSourceConfig;
use crate::models::WebConnectorState;
use crate::sync::{PageSource, SyncManager};

pub struct WebConnector {
    sync_manager: SyncManager,
}

impl WebConnector {
    pub fn new(sdk_client: SdkClient) -> Self {
        Self {
            sync_manager: SyncManager::new(sdk_client),
        }
    }

    pub fn with_page_source(sdk_client: SdkClient, page_source: Arc<dyn PageSource>) -> Self {
        Self {
            sync_manager: SyncManager::with_page_source(sdk_client, page_source),
        }
    }
}

#[async_trait]
impl Connector for WebConnector {
    type Config = WebSourceConfig;
    type Credentials = JsonValue;
    type State = WebConnectorState;

    fn name(&self) -> &'static str {
        "web"
    }

    fn version(&self) -> &'static str {
        env!("CARGO_PKG_VERSION")
    }

    fn source_types(&self) -> Vec<String> {
        vec!["web".to_string()]
    }

    fn source_type_aliases(&self) -> Vec<SourceTypeAliases> {
        vec![SourceTypeAliases {
            source_type: "web".to_string(),
            aliases: vec!["website".to_string()],
        }]
    }

    fn display_name(&self) -> String {
        "Web".to_string()
    }

    fn description(&self) -> Option<String> {
        Some("Index content from websites and documentation sites".to_string())
    }

    fn sync_modes(&self) -> Vec<SyncType> {
        vec![SyncType::Full, SyncType::Incremental]
    }

    fn requires_credentials(&self) -> bool {
        false
    }

    async fn sync(
        &self,
        source: Source,
        _credentials: Option<ServiceCredential>,
        state: Option<WebConnectorState>,
        ctx: SyncContext,
    ) -> Result<()> {
        let source_config = source_config(source)?;
        self.sync_manager.run_sync(source_config, state, ctx).await
    }
}

fn source_config(source: Source) -> Result<WebSourceConfig> {
    let mut config: WebSourceConfig =
        serde_json::from_value(source.config).context("Failed to decode web source config")?;
    // Only admins can set up org sources. Older versions let anyone save a personal web source,
    // with any settings.
    config.private_network &= source.scope == SourceScope::Org;
    Ok(config)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn only_org_sources_can_be_on_a_private_network() {
        for (scope, private) in [("org", true), ("user", false)] {
            let source: Source = serde_json::from_value(serde_json::json!({
                "id": "s",
                "name": "wiki",
                "source_type": "web",
                "config": {"root_url": "http://wiki.corp.example/", "private_network": true},
                "is_active": true,
                "is_deleted": false,
                "scope": scope,
                "user_filter_mode": "all",
                "created_at": "2026-01-01T00:00:00Z",
                "updated_at": "2026-01-01T00:00:00Z",
                "created_by": "u",
            }))
            .unwrap();
            assert_eq!(source_config(source).unwrap().private_network, private);
        }
    }
}
