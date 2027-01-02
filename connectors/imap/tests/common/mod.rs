//! A real IMAP server (Dovecot) and a real connector manager for sync tests.

use anyhow::{Context, Result};
use axum::body::to_bytes;
use futures::StreamExt;
use omni_connector_manager::connector_auth::ConnectorSecrets;
use omni_connector_manager::{
    AppState as CMAppState, config::ConnectorManagerConfig, create_app as create_cm_app,
    remote_mcp::gateway::RemoteMcpGateway, sync_manager::SyncManager as CMSyncManager,
};
use omni_connector_sdk::{Connector, ServiceCredential, Source};
use omni_connector_sdk::{SdkClient, SyncContext, SyncType};
use omni_imap_connector::config::{ImapAccountConfig, ImapCredentials};
use omni_imap_connector::connector::ImapConnector;
use omni_imap_connector::models::ImapConnectorState;
use omni_imap_connector::sync::SyncManager;
use shared::AIClient;
use shared::storage::postgres::PostgresStorage;
use shared::test_environment::TestEnvironment;
use shared::test_utils::{TEST_CALLER_SECRET, test_callers};
use shared::{DatabaseConfig, RedisConfig};
use sqlx::Row;
use std::path::PathBuf;
use std::process::Command;
use std::sync::Arc;
use std::sync::atomic::AtomicBool;
use testcontainers::core::{ContainerPort, Mount, WaitFor};
use testcontainers::runners::AsyncRunner;
use testcontainers::{ContainerAsync, GenericImage, ImageExt};
use tokio::net::{TcpListener, TcpStream};
use tokio_native_tls::TlsStream;

pub const OWNER: &str = "owner@imaptest.local";
pub const MAIL_PASSWORD: &str = "imaptest-password";

const DOVECOT_CONF: &str = r#"
protocols = imap
listen = *
log_path = /dev/stderr
ssl = required
ssl_cert = </certs/server.crt
ssl_key = </certs/server.key
auth_mechanisms = plain login
mail_location = maildir:/srv/mail/%u
passdb {
  driver = static
  args = password=imaptest-password
}
userdb {
  driver = static
  args = uid=1000 gid=1000 home=/srv/mail/%u
}
namespace inbox {
  inbox = yes
  separator = /
}
"#;

fn openssl(dir: &PathBuf, args: &[&str]) -> Result<()> {
    let output = Command::new("openssl")
        .args(args)
        .current_dir(dir)
        .output()
        .context("openssl is needed to make the mail server's certificate")?;
    anyhow::ensure!(
        output.status.success(),
        "openssl failed: {}",
        String::from_utf8_lossy(&output.stderr)
    );
    Ok(())
}

/// A certificate authority and a server certificate it signed, trusted by this test only.
fn make_certificates() -> Result<PathBuf> {
    let dir = std::env::temp_dir().join(format!("omni-imap-test-{}", std::process::id()));
    std::fs::create_dir_all(&dir)?;
    std::fs::write(dir.join("dovecot.conf"), DOVECOT_CONF)?;
    std::fs::write(
        dir.join("server.ext"),
        "subjectAltName=DNS:localhost\nextendedKeyUsage=serverAuth\n",
    )?;
    openssl(
        &dir,
        &[
            "req",
            "-x509",
            "-newkey",
            "rsa:2048",
            "-nodes",
            "-days",
            "2",
            "-subj",
            "/CN=imaptest-ca",
            "-keyout",
            "ca.key",
            "-out",
            "ca.crt",
        ],
    )?;
    openssl(
        &dir,
        &[
            "req",
            "-newkey",
            "rsa:2048",
            "-nodes",
            "-subj",
            "/CN=localhost",
            "-keyout",
            "server.key",
            "-out",
            "server.csr",
        ],
    )?;
    openssl(
        &dir,
        &[
            "x509",
            "-req",
            "-in",
            "server.csr",
            "-CA",
            "ca.crt",
            "-CAkey",
            "ca.key",
            "-CAcreateserial",
            "-days",
            "2",
            "-out",
            "server.crt",
            "-extfile",
            "server.ext",
        ],
    )?;
    // The key has to be readable by the user Dovecot runs as.
    let readable = std::os::unix::fs::PermissionsExt::from_mode(0o644);
    std::fs::set_permissions(dir.join("server.key"), readable)?;
    Ok(dir)
}

pub type MailSession = async_imap::Session<TlsStream<TcpStream>>;

pub struct Fixture {
    pub test_env: TestEnvironment,
    pub sdk_client: SdkClient,
    pub source_id: String,
    pub mail_port: u16,
    _mail_server: ContainerAsync<GenericImage>,
    _server_handle: tokio::task::JoinHandle<()>,
}

