use shared::test_utils::{TEST_CALLER_SECRET, test_callers};
use std::sync::Arc;
use std::sync::atomic::AtomicBool;

use anyhow::Result;
use omni_connector_manager::connector_auth::ConnectorSecrets;
use omni_connector_manager::{
    AppState, config::ConnectorManagerConfig, create_app, remote_mcp::gateway::RemoteMcpGateway,
    sync_manager::SyncManager,
};
use omni_connector_sdk::{SdkClient, SyncContext};
use serde_json::{Value as JsonValue, json};
use shared::AIClient;
use shared::models::{SyncStatus, SyncType};
use shared::storage::ObjectStorage;
use shared::storage::postgres::PostgresStorage;
use shared::test_environment::TestEnvironment;
use shared::{DatabaseConfig, RedisConfig};
use sqlx::{PgPool, Row};
use tokio::net::TcpListener;

/// Extraction input limit for the embedded connector-manager. Kept tiny so a test can
/// provoke a real HTTP 413 from `/sdk/extract-text` with a few kilobytes of data.
pub const MAX_EXTRACT_INPUT_BYTES: usize = 4096;

/// Real connector-manager over testcontainer Postgres/Redis, so extraction, events, content
/// and checkpoints go through the same SDK endpoints as in production.
pub struct Fixture {
    pub test_env: TestEnvironment,
    pub sdk_client: SdkClient,
    pub manager_url: String,
    pub connector_secret: String,
    _server: tokio::task::JoinHandle<()>,
}

impl Fixture {
    pub async fn new() -> Result<Self> {
        // SAFETY: set before any other thread reads them, same as the other connector harnesses.
        unsafe {
            std::env::set_var(
                "ENCRYPTION_KEY",
                "test_master_key_that_is_long_enough_32_chars",
            );
            std::env::set_var("ENCRYPTION_SALT", "test_salt_16_chars");
            std::env::set_var("CONNECTOR_HOST_NAME", "localhost");
            std::env::set_var("PORT", "0");
            std::env::set_var(
                "CONNECTOR_MANAGER_MAX_EXTRACT_INPUT_BYTES",
                MAX_EXTRACT_INPUT_BYTES.to_string(),
            );
        }
        let test_env = TestEnvironment::new().await?;
        let connector_secrets = ConnectorSecrets::new("test-connector-secrets-key");
        let connector_secret = connector_secrets.secret_for("nextcloud")?;
        let config = ConnectorManagerConfig {
            database: DatabaseConfig {
                database_url: "postgresql://test:test@localhost/test".to_string(),
                max_connections: 5,
                acquire_timeout_seconds: 3,
                require_ssl: false,
            },
            redis: RedisConfig {
                redis_url: "redis://localhost".to_string(),
            },
            port: 0,
            ai_service_url: test_env.mock_ai_server.base_url.clone(),
            max_concurrent_syncs: 10,
            max_concurrent_syncs_per_type: 3,
            scheduler_interval_seconds: 30,
            stale_sync_timeout_minutes: 10,
            extraction_concurrency: 2,
            extraction_retry_after_seconds: 30,
            sync_backoff_base_seconds: 30,
            sync_backoff_max_seconds: 3600,
            sync_max_consecutive_failures: 10,
            connector_demand_url: None,
        };
        let redis_client = redis::Client::open(config.redis.redis_url.clone())?;
        let sync_manager = Arc::new(SyncManager::new(
            &test_env.db_pool,
            config.clone(),
            redis_client.clone(),
        ));
        let content_storage: Arc<dyn ObjectStorage> =
            Arc::new(PostgresStorage::new(test_env.db_pool.pool().clone()));
        let remote_mcp_gateway = Arc::new(RemoteMcpGateway::new(
            test_env.db_pool.clone(),
            redis_client.clone(),
        )?);
        let app = create_app(AppState {
            db_pool: test_env.db_pool.clone(),
            redis_client,
            ai_client: AIClient::new(
                test_env.mock_ai_server.base_url.clone(),
                TEST_CALLER_SECRET.to_string(),
            ),
            callers: test_callers(),
            connector_secrets: connector_secrets.clone(),
            extraction_semaphore: Arc::new(tokio::sync::Semaphore::new(
                config.extraction_concurrency,
            )),
            config,
            sync_manager,
            remote_mcp_gateway,
            content_storage,
        });
        let listener = TcpListener::bind("127.0.0.1:0").await?;
        let addr = listener.local_addr()?;
        let server = tokio::spawn(async move {
            axum::serve(listener, app).await.ok();
        });
        Ok(Self {
            test_env,
            sdk_client: SdkClient::new(&format!("http://{addr}"), &connector_secret)?,
            manager_url: format!("http://{addr}"),
            connector_secret,
            _server: server,
        })
    }

