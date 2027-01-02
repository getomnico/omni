#![allow(dead_code)]

pub mod builders;
pub mod mock_atlassian;

use anyhow::Result;
use builders::SOURCE_ID;
use mock_atlassian::MockAtlassianApi;
use omni_atlassian_connector::access::Principals;
use omni_atlassian_connector::models::{AtlassianConnectorState, AtlassianSyncCheckpoint};
use omni_atlassian_connector::pending::PendingChanges;
use omni_atlassian_connector::user_resolver::{AtlassianProduct, UserResolver};
use omni_connector_manager::connector_auth::ConnectorSecrets;
use omni_connector_manager::{
    AppState, config::ConnectorManagerConfig, create_app, remote_mcp::gateway::RemoteMcpGateway,
};
use omni_connector_sdk::{
    ConnectorEvent, DocumentAttributes, DocumentMetadata, DocumentPermissions, SdkClient,
    SyncContext,
};
use redis::AsyncCommands;
use shared::AIClient;
use shared::ObjectStorage;
use shared::db::repositories::service_credentials::ServiceCredentialsRepo;
use shared::models::{AuthType, ConnectorManifest, IntegrationType, ServiceCredential, SyncType};
use shared::storage::postgres::PostgresStorage;
use shared::test_environment::TestEnvironment;
use shared::test_utils::{TEST_CALLER_SECRET, test_callers};
use sqlx::PgPool;
use std::collections::{BTreeMap, HashMap};
use std::sync::atomic::AtomicBool;
use std::sync::{Arc, Mutex};
use time::OffsetDateTime;
use tokio::net::TcpListener;

const TEST_CRED_ID: &str = "01JTEST0ATLASSIAN0CRED0001";
pub const TEST_DOMAIN: &str = "test-company.atlassian.net";
pub const TEST_CLOUD_ID: &str = "00000000-0000-0000-0000-000000000001";
pub const TEST_SA_TOKEN: &str = "ATSTT-test-sa-token";

pub struct TestFixture {
    pub mock_api: Arc<MockAtlassianApi>,
    pub sdk_client: SdkClient,
    pub state: AppState,
    pub pool: PgPool,
    /// The last sync that saved its checkpoint.
    last_success: Mutex<Option<String>>,
    _test_env: TestEnvironment,
    _server_handle: tokio::task::JoinHandle<()>,
}