impl Fixture {
    pub async fn new() -> Result<Self> {
        let dir = make_certificates()?;
        // SAFETY: this test binary has one test, and nothing else runs yet.
        unsafe {
            std::env::set_var("SSL_CERT_FILE", dir.join("ca.crt"));
            std::env::set_var(
                "ENCRYPTION_KEY",
                "test_master_key_that_is_long_enough_32_chars",
            );
            std::env::set_var("ENCRYPTION_SALT", "test_salt_16_chars");
        }

        let mail_server = GenericImage::new("dovecot/dovecot", "2.3.21")
            .with_wait_for(WaitFor::message_on_stderr("starting up"))
            .with_exposed_port(ContainerPort::Tcp(993))
            .with_mount(Mount::bind_mount(
                dir.join("dovecot.conf").display().to_string(),
                "/etc/dovecot/dovecot.conf",
            ))
            .with_mount(Mount::bind_mount(dir.display().to_string(), "/certs"))
            .start()
            .await?;
        let mail_port = mail_server.get_host_port_ipv4(993).await?;

        let test_env = TestEnvironment::new().await?;
        let connector_secrets = ConnectorSecrets::new("test-connector-secrets-key");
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
        let state = CMAppState {
            db_pool: test_env.db_pool.clone(),
            redis_client: redis_client.clone(),
            ai_client: AIClient::new(
                test_env.mock_ai_server.base_url.clone(),
                TEST_CALLER_SECRET.to_string(),
            ),
            callers: test_callers(),
            connector_secrets: connector_secrets.clone(),
            extraction_semaphore: Arc::new(tokio::sync::Semaphore::new(2)),
            sync_manager: Arc::new(CMSyncManager::new(
                &test_env.db_pool,
                config.clone(),
                redis_client.clone(),
            )),
            config,
            remote_mcp_gateway: Arc::new(RemoteMcpGateway::new(
                test_env.db_pool.clone(),
                redis_client,
            )?),
            content_storage: Arc::new(PostgresStorage::new(test_env.db_pool.pool().clone())),
        };
        let app = create_cm_app(state);
        let listener = TcpListener::bind("127.0.0.1:0").await?;
        let address = listener.local_addr()?;
        let server_handle = tokio::spawn(async move {
            axum::serve(listener, app).await.ok();
        });
        let sdk_client = SdkClient::new(
            &format!("http://{address}"),
            &connector_secrets.secret_for("imap")?,
        )?;

        let user_id = shared::utils::generate_ulid();
        sqlx::query(
            "INSERT INTO users (id, email, full_name, role, password_hash) \
             VALUES ($1, $2, 'Owner', 'admin', 'hashed')",
        )
        .bind(&user_id)
        .bind(OWNER)
        .execute(test_env.db_pool.pool())
        .await?;
        let source_id = shared::utils::generate_ulid();
        sqlx::query(
            "INSERT INTO sources (id, name, source_type, is_active, created_by, config) \
             VALUES ($1, 'Mail', 'imap', true, $2, '{}')",
        )
        .bind(&source_id)
        .bind(&user_id)
        .execute(test_env.db_pool.pool())
        .await?;

        Ok(Self {
            test_env,
            sdk_client,
            source_id,
            mail_port,
            _mail_server: mail_server,
            _server_handle: server_handle,
        })
    }

    pub async fn mailbox(&self, username: &str) -> Result<MailSession> {
        let tcp = TcpStream::connect(("localhost", self.mail_port)).await?;
        let tls = tokio_native_tls::TlsConnector::from(native_tls::TlsConnector::new()?)
            .connect("localhost", tcp)
            .await?;
        async_imap::Client::new(tls)
            .login(username, MAIL_PASSWORD)
            .await
            .map_err(|(error, _)| error.into())
    }

    /// The setup check of a login, as the connector manager asks for it.
    pub async fn check_login(&self, password: &str) -> Result<serde_json::Value> {
        let now = "2026-01-01T00:00:00Z";
        let source: Source = serde_json::from_value(serde_json::json!({
            "id": self.source_id,
            "name": "Mail",
            "source_type": "imap",
            "config": { "host": "localhost", "port": self.mail_port },
            "is_active": true,
            "is_deleted": false,
            "scope": "org",
            "user_filter_mode": "all",
            "created_at": now,
            "updated_at": now,
            "created_by": "user-1",
        }))?;
        let credential: ServiceCredential = serde_json::from_value(serde_json::json!({
            "id": "cred-1",
            "source_id": self.source_id,
            "provider": "imap",
            "auth_type": "basic_auth",
            "credentials": { "username": OWNER, "password": password },
            "config": {},
            "expires_at": null,
            "last_validated_at": null,
            "created_at": now,
            "updated_at": now,
        }))?;
        let response = ImapConnector::new(Arc::new(SyncManager::new()))
            .execute_action(
                "validate_credentials",
                serde_json::json!({}),
                Some(credential),
                Some(source),
                None,
            )
            .await?;
        let body = to_bytes(response.into_body(), usize::MAX).await?;
        Ok(serde_json::from_slice::<serde_json::Value>(&body)?["result"].take())
    }

