use std::collections::HashSet;
use std::collections::hash_map::DefaultHasher;
use std::hash::{Hash, Hasher};
use std::net::IpAddr;
use std::process::Command;
use std::sync::atomic::{AtomicUsize, Ordering};
use std::sync::{Arc, Mutex};

use anyhow::Result;
use redis::Client as RedisClient;
use sqlx::{Connection, PgConnection, PgPool};
use testcontainers::{
    ContainerAsync, GenericImage, Image, ImageExt,
    core::{ContainerPort, WaitFor},
    runners::AsyncRunner,
};
use testcontainers_modules::{localstack::LocalStack, redis::Redis};
use tokio::sync::OnceCell;
use tokio::time::{Duration, sleep};

use crate::{
    config::{DatabaseConfig, RedisConfig},
    db::pool::DatabasePool,
};

const TEMPLATE_DATABASE: &str = "omni_test";
const REDIS_DATABASES: usize = 1024;
const ADMIN_LOGIN: &str = "omni:omni_password";
/// Password of the database login that the migrator creates for the services.
const SERVICE_PASSWORD: &str = "omni_service_password";

/// One test's own database, Redis database and mock AI server.
///
/// Postgres and Redis start once per test binary and are shared by its tests.
/// Each test gets a copy of a database that was migrated and seeded once, and a
/// Redis database number of its own, so tests can run in parallel.
pub struct TestEnvironment {
    pub db_pool: DatabasePool,
    admin_database_url: String,
    pub redis_client: RedisClient,
    pub mock_ai_server: MockAIServer,
    redis_url: String,
}

/// The containers shared by every test in this binary.
struct SharedServices {
    postgres_host: String,
    postgres_port: u16,
    redis_host: String,
    redis_port: u16,
    environments: AtomicUsize,
}

static SHARED_SERVICES: OnceCell<SharedServices> = OnceCell::const_new();
static SHARED_CONTAINER_IDS: Mutex<Vec<String>> = Mutex::new(Vec::new());

/// Leaves a container running until the test binary exits.
///
/// Dropping the handle would remove the container when the first test ends, and
/// Rust never drops statics, so removal has to happen in an exit handler.
pub fn keep_until_exit<I: Image>(container: ContainerAsync<I>) {
    let mut ids = SHARED_CONTAINER_IDS.lock().unwrap();
    if ids.is_empty() {
        // SAFETY: the handler is a plain function that lives as long as the program.
        unsafe { libc::atexit(remove_shared_containers) };
    }
    ids.push(container.id().to_string());
    std::mem::forget(container);
}

extern "C" fn remove_shared_containers() {
    let Ok(ids) = SHARED_CONTAINER_IDS.lock() else {
        return;
    };
    let removed = Command::new("docker")
        .args(["rm", "--force", "--volumes"])
        .args(ids.iter())
        .output();
    if !removed.is_ok_and(|output| output.status.success()) {
        eprintln!("could not remove test containers: {}", ids.join(" "));
    }
}

fn is_direct_bridge_mode() -> bool {
    std::env::var("TESTCONTAINERS_DIRECT_BRIDGE")
        .map(|v| v == "true" || v == "1")
        .unwrap_or(false)
}

/// The migrator runs as a separate container, so it can never reach Postgres
/// through localhost. In default mapped-port mode it must reach the Docker
/// host via the host gateway; in direct bridge mode it can use the Postgres
/// container's bridge IP directly.
fn migrator_postgres_address_inner(
    pg_ip: IpAddr,
    pg_port: u16,
    direct_bridge: bool,
) -> (String, u16) {
    if direct_bridge {
        (pg_ip.to_string(), pg_port)
    } else {
        ("host.docker.internal".to_string(), pg_port)
    }
}

fn migrator_postgres_address(pg_ip: IpAddr, pg_port: u16) -> (String, u16) {
    migrator_postgres_address_inner(pg_ip, pg_port, is_direct_bridge_mode())
}