pub async fn setup_test_fixture(source_type: String) -> Result<TestFixture> {
    // TODO: Audit that the environment access only happens in single-threaded code.
    unsafe {
        std::env::set_var(
            "ENCRYPTION_KEY",
            "test_master_key_that_is_long_enough_32_chars",
        )
    };
    // TODO: Audit that the environment access only happens in single-threaded code.
    unsafe { std::env::set_var("ENCRYPTION_SALT", "test_salt_16_chars") };
    // TODO: Audit that the environment access only happens in single-threaded code.
    unsafe { std::env::set_var("CONNECTOR_HOST_NAME", "localhost") };
    // TODO: Audit that the environment access only happens in single-threaded code.
    unsafe { std::env::set_var("PORT", "0") };

    let test_env = TestEnvironment::new().await?;

    // Seed Atlassian source and credentials
    seed_atlassian_source(test_env.db_pool.pool(), source_type).await?;

    let connector_secrets = ConnectorSecrets::new("test-connector-secrets-key");
    let config = ConnectorManagerConfig {
        database: test_env.database_config(),
        redis: test_env.redis_config(),
        port: 0,
        ai_service_url: test_env.mock_ai_server.base_url.clone(),
        max_concurrent_syncs: 2,
        max_concurrent_syncs_per_type: 3,
        scheduler_interval_seconds: 600,
        stale_sync_timeout_minutes: 1,
        extraction_concurrency: 2,
        extraction_retry_after_seconds: 30,
        sync_backoff_base_seconds: 30,
        sync_backoff_max_seconds: 3600,
        sync_max_consecutive_failures: 10,
        connector_demand_url: None,
    };

    let content_storage: Arc<dyn ObjectStorage> =
        Arc::new(PostgresStorage::new(test_env.db_pool.pool().clone()));

    let redis_client = redis::Client::open(config.redis.redis_url.clone())?;

    // Register a dummy connector in Redis so trigger_sync can find it.
    // The URL is unreachable, but tests that trigger syncs tolerate the connector
    // call failure — they only verify the sync run gets created.
    let manifest = ConnectorManifest {
        name: "atlassian".to_string(),
        display_name: "Atlassian".to_string(),
        version: "1.0.0".to_string(),
        sync_modes: vec![SyncType::Full],
        connector_id: "atlassian".to_string(),
        connector_url: "http://127.0.0.1:1".to_string(),
        integration_type: IntegrationType::Connector,
        source_types: vec!["confluence".to_string(), "jira".to_string()],
        description: None,
        actions: vec![],
        source_type_aliases: vec![],
        search_operators: vec![],
        read_only: false,
        extra_schema: None,
        attributes_schema: None,
        mcp_enabled: false,
        mcp_catalog_loaded: false,
        resources: vec![],
        prompts: vec![],
        skills: vec![],
        source_capabilities: vec![],
        oauth: None,
        access_modes: vec![],
        user_login: None,
        action_credential_settings: vec![],
    };
    let manifest_json = serde_json::to_string(&manifest)?;
    let mut redis_conn = redis_client.get_multiplexed_async_connection().await?;
    let _: () = redis_conn
        .set_ex("connector:manifest:atlassian", &manifest_json, 600)
        .await?;

    let sync_manager = Arc::new(omni_connector_manager::sync_manager::SyncManager::new(
        &test_env.db_pool,
        config.clone(),
        redis_client.clone(),
    ));

    let remote_mcp_gateway = Arc::new(RemoteMcpGateway::new(
        test_env.db_pool.clone(),
        redis_client.clone(),
    )?);

    let app_state = AppState {
        db_pool: test_env.db_pool.clone(),
        redis_client: redis_client.clone(),
        ai_client: AIClient::new(
            test_env.mock_ai_server.base_url.clone(),
            TEST_CALLER_SECRET.to_string(),
        ),
        callers: test_callers(),
        connector_secrets: connector_secrets.clone(),
        extraction_semaphore: Arc::new(tokio::sync::Semaphore::new(config.extraction_concurrency)),
        config,
        sync_manager,
        remote_mcp_gateway,
        content_storage,
    };

    let app = create_app(app_state.clone());

    // Start the connector-manager on a random port
    let listener = TcpListener::bind("127.0.0.1:0").await?;
    let port = listener.local_addr()?.port();
    let server_handle = tokio::spawn(async move {
        axum::serve(listener, app).await.unwrap();
    });
    tokio::time::sleep(tokio::time::Duration::from_millis(50)).await;

    let sdk_client = SdkClient::new(
        &format!("http://127.0.0.1:{}", port),
        &connector_secrets.secret_for("atlassian")?,
    )?;

    let mock_api = Arc::new(MockAtlassianApi::default());

    let pool = test_env.db_pool.pool().clone();

    Ok(TestFixture {
        mock_api,
        sdk_client,
        state: app_state,
        pool,
        last_success: Mutex::new(None),
        _test_env: test_env,
        _server_handle: server_handle,
    })
}

async fn seed_atlassian_source(pool: &PgPool, source_type: String) -> Result<()> {
    let source_type_str = match source_type.as_str() {
        "confluence" => "confluence",
        "jira" => "jira",
        _ => return Err(anyhow::anyhow!("Unsupported source type for test")),
    };

    // Update the existing test source to be an Atlassian source
    sqlx::query(
        r#"
        UPDATE sources SET source_type = $1, name = $2, scope = 'org'
        WHERE id = $3
        "#,
    )
    .bind(source_type_str)
    .bind(format!("Test {} Source", source_type_str))
    .bind("01JGF7V3E0Y2R1X8P5Q7W9T4N7")
    .execute(pool)
    .await?;

    let creds_repo = ServiceCredentialsRepo::new(pool.clone())?;
    let creds = ServiceCredential {
        id: TEST_CRED_ID.to_string(),
        source_id: "01JGF7V3E0Y2R1X8P5Q7W9T4N7".to_string(),
        user_id: None,
        provider: "atlassian".to_string(),
        auth_type: AuthType::ApiKey,
        principal_email: None,
        credentials: serde_json::json!({"sa_token": TEST_SA_TOKEN}),
        config: serde_json::json!({"domain": TEST_DOMAIN}),
        expires_at: None,
        last_validated_at: None,
        created_at: OffsetDateTime::now_utc(),
        updated_at: OffsetDateTime::now_utc(),
    };
    creds_repo.create(creds).await?;

    Ok(())
}