    pub fn pool(&self) -> &PgPool {
        self.test_env.db_pool.pool()
    }

    /// Seeds a Nextcloud source owned by a fresh user; returns the source id.
    pub async fn seed_source(&self, server_url: &str) -> Result<String> {
        let user_id = shared::utils::generate_ulid();
        sqlx::query(
            "INSERT INTO users (id, email, full_name, role, password_hash) VALUES ($1, $2, $3, $4, $5)",
        )
        .bind(&user_id)
        .bind(format!("{user_id}@example.com"))
        .bind("Test Admin")
        .bind("admin")
        .bind("hashed_password")
        .execute(self.pool())
        .await?;

        let source_id = shared::utils::generate_ulid();
        sqlx::query(
            "INSERT INTO sources (id, name, source_type, is_active, created_by, config) VALUES ($1, $2, $3, $4, $5, $6)",
        )
        .bind(&source_id)
        .bind("Nextcloud")
        .bind("nextcloud")
        .bind(true)
        .bind(&user_id)
        .bind(json!({"server_url": server_url}))
        .execute(self.pool())
        .await?;
        Ok(source_id)
    }

    pub async fn new_run(&self, source_id: &str, sync_type: SyncType) -> Result<String> {
        let sync_run_id = shared::utils::generate_ulid();
        sqlx::query(
            "INSERT INTO sync_runs (id, source_id, sync_type, status, started_at) VALUES ($1, $2, $3, $4, NOW())",
        )
        .bind(&sync_run_id)
        .bind(source_id)
        .bind(sync_type)
        .bind(SyncStatus::Running)
        .execute(self.pool())
        .await?;
        Ok(sync_run_id)
    }

    pub fn context(&self, source_id: &str, sync_run_id: &str, sync_type: SyncType) -> SyncContext {
        SyncContext::new_with_resume(
            self.sdk_client.clone(),
            sync_run_id.to_string(),
            source_id.to_string(),
            "nextcloud",
            sync_type,
            false,
            Arc::new(AtomicBool::new(false)),
        )
    }

    pub async fn events(&self, sync_run_id: &str) -> Result<Vec<JsonValue>> {
        let rows = sqlx::query(
            "SELECT payload FROM connector_events_queue WHERE sync_run_id = $1 ORDER BY created_at, id",
        )
        .bind(sync_run_id)
        .fetch_all(self.pool())
        .await?;
        Ok(rows
            .iter()
            .map(|row| row.get::<JsonValue, _>("payload"))
            .collect())
    }

    /// Stores documents that Omni indexed an hour ago.
    pub async fn hold_documents(&self, source_id: &str, document_ids: &[String]) -> Result<()> {
        sqlx::query(
            r#"
            INSERT INTO documents (id, source_id, external_id, title, last_indexed_at)
            SELECT left(md5(external_id), 26), $1, external_id, 'Title', now() - interval '1 hour'
            FROM unnest($2::text[]) AS external_id
            "#,
        )
        .bind(source_id)
        .bind(document_ids)
        .execute(self.pool())
        .await?;
        Ok(())
    }

    pub async fn content(&self, content_id: &str) -> Result<String> {
        PostgresStorage::new(self.pool().clone())
            .get_text(content_id)
            .await
            .map_err(|e| anyhow::anyhow!("{e}"))
    }
}