    /// Runs one sync, as the connector does when the connector manager asks for it.
    pub async fn sync(
        &self,
        username: &str,
        denylist: &[&str],
        mode: SyncType,
    ) -> Result<Vec<serde_json::Value>> {
        let sync_run_id = shared::utils::generate_ulid();
        sqlx::query(
            "INSERT INTO sync_runs (id, source_id, sync_type, status, started_at) \
             VALUES ($1, $2, $3, 'running', NOW())",
        )
        .bind(&sync_run_id)
        .bind(&self.source_id)
        .bind(mode)
        .execute(self.test_env.db_pool.pool())
        .await?;

        let state: Option<ImapConnectorState> = self
            .sdk_client
            .get_checkpoint(&self.source_id)
            .await?
            .map(serde_json::from_value)
            .transpose()?;
        let config: ImapAccountConfig = serde_json::from_value(serde_json::json!({
            "host": "localhost",
            "port": self.mail_port,
            "folder_denylist": denylist,
        }))?;
        let context = SyncContext::new(
            self.sdk_client.clone(),
            sync_run_id.clone(),
            self.source_id.clone(),
            "imap".to_string(),
            mode,
            Arc::new(AtomicBool::new(false)),
        );
        let credentials = ImapCredentials {
            username: username.to_string(),
            password: MAIL_PASSWORD.to_string(),
        };
        SyncManager::new()
            .run_sync(config, credentials, state, context)
            .await?;

        sqlx::query("SELECT payload FROM connector_events_queue WHERE sync_run_id = $1 ORDER BY id")
            .bind(&sync_run_id)
            .fetch_all(self.test_env.db_pool.pool())
            .await?
            .iter()
            .map(|row| Ok(row.try_get("payload")?))
            .collect()
    }
}

pub async fn append(
    session: &mut MailSession,
    folder: &str,
    id: &str,
    reply_to: &[&str],
) -> Result<()> {
    let mut message = format!(
        "From: sender@imaptest.local\r\nTo: {OWNER}\r\nSubject: {id}\r\n\
         Message-ID: <{id}>\r\nDate: Tue, 1 Dec 2026 09:00:00 +0000\r\n"
    );
    if let Some(parent) = reply_to.last() {
        let references: Vec<String> = reply_to.iter().map(|id| format!("<{id}>")).collect();
        message.push_str(&format!(
            "In-Reply-To: <{parent}>\r\nReferences: {}\r\n",
            references.join(" ")
        ));
    }
    message.push_str(&format!("\r\nbody of {id}\r\n"));
    session.append(folder, None, None, message).await?;
    Ok(())
}

async fn uid(session: &mut MailSession, id: &str) -> Result<String> {
    let found = session
        .uid_search(format!("HEADER Message-ID <{id}>"))
        .await?;
    Ok(found
        .into_iter()
        .next()
        .context("no such message")?
        .to_string())
}

/// Marks a message `\Deleted` in the selected folder, without removing it.
pub async fn mark_deleted(session: &mut MailSession, id: &str) -> Result<()> {
    let uid = uid(session, id).await?;
    let updates: Vec<_> = session
        .uid_store(uid, "+FLAGS (\\Deleted)")
        .await?
        .collect()
        .await;
    for update in updates {
        update?;
    }
    Ok(())
}

pub async fn expunge(session: &mut MailSession) -> Result<()> {
    let removed: Vec<_> = session.expunge().await?.collect().await;
    for number in removed {
        number?;
    }
    Ok(())
}

pub fn reply_with_references(id: &str, parent: &str) -> String {
    format!(
        "From: sender@imaptest.local\r\nTo: {OWNER}\r\nSubject: {id}\r\n\
         Message-ID: <{id}>\r\nReferences: <{parent}>\r\n\r\nbody of {id}\r\n"
    )
}

pub fn reply_without_references(id: &str, parent: &str) -> String {
    format!(
        "From: sender@imaptest.local\r\nTo: {OWNER}\r\nSubject: {id}\r\n\
         Message-ID: <{id}>\r\nIn-Reply-To: <{parent}>\r\n\r\nbody of {id}\r\n"
    )
}
