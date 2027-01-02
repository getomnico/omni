pub mod executor;
pub mod handlers;
pub mod models;
pub mod versioning;

use std::path::PathBuf;
use std::sync::Arc;

use axum::Router;
use axum::extract::{DefaultBodyLimit, Request};
use axum::http::StatusCode;
use axum::middleware::{self, Next};
use axum::response::{IntoResponse, Json, Response};
use axum::routing::{get, post};
use tokio::sync::{Semaphore, SemaphorePermit};
use tower_http::trace::TraceLayer;

use crate::executor::{sandboxed_command, temp_root};

#[derive(Debug, Clone)]
pub struct SandboxConfig {
    pub port: u16,
    pub scratch_dir: PathBuf,
    pub execution_timeout: u64,
    pub sandbox_enabled: bool,
    pub sandbox_exec_path: Option<String>,
}

impl SandboxConfig {
    pub fn from_env() -> Self {
        Self {
            port: std::env::var("PORT")
                .ok()
                .and_then(|v| v.parse().ok())
                .unwrap_or(8090),
            scratch_dir: PathBuf::from(
                std::env::var("SCRATCH_DIR").unwrap_or_else(|_| "/scratch".into()),
            ),
            execution_timeout: std::env::var("EXECUTION_TIMEOUT")
                .ok()
                .and_then(|v| v.parse().ok())
                .unwrap_or(30),
            sandbox_enabled: std::env::var("SANDBOX_ENABLED")
                .unwrap_or_else(|_| "true".into())
                .to_lowercase()
                == "true",
            sandbox_exec_path: std::env::var("SANDBOX_EXEC_PATH").ok(),
        }
    }
}

#[derive(Debug)]
pub struct AppState {
    pub config: SandboxConfig,
    pub git_locks: versioning::GitLocks,
    text_files: Semaphore,
}

impl AppState {
    pub fn new(config: SandboxConfig) -> Self {
        Self {
            config,
            git_locks: versioning::GitLocks::new(),
            text_files: Semaphore::new(2),
        }
    }

    /// Hold this while a text file is in memory. Each one may be large, and all chats share the
    /// memory.
    pub async fn text_file_permit(&self) -> SemaphorePermit<'_> {
        // Unwrap is safe: the semaphore is never closed.
        self.text_files.acquire().await.unwrap()
    }
}

#[derive(Debug, thiserror::Error)]
pub enum SandboxError {
    #[error("Bad request: {0}")]
    BadRequest(String),
    #[error("Not found: {0}")]
    NotFound(String),
    #[error("Internal error: {0}")]
    Internal(String),
}

impl IntoResponse for SandboxError {
    fn into_response(self) -> axum::response::Response {
        let (status, message) = match &self {
            SandboxError::BadRequest(msg) => (StatusCode::BAD_REQUEST, msg.clone()),
            SandboxError::NotFound(msg) => (StatusCode::NOT_FOUND, msg.clone()),
            SandboxError::Internal(msg) => (StatusCode::INTERNAL_SERVER_ERROR, msg.clone()),
        };
        let body = serde_json::json!({ "detail": message });
        (status, Json(body)).into_response()
    }
}

pub fn create_app(state: Arc<AppState>) -> Router {
    Router::new()
        .route("/health", get(handlers::health))
        .route("/execute/bash", post(handlers::execute_bash))
        .route("/execute/python", post(handlers::execute_python))
        .route("/components/build", post(handlers::build_component))
        // Override axum's 2 MB default body limit. Connector text results such as
        // Google Workspace discovery schemas can exceed that while still being
        // reasonable to save for selective inspection with read_file.
        .route(
            "/files/write",
            post(handlers::write_file).layer(DefaultBodyLimit::max(50 * 1024 * 1024)),
        )
        // Attachments fetched from connector sources (Gmail, Drive, etc.) can be
        // tens of MB, and this payload is base64-encoded JSON so it's ~33% larger
        // than the raw bytes. Matches the precedent in services/connector-manager.
        .route(
            "/files/write_binary",
            post(handlers::write_file_binary).layer(DefaultBodyLimit::max(400 * 1024 * 1024)),
        )
        .route("/files/read", post(handlers::read_file))
        .route("/files/edit", post(handlers::edit_file))
        .route("/files/versions", post(handlers::file_versions))
        .route("/files/stat", post(handlers::file_stat))
        .route("/files/download", get(handlers::download_file))
        .route("/files/preview-pdf", get(handlers::preview_pdf))
        .layer(middleware::from_fn(refuse_outbound))
        .layer(TraceLayer::new_for_http())
        .with_state(state)
}

/// The same as `refuse_outbound` in shared/src/net.rs, which this service doesn't depend on.
async fn refuse_outbound(request: Request, next: Next) -> Response {
    if request.headers().contains_key("omni-outbound") {
        return StatusCode::FORBIDDEN.into_response();
    }
    next.run(request).await
}

async fn landlock_smoke_test(config: &SandboxConfig) -> anyhow::Result<()> {
    let test_dir = config.scratch_dir.join("_landlock_test");
    tokio::fs::create_dir_all(&test_dir).await?;

    let output = tokio::time::timeout(
        std::time::Duration::from_secs(10),
        sandboxed_command(config, &test_dir, &test_dir, &["echo", "ok"])?.output(),
    )
    .await??;

    let _ = tokio::fs::remove_dir(&test_dir).await;

    if !output.status.success() {
        let stderr = String::from_utf8_lossy(&output.stderr);
        anyhow::bail!(
            "Landlock smoke test failed (exit {}): {}",
            output.status.code().unwrap_or(-1),
            stderr
        );
    }

    tracing::info!("Landlock smoke test passed");
    Ok(())
}

pub async fn run_server() -> anyhow::Result<()> {
    let _ = dotenvy::dotenv();

    tracing_subscriber::fmt()
        .with_env_filter(
            tracing_subscriber::EnvFilter::try_from_default_env().unwrap_or_else(|_| "info".into()),
        )
        .init();

    let config = SandboxConfig::from_env();
    tracing::info!(
        port = config.port,
        scratch_dir = %config.scratch_dir.display(),
        sandbox_enabled = config.sandbox_enabled,
        timeout = config.execution_timeout,
        "Starting sandbox service"
    );

    // Ensure scratch directory exists
    tokio::fs::create_dir_all(&config.scratch_dir).await?;

    match tokio::fs::remove_dir_all(temp_root(&config)).await {
        Err(e) if e.kind() != std::io::ErrorKind::NotFound => {
            tracing::warn!(error = %e, "Cannot remove old temporary files");
        }
        _ => {}
    }

    // User code runs as the same user. This stops it from attaching to the server with ptrace.
    #[cfg(target_os = "linux")]
    if unsafe { nix::libc::prctl(nix::libc::PR_SET_DUMPABLE, 0, 0, 0, 0) } != 0 {
        anyhow::bail!("prctl(PR_SET_DUMPABLE) failed");
    }

    if config.sandbox_enabled {
        landlock_smoke_test(&config).await?;
    } else {
        tracing::warn!("Sandbox isolation is disabled: user code can reach the network");
    }

    let state = Arc::new(AppState::new(config.clone()));
    let app = create_app(state);

    let addr = format!("0.0.0.0:{}", config.port);
    tracing::info!("Listening on {addr}");
    let listener = tokio::net::TcpListener::bind(&addr).await?;
    axum::serve(listener, app).await?;

    Ok(())
}