/// When direct bridge mode is active, containers are reachable via their
/// default-bridge IP rather than localhost:mapped-port. Use the internal
/// port directly, since cross-container traffic goes over the bridge network
/// without host port mapping.
async fn resolve_ip<I: Image>(
    container: &ContainerAsync<I>,
    internal_port: u16,
) -> Result<(IpAddr, u16)> {
    if is_direct_bridge_mode() {
        let ip = container.get_bridge_ip_address().await?;
        Ok((ip, internal_port))
    } else {
        let port = container
            .get_host_port_ipv4(ContainerPort::Tcp(internal_port))
            .await?;
        Ok((IpAddr::V4(std::net::Ipv4Addr::LOCALHOST), port))
    }
}

fn run_migrator_container(postgres_host: &str, postgres_port: u16) -> Result<()> {
    let mut current_dir = std::env::current_dir()?;
    loop {
        if current_dir.join("services/migrations/Dockerfile").exists() {
            break;
        }
        if !current_dir.pop() {
            return Err(anyhow::anyhow!(
                "Could not find services/migrations/Dockerfile"
            ));
        }
    }

    let build = Command::new("docker")
        .args([
            "build",
            "-f",
            "services/migrations/Dockerfile",
            "-t",
            "omni-migrator:test",
            ".",
        ])
        .current_dir(&current_dir)
        .output()?;
    if !build.status.success() {
        return Err(anyhow::anyhow!(
            "failed to build migrator image:\nstdout:\n{}\nstderr:\n{}",
            String::from_utf8_lossy(&build.stdout),
            String::from_utf8_lossy(&build.stderr)
        ));
    }

    let port = postgres_port.to_string();
    let run = Command::new("docker")
        .args([
            "run",
            "--rm",
            "--add-host",
            "host.docker.internal:host-gateway",
            "-e",
            &format!("DATABASE_HOST={postgres_host}"),
            "-e",
            &format!("DATABASE_PORT={port}"),
            "-e",
            "DATABASE_USERNAME=omni",
            "-e",
            "DATABASE_PASSWORD=omni_password",
            "-e",
            &format!("DATABASE_SERVICE_PASSWORD={SERVICE_PASSWORD}"),
            "-e",
            "DATABASE_NAME=omni_test",
            "-e",
            "DATABASE_SSL=false",
            "omni-migrator:test",
        ])
        .output()?;
    if !run.status.success() {
        return Err(anyhow::anyhow!(
            "migrator container failed:\nstdout:\n{}\nstderr:\n{}",
            String::from_utf8_lossy(&run.stdout),
            String::from_utf8_lossy(&run.stderr)
        ));
    }

    Ok(())
}

impl SharedServices {
    async fn get() -> Result<&'static Self> {
        SHARED_SERVICES.get_or_try_init(Self::start).await
    }

    async fn start() -> Result<Self> {
        // ParadeDB bundles the pgvector and BM25 extensions. The data is thrown
        // away, so skip the disk syncs that make it durable.
        let postgres = GenericImage::new("paradedb/paradedb", "0.24.0-pg17")
            .with_wait_for(WaitFor::message_on_stderr(
                "database system is ready to accept connections",
            ))
            .with_exposed_port(ContainerPort::Tcp(5432))
            .with_env_var("POSTGRES_DB", TEMPLATE_DATABASE)
            .with_env_var("POSTGRES_USER", "omni")
            .with_env_var("POSTGRES_PASSWORD", "omni_password")
            .with_cmd([
                "postgres",
                "-c",
                "fsync=off",
                "-c",
                "synchronous_commit=off",
                "-c",
                "full_page_writes=off",
                "-c",
                "max_connections=500",
            ])
            .start()
            .await?;
        let (postgres_ip, postgres_port) = resolve_ip(&postgres, 5432).await?;
        keep_until_exit(postgres);

        let redis = Redis::default()
            .with_cmd([
                "redis-server".to_string(),
                "--databases".to_string(),
                REDIS_DATABASES.to_string(),
            ])
            .start()
            .await?;
        let (redis_ip, redis_port) = resolve_ip(&redis, 6379).await?;
        keep_until_exit(redis);

        let services = Self {
            postgres_host: postgres_ip.to_string(),
            postgres_port,
            redis_host: redis_ip.to_string(),
            redis_port,
            environments: AtomicUsize::new(0),
        };

        // The migrator is a separate container: in direct bridge mode it
        // connects to Postgres's bridge IP, otherwise it uses the Docker host
        // gateway (never localhost, which would be the migrator itself).
        let (migrator_host, migrator_port) = migrator_postgres_address(postgres_ip, postgres_port);
        run_migrator_container(&migrator_host, migrator_port)?;

        let template = DatabasePool::new(&services.service_url(TEMPLATE_DATABASE)).await?;
        TestEnvironment::seed_database(template.pool()).await?;
        // Postgres can't copy a database that has open connections.
        template.close().await;

        Ok(services)
    }

    fn admin_url(&self, database: &str) -> String {
        self.database_url(ADMIN_LOGIN, database)
    }

    /// Tests connect as the services do, so that they catch missing rights.
    fn service_url(&self, database: &str) -> String {
        self.database_url(&format!("omni_service:{SERVICE_PASSWORD}"), database)
    }

    fn database_url(&self, login: &str, database: &str) -> String {
        format!(
            "postgresql://{login}@{}:{}/{database}",
            self.postgres_host, self.postgres_port
        )
    }

    async fn create_database(&self, name: &str) -> Result<DatabasePool> {
        let mut admin = PgConnection::connect(&self.admin_url("postgres")).await?;
        sqlx::query(&format!(
            "CREATE DATABASE {name} TEMPLATE {TEMPLATE_DATABASE}"
        ))
        .execute(&mut admin)
        .await?;
        admin.close().await?;
        Ok(DatabasePool::new_with_options(&self.service_url(name), 10, 30).await?)
    }
}

