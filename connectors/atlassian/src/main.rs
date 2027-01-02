use anyhow::Result;
use dotenvy::dotenv;
use omni_atlassian_connector::connector::AtlassianConnector;
use omni_atlassian_connector::sync::SyncManager;
use omni_connector_sdk::telemetry::{self, TelemetryConfig};
use omni_connector_sdk::{SdkClient, ServerConfig, serve_with_config};
use std::sync::Arc;
use tracing::info;

#[tokio::main]
async fn main() -> Result<()> {
    dotenv().ok();

    let telemetry_config = TelemetryConfig::from_env("omni-atlassian-connector");
    telemetry::init_telemetry(telemetry_config)?;

    info!("Starting Atlassian Connector");

    let sdk_client = SdkClient::from_env()?;

    let sync_manager = Arc::new(SyncManager::new(sdk_client));

    let connector = AtlassianConnector::new(sync_manager);

    serve_with_config(connector, ServerConfig::from_env()?).await
}