/// Returns the queued events and empties the queue.
pub async fn take_queued_events(pool: &PgPool) -> Result<Vec<serde_json::Value>> {
    let rows = sqlx::query_as::<_, (serde_json::Value,)>(
        "SELECT payload FROM connector_events_queue ORDER BY created_at",
    )
    .fetch_all(pool)
    .await?;
    sqlx::query("DELETE FROM connector_events_queue")
        .execute(pool)
        .await?;
    Ok(rows.into_iter().map(|(p,)| p).collect())
}

/// Get queued events filtered by event type
pub async fn get_queued_events_by_type(
    pool: &PgPool,
    event_type: &str,
) -> Result<Vec<serde_json::Value>> {
    let rows = sqlx::query_as::<_, (serde_json::Value,)>(
        "SELECT payload FROM connector_events_queue WHERE event_type = $1 ORDER BY created_at",
    )
    .bind(event_type)
    .fetch_all(pool)
    .await?;
    Ok(rows.into_iter().map(|(p,)| p).collect())
}

pub fn principals(users: &[&str], groups: &[&str]) -> Principals {
    Principals {
        anyone: false,
        users: users.iter().map(|id| id.to_string()).collect(),
        groups: groups.iter().map(|id| id.to_string()).collect(),
    }
}

/// What a sync sent to the index.
#[derive(Debug, Default)]
pub struct Synced {
    documents: BTreeMap<String, DocumentPermissions>,
    details: BTreeMap<String, (DocumentMetadata, DocumentAttributes)>,
    content_ids: BTreeMap<String, String>,
    pub deleted: Vec<String>,
    pub memberships: BTreeMap<String, Vec<String>>,
}

impl Synced {
    pub fn document_ids(&self) -> Vec<&str> {
        self.documents.keys().map(String::as_str).collect()
    }

    pub fn details(&self, document_id: &str) -> &(DocumentMetadata, DocumentAttributes) {
        &self.details[document_id]
    }

    pub async fn text(&self, fixture: &TestFixture, document_id: &str) -> Result<String> {
        let content_id = &self.content_ids[document_id];
        Ok(fixture.state.content_storage.get_text(content_id).await?)
    }

    pub fn is_public(&self, document_id: &str) -> bool {
        self.documents[document_id].public
    }

    pub fn group_names(&self, document_id: &str) -> &[String] {
        &self.documents[document_id].groups
    }

    pub fn members(&self, group: &str) -> Vec<&str> {
        let emails = self.memberships.get(group).into_iter().flatten();
        emails.map(|email| account_of(email)).collect()
    }

    /// Everyone who can find the document, either by name or through a group.
    pub fn readers(&self, document_id: &str) -> Vec<&str> {
        let permissions = &self.documents[document_id];
        let mut readers: Vec<&str> = permissions.users.iter().map(|e| account_of(e)).collect();
        for group in &permissions.groups {
            readers.extend(self.members(group));
        }
        readers.sort();
        readers.dedup();
        readers
    }
}

fn account_of(email: &str) -> &str {
    email.strip_suffix("@example.com").expect("a test address")
}

/// Runs syncs whose documents arrive but whose checkpoints are lost.
pub async fn without_checkpoint<T>(
    fixture: &TestFixture,
    syncs: impl AsyncFnOnce() -> Result<T>,
) -> Result<T> {
    let before = fixture.last_success.lock().unwrap().clone();
    let result = syncs().await;
    *fixture.last_success.lock().unwrap() = before;
    result
}

/// A sync that was cut off after its first attempt. Each attempt loads what the
/// previous one saved.
pub struct InterruptedSync {
    ctx: SyncContext,
    resolver: Arc<UserResolver>,
}

impl InterruptedSync {
    pub async fn start(fixture: &TestFixture, product: AtlassianProduct) -> Result<Self> {
        let sync_run_id = fixture
            .sdk_client
            .create_sync_run(SOURCE_ID, SyncType::Full)
            .await?;
        Ok(Self {
            ctx: SyncContext::new(
                fixture.sdk_client.clone(),
                sync_run_id,
                SOURCE_ID.to_string(),
                "atlassian".to_string(),
                SyncType::Full,
                Arc::new(AtomicBool::new(false)),
            ),
            resolver: Arc::new(UserResolver::new(
                fixture.mock_api.clone(),
                product,
                HashMap::new(),
            )),
        })
    }