impl TestEnvironment {
    /// Create a new test environment with all dependencies
    pub async fn new() -> Result<Self> {
        tracing_subscriber::fmt::try_init().ok();

        let services = SharedServices::get().await?;
        let number = services.environments.fetch_add(1, Ordering::Relaxed);
        anyhow::ensure!(
            number < REDIS_DATABASES,
            "one test binary can create at most {REDIS_DATABASES} test environments"
        );

        let database = format!("{TEMPLATE_DATABASE}_{number}");
        let db_pool = services.create_database(&database).await?;

        let redis_url = format!(
            "redis://{}:{}/{number}",
            services.redis_host, services.redis_port
        );
        let redis_client = RedisClient::open(redis_url.as_str())?;

        let mock_ai_server = MockAIServer::start().await?;

        Ok(Self {
            db_pool,
            admin_database_url: services.admin_url(&database),
            redis_client,
            mock_ai_server,
            redis_url,
        })
    }

    /// Connect as the database admin, for tests that change the schema. `db_pool` can't.
    pub async fn admin_connection(&self) -> Result<PgConnection> {
        Ok(PgConnection::connect(&self.admin_database_url).await?)
    }

    /// Get database configuration for services
    pub fn database_config(&self) -> DatabaseConfig {
        DatabaseConfig {
            database_url: self.db_pool.database_url().to_string(),
            max_connections: 5,
            acquire_timeout_seconds: 30,
            require_ssl: false,
        }
    }

    /// Get Redis configuration for services
    pub fn redis_config(&self) -> RedisConfig {
        RedisConfig {
            redis_url: self.redis_url.clone(),
        }
    }

    /// Seed the test database with minimal required data
    async fn seed_database(pool: &PgPool) -> Result<()> {
        let user_id = "01JGF7V3E0Y2R1X8P5Q7W9T4N6";
        let source_id = "01JGF7V3E0Y2R1X8P5Q7W9T4N7";

        sqlx::query(
            r#"
            INSERT INTO users (id, email, password_hash, created_at, updated_at)
            VALUES ($1, 'test@example.com', 'hash', NOW(), NOW())
            ON CONFLICT (id) DO NOTHING
            "#,
        )
        .bind(user_id)
        .execute(pool)
        .await?;

        sqlx::query(
            r#"
            INSERT INTO sources (id, name, source_type, config, created_by, created_at, updated_at)
            VALUES ($1, 'Test Source', 'local_files', '{}', $2, NOW(), NOW())
            ON CONFLICT (id) DO NOTHING
            "#,
        )
        .bind(source_id)
        .bind(user_id)
        .execute(pool)
        .await?;

        sqlx::query(
            r#"
            INSERT INTO embedding_providers (id, name, provider_type, config, is_current, is_deleted)
            VALUES ('01TEST_EMBED_PROV', 'test', 'local', '{"model": "test-model"}', TRUE, FALSE)
            ON CONFLICT (id) DO NOTHING
            "#,
        )
        .execute(pool)
        .await?;

        Ok(())
    }
}

