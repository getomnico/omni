use anyhow::Result;
use dotenvy::dotenv;
use omni_connector_sdk::SdkClient;
use omni_connector_sdk::telemetry::{self, TelemetryConfig};
use omni_connector_sdk::{ServerConfig, serve_with_extra_routes};
use std::sync::Arc;
use tracing::info;

use omni_connector_sdk::RateLimiter;
use omni_google_connector::admin::AdminClient;
use omni_google_connector::auth::google_max_retries;
use omni_google_connector::config::GoogleConnectorConfig;
use omni_google_connector::connector::GoogleConnector;
use omni_google_connector::routes;
use omni_google_connector::sync::SyncManager;

#[tokio::main]
async fn main() -> Result<()> {
    dotenv().ok();

    let telemetry_config = TelemetryConfig::from_env("omni-google-connector");
    telemetry::init_telemetry(telemetry_config)?;

    info!("Starting Google Connector");

    let config = GoogleConnectorConfig::from_env();

    let api_rate_limit = std::env::var("GOOGLE_API_RATE_LIMIT")
        .unwrap_or_else(|_| "180".to_string())
        .parse::<u32>()
        .unwrap_or(180);
    let max_retries = google_max_retries();
    let rate_limiter = Arc::new(RateLimiter::new(api_rate_limit, max_retries));
    let admin_client = Arc::new(AdminClient::with_rate_limiter(rate_limiter.clone()));

    let sdk_client = SdkClient::from_env()?;

    let sync_manager = Arc::new(SyncManager::new(
        Arc::clone(&admin_client),
        sdk_client,
        config.webhook_url.clone(),
    ));

    {
        let processor_sync_manager = Arc::clone(&sync_manager);
        tokio::spawn(async move {
            processor_sync_manager.run_webhook_processor().await;
        });
        info!("Webhook debounce processor started");
    }

    let extra_routes = routes::build_router(Arc::clone(&sync_manager), Arc::clone(&admin_client));
    let connector = GoogleConnector::new(Arc::clone(&sync_manager), Arc::clone(&admin_client))
        .with_domain_wide_delegation(config.domain_wide_delegation);

    serve_with_extra_routes(connector, ServerConfig::from_env()?, extra_routes).await
}