    /// Returns what the run's checkpoint holds afterwards, and the documents sent.
    pub async fn attempt(
        &self,
        fixture: &TestFixture,
        sync: impl AsyncFnOnce(
            Arc<UserResolver>,
            &SyncContext,
            &PendingChanges<'_>,
            AtlassianSyncCheckpoint,
        ) -> Result<()>,
    ) -> Result<(AtlassianSyncCheckpoint, Vec<String>)> {
        let before = self.saved(fixture).await?;
        let pending = PendingChanges::load(&self.ctx, before.sync_run_id.as_deref())
            .await?
            .with_resume_points(AtlassianSyncCheckpoint {
                sync_run_id: Some(self.ctx.sync_run_id().to_string()),
                ..Default::default()
            });
        sync(self.resolver.clone(), &self.ctx, &pending, before).await?;
        fixture.sdk_client.flush_all().await?;
        let mut documents: Vec<String> = take_queued_events(&fixture.pool)
            .await?
            .into_iter()
            .filter_map(|event| Some(event["document_id"].as_str()?.to_string()))
            .collect();
        documents.sort();
        Ok((self.saved(fixture).await?, documents))
    }

    async fn saved(&self, fixture: &TestFixture) -> Result<AtlassianSyncCheckpoint> {
        let (checkpoint,): (Option<serde_json::Value>,) =
            sqlx::query_as("SELECT checkpoint FROM sync_runs WHERE id = $1")
                .bind(self.ctx.sync_run_id())
                .fetch_one(&fixture.pool)
                .await?;
        Ok(checkpoint
            .map(serde_json::from_value)
            .transpose()?
            .unwrap_or_default())
    }
}

pub async fn connector_state(fixture: &TestFixture) -> Result<AtlassianConnectorState> {
    let state = fixture.sdk_client.get_connector_state(SOURCE_ID).await?;
    Ok(serde_json::from_value(state.expect("a saved state"))?)
}

/// Runs one sync and collects the result from the queue. Every account has the address {id}@example.com.
pub async fn run_sync<T>(
    fixture: &TestFixture,
    product: AtlassianProduct,
    sync: impl AsyncFnOnce(Arc<UserResolver>, &SyncContext, &PendingChanges<'_>) -> Result<T>,
) -> Result<(T, Synced)> {
    let sync_run_id = fixture
        .sdk_client
        .create_sync_run(SOURCE_ID, SyncType::Incremental)
        .await?;
    let ctx = SyncContext::new(
        fixture.sdk_client.clone(),
        sync_run_id.clone(),
        SOURCE_ID.to_string(),
        "atlassian".to_string(),
        SyncType::Incremental,
        Arc::new(AtomicBool::new(false)),
    );
    let resolver = Arc::new(UserResolver::new(
        fixture.mock_api.clone(),
        product,
        HashMap::new(),
    ));

    let last_success = fixture.last_success.lock().unwrap().clone();
    let pending = PendingChanges::load(&ctx, last_success.as_deref()).await?;
    let result = match sync(resolver, &ctx, &pending).await {
        Ok(result) => result,
        Err(e) => {
            fixture
                .sdk_client
                .fail(&sync_run_id, &e.to_string())
                .await?;
            return Err(e);
        }
    };
    fixture.sdk_client.flush_all().await?;
    fixture.sdk_client.complete(&sync_run_id).await?;
    *fixture.last_success.lock().unwrap() = Some(sync_run_id);

    let mut synced = Synced::default();
    for event in take_queued_events(&fixture.pool).await? {
        match serde_json::from_value(event)? {
            ConnectorEvent::DocumentCreated {
                document_id,
                content_id,
                metadata,
                permissions,
                attributes,
                ..
            } => {
                let attributes = attributes.expect("attributes");
                synced
                    .details
                    .insert(document_id.clone(), (metadata, attributes));
                synced.content_ids.insert(document_id.clone(), content_id);
                synced.documents.insert(document_id, permissions);
            }
            ConnectorEvent::DocumentDeleted { document_id, .. } => synced.deleted.push(document_id),
            ConnectorEvent::GroupMembershipSync {
                group_email,
                member_emails,
                ..
            } => {
                synced.memberships.insert(group_email, member_emails);
            }
            other => panic!("Unexpected event {:?}", other),
        }
    }
    Ok((result, synced))
}