/// An S3 stand-in for the few tests that need one. It is removed on drop.
pub struct TestS3 {
    pub endpoint: String,
    _container: ContainerAsync<LocalStack>,
}

impl TestS3 {
    /// Starts the container with one empty bucket.
    pub async fn start(bucket: &str) -> Result<Self> {
        // Only the s3 service is needed; booting the full service set is slow
        // enough that waiting for the ready message times out.
        let container = LocalStack::default()
            .with_env_var("SERVICES", "s3")
            .start()
            .await?;
        let (ip, port) = resolve_ip(&container, 4566).await?;

        // SAFETY: test-only, and every test that reads these sets the same values.
        unsafe {
            std::env::set_var("AWS_ACCESS_KEY_ID", "test");
            std::env::set_var("AWS_SECRET_ACCESS_KEY", "test");
            std::env::set_var("AWS_DEFAULT_REGION", "us-east-1");
        }

        let endpoint = format!("http://{ip}:{port}");
        reqwest::Client::new()
            .put(format!("{endpoint}/{bucket}"))
            .send()
            .await?
            .error_for_status()?;

        Ok(Self {
            endpoint,
            _container: container,
        })
    }
}

/// Mock AI server for testing
pub struct MockAIServer {
    pub base_url: String,
    /// Request bodies received on `/prompt`, oldest first.
    pub prompt_requests: Arc<Mutex<Vec<serde_json::Value>>>,
    /// File names that `/extract` cannot read (HTTP 422). Other files come
    /// back as they are for `text/*` types, and without text otherwise.
    pub unreadable_files: Arc<Mutex<HashSet<String>>>,
    _server_handle: tokio::task::JoinHandle<()>,
}

impl MockAIServer {
    /// Start the mock AI server
    pub async fn start() -> Result<Self> {
        use axum::{
            Router,
            extract::Multipart,
            http::StatusCode,
            response::{IntoResponse, Json},
            routing::{get, post},
        };
        use serde::{Deserialize, Serialize};
        use tokio::net::TcpListener;

        #[derive(Deserialize)]
        struct EmbeddingRequest {
            texts: Vec<String>,
            task: Option<String>,
            chunk_size: Option<i32>,
            chunking_mode: Option<String>,
        }

        #[derive(Serialize)]
        struct EmbeddingResponse {
            embeddings: Vec<Vec<Vec<f32>>>,
            chunks_count: Vec<i32>,
            chunks: Vec<Vec<(i32, i32)>>,
            model_name: String,
        }

        #[derive(Deserialize)]
        struct RagRequest {
            query: String,
            context: Vec<String>,
        }

        #[derive(Serialize)]
        struct RagResponse {
            answer: String,
        }

        #[derive(Deserialize)]
        struct GenerateRequest {
            prompt: String,
        }

        #[derive(Serialize)]
        struct GenerateResponse {
            response: String,
        }

        async fn mock_embeddings(Json(req): Json<EmbeddingRequest>) -> Json<EmbeddingResponse> {
            let mut embeddings = Vec::new();
            let mut chunks_count = Vec::new();
            let mut chunks = Vec::new();

            for text in &req.texts {
                let embedding = generate_test_embedding(text);
                embeddings.push(vec![embedding]);
                chunks_count.push(1);
                chunks.push(vec![(0, text.chars().count() as i32)]);
            }

            Json(EmbeddingResponse {
                embeddings,
                chunks_count,
                chunks,
                model_name: "test-model".to_string(),
            })
        }

        async fn mock_rag(Json(req): Json<RagRequest>) -> Json<RagResponse> {
            let answer = format!(
                "Based on the context about '{}', here is the answer: {}",
                req.query,
                req.context.join(" ")
            );
            Json(RagResponse { answer })
        }

        async fn mock_generate(Json(req): Json<GenerateRequest>) -> Json<GenerateResponse> {
            let response = format!("Mock AI response for: {}", req.prompt);
            Json(GenerateResponse { response })
        }

        async fn health() -> (axum::http::StatusCode, &'static str) {
            (axum::http::StatusCode::OK, "OK")
        }

        let prompt_requests = Arc::new(Mutex::new(Vec::new()));
        let recorded_prompts = Arc::clone(&prompt_requests);
        let mock_prompt = move |Json(body): Json<serde_json::Value>| async move {
            recorded_prompts.lock().unwrap().push(body);
            "Mock AI response?"
        };

        let unreadable_files = Arc::new(Mutex::new(HashSet::new()));
        let unreadable = Arc::clone(&unreadable_files);
        let mock_extract = move |mut multipart: Multipart| async move {
            let mut data = Vec::new();
            let mut mime_type = None;
            let mut filename = None;
            while let Some(field) = multipart.next_field().await.unwrap() {
                let name = field.name().map(str::to_string);
                match name.as_deref() {
                    Some("file") => data = field.bytes().await.unwrap().to_vec(),
                    Some("mime_type") => mime_type = Some(field.text().await.unwrap()),
                    Some("filename") => filename = Some(field.text().await.unwrap()),
                    _ => {}
                }
            }
            let mime_type = mime_type.expect("extract requests name the MIME type");
            if let Some(name) = filename.filter(|name| unreadable.lock().unwrap().contains(name)) {
                let detail = format!("Cannot read {}", name);
                return (
                    StatusCode::UNPROCESSABLE_ENTITY,
                    Json(serde_json::json!({ "detail": detail })),
                )
                    .into_response();
            }
            let text = if mime_type.starts_with("text/") {
                String::from_utf8_lossy(&data).into_owned()
            } else {
                String::new()
            };
            Json(serde_json::json!({ "text": text })).into_response()
        };

        let app = Router::new()
            .route("/prompt", post(mock_prompt))
            .route("/extract", post(mock_extract))
            .route("/embeddings", post(mock_embeddings))
            .route("/rag", post(mock_rag))
            .route("/generate", post(mock_generate))
            .route("/health", get(health));

        let listener = TcpListener::bind("127.0.0.1:0").await?;
        let addr = listener.local_addr()?;
        let port = addr.port();

        let server_handle = tokio::spawn(async move {
            axum::serve(listener, app).await.unwrap();
        });

        sleep(Duration::from_millis(100)).await;

        Ok(Self {
            base_url: format!("http://127.0.0.1:{}", port),
            prompt_requests,
            unreadable_files,
            _server_handle: server_handle,
        })
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn migrator_host_follows_bridge_mode() {
        let pg_ip: IpAddr = "172.17.0.5".parse().unwrap();
        let pg_port: u16 = 5432;

        // Default mapped-port mode: the migrator container reaches Postgres
        // through the Docker host gateway, never localhost.
        assert_eq!(
            migrator_postgres_address_inner(pg_ip, pg_port, false),
            ("host.docker.internal".to_string(), pg_port)
        );

        // Direct bridge mode: the migrator uses the Postgres bridge IP with
        // the container's internal port.
        assert_eq!(
            migrator_postgres_address_inner(pg_ip, pg_port, true),
            (pg_ip.to_string(), pg_port)
        );
    }
}

/// Generate a deterministic 1024-dim embedding from text using word-level hashing.
/// Shared between the mock AI server and test data seeding so that semantically
/// similar texts (sharing words) produce similar embeddings.
pub fn generate_test_embedding(text: &str) -> Vec<f32> {
    let mut embedding = vec![0.0f32; 1024];
    let lower = text.to_lowercase();

    // Word-level hashing (primary signal)
    for word in lower.split_whitespace() {
        let mut hasher = DefaultHasher::new();
        word.hash(&mut hasher);
        let dim = (hasher.finish() % 1024) as usize;
        embedding[dim] += 1.0;
    }

    // Character trigram hashing (provides baseline overlap between texts)
    let chars: Vec<char> = lower.chars().collect();
    for window in chars.windows(3) {
        let mut hasher = DefaultHasher::new();
        window.hash(&mut hasher);
        let dim = (hasher.finish() % 1024) as usize;
        embedding[dim] += 0.1;
    }

    let norm: f32 = embedding.iter().map(|x| x * x).sum::<f32>().sqrt();
    if norm > 0.0 {
        for x in &mut embedding {
            *x /= norm;
        }
    }
    embedding
}
