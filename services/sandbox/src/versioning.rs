//! Git-based per-chat file versioning.
//!
//! Each chat directory is its own git repository. Every mutating request
//! (write, edit, bash, python) ends with an auto-commit so that artifacts can
//! be pinned to the exact version that was presented, and history can be
//! listed/restored later. Git failures are logged but never fail the request —
//! versioning is best-effort around the primary operation.

use std::collections::HashMap;
use std::io::Seek;
use std::path::Path;
use std::process::Stdio;
use std::sync::Arc;
use std::time::Duration;

use tokio::fs::File;
use tokio::sync::{Mutex, Semaphore};
use tracing::debug;

use crate::executor::{bounded_output, chat_temp_dir, sandboxed_command, write_new_file};
use crate::{SandboxConfig, SandboxError};

const GIT_TIMEOUT: Duration = Duration::from_secs(15);
const GIT_AUTHOR_NAME: &str = "omni-sandbox";
const GIT_AUTHOR_EMAIL: &str = "sandbox@omni.local";
const GIT_IGNORE: &str = "_script.py\n";

/// Serializes git operations per chat directory. Concurrent requests for the
/// same chat would otherwise race on git's index.lock and lose commits.
#[derive(Default, Debug)]
pub struct GitLocks {
    locks: Mutex<HashMap<String, Arc<Semaphore>>>,
}

impl GitLocks {
    pub fn new() -> Self {
        Self::default()
    }

    async fn lock(&self, chat_id: &str) -> OwnedPermit {
        let sema = {
            let mut map = self.locks.lock().await;
            map.entry(chat_id.to_string())
                .or_insert_with(|| Arc::new(Semaphore::new(1)))
                .clone()
        };
        // Unwrap is safe: each semaphore has one permit and is never closed.
        OwnedPermit(sema.acquire_owned().await.unwrap())
    }
}

// Held across the critical section purely for its Drop guard effect.
struct OwnedPermit(#[allow(dead_code)] tokio::sync::OwnedSemaphorePermit);

async fn run_git(
    config: &SandboxConfig,
    chat_dir: &Path,
    args: &[&str],
    stdout: Stdio,
) -> Result<Vec<u8>, String> {
    let author_name = format!("user.name={GIT_AUTHOR_NAME}");
    let author_email = format!("user.email={GIT_AUTHOR_EMAIL}");
    let mut command = vec![
        "git",
        "-c",
        &author_name,
        "-c",
        &author_email,
        "-c",
        "commit.gpgsign=false",
        "-c",
        "core.autocrlf=false",
    ];
    command.extend_from_slice(args);

    let output = tokio::time::timeout(GIT_TIMEOUT, async {
        let mut git =
            sandboxed_command(config, chat_dir, &chat_temp_dir(config, chat_dir), &command)
                .map_err(|e| format!("cannot prepare git: {e}"))?;
        git.env("GIT_CONFIG_GLOBAL", "/dev/null")
            .env("GIT_CONFIG_SYSTEM", "/dev/null")
            .env("GIT_TERMINAL_PROMPT", "0")
            .stdout(stdout);
        bounded_output(git)
            .await
            .map_err(|e| format!("git spawn failed: {e}"))
    })
    .await
    .map_err(|_| "git command timed out".to_string())?
    .map_err(|e| format!("git failed: {e}"))?;

    if !output.status.success() {
        return Err(format!(
            "git {} failed: {}",
            args.first().unwrap_or(&""),
            String::from_utf8_lossy(&output.stderr).trim()
        ));
    }
    Ok(output.stdout)
}

/// Ensure the chat directory is an initialized git repo with a .gitignore for
/// internal files. Does not create the directory.
pub async fn ensure_repo(config: &SandboxConfig, chat_dir: &Path) {
    if !chat_dir.exists() || chat_dir.join(".git").exists() {
        return;
    }

    if let Err(e) = run_git(config, chat_dir, &["init", "-q"], Stdio::piped()).await {
        debug!(error = %e, "git init failed for chat dir");
        return;
    }
    let _ = write_new_file(&chat_dir.join(".gitignore"), GIT_IGNORE.as_bytes()).await;
}

/// Commit all changes in the chat directory. No-op when nothing changed.
pub async fn commit(
    config: &SandboxConfig,
    chat_dir: &Path,
    chat_id: &str,
    locks: &GitLocks,
    message: &str,
) {
    ensure_repo(config, chat_dir).await;
    let _guard = locks.lock(chat_id).await;

    // One commit runs at a time, so a lock here was left by a git that got killed.
    let _ = tokio::fs::remove_file(chat_dir.join(".git/index.lock")).await;

    if let Err(e) = run_git(config, chat_dir, &["add", "-A", "--", "."], Stdio::piped()).await {
        debug!(error = %e, "git add failed for chat dir");
        return;
    }

    // Exit code 1 with "nothing to commit" is expected and surfaces here as an
    // error string — treat it as success.
    if let Err(e) = run_git(
        config,
        chat_dir,
        &["commit", "-q", "-m", message, "--allow-empty"],
        Stdio::piped(),
    )
    .await
        && !e.contains("nothing to commit")
    {
        debug!(error = %e, "git commit failed for chat dir");
    }
}

/// SHA of the latest commit that touched `rel_path`, or None when the file has
/// no committed version yet.
pub async fn head_version(
    config: &SandboxConfig,
    chat_dir: &Path,
    rel_path: &str,
) -> Option<String> {
    let output = run_git(
        config,
        chat_dir,
        &[
            "log",
            "-1",
            "--format=%H",
            "--",
            &sanitize_git_path(rel_path),
        ],
        Stdio::piped(),
    )
    .await
    .ok()?;
    let sha = String::from_utf8_lossy(&output).trim().to_string();
    if sha.is_empty() { None } else { Some(sha) }
}

pub struct FileVersion {
    pub sha: String,
    pub timestamp: String,
    pub message: String,
}

/// The latest 500 commits of one file, newest first.
pub async fn list_versions(
    config: &SandboxConfig,
    chat_dir: &Path,
    rel_path: &str,
) -> Result<Vec<FileVersion>, String> {
    let output = run_git(
        config,
        chat_dir,
        &[
            "log",
            "--max-count=500",
            "--format=%H%x1f%aI%x1f%s",
            "--",
            &sanitize_git_path(rel_path),
        ],
        Stdio::piped(),
    )
    .await?;

    let text = String::from_utf8_lossy(&output);
    Ok(text
        .lines()
        .filter(|line| !line.trim().is_empty())
        .filter_map(|line| {
            let mut parts = line.split('\x1f');
            Some(FileVersion {
                sha: parts.next()?.to_string(),
                timestamp: parts.next()?.to_string(),
                message: parts.next().unwrap_or("").to_string(),
            })
        })
        .collect())
}

/// File content at a specific commit. Empty history means git itself erred or
/// the repo is missing — callers turn that into a 404/502 upstream.
pub async fn read_version(
    config: &SandboxConfig,
    chat_dir: &Path,
    sha: &str,
    rel_path: &str,
) -> Result<File, SandboxError> {
    if !sha.chars().all(|c| c.is_ascii_hexdigit()) {
        return Err(SandboxError::NotFound("Invalid version ref".into()));
    }
    let failed =
        |e: std::io::Error| SandboxError::Internal(format!("Cannot store the file version: {e}"));
    // The file has no name, so user code can't reach it and it's gone once it's closed.
    let mut content = tempfile::tempfile_in(&config.scratch_dir).map_err(failed)?;
    run_git(
        config,
        chat_dir,
        &["show", &format!("{sha}:{}", sanitize_git_path(rel_path))],
        content.try_clone().map_err(failed)?.into(),
    )
    .await
    .map_err(SandboxError::NotFound)?;
    content.rewind().map_err(failed)?;
    Ok(File::from_std(content))
}

/// Refuse paths git would interpret as options; callers already validated the
/// path stays inside the chat dir.
fn sanitize_git_path(rel_path: &str) -> String {
    if rel_path.starts_with('-') {
        format!("./{rel_path}")
    } else {
        rel_path.to_string()
    }
}

pub fn commit_message(tool: &str, path: Option<&str>) -> String {
    match path {
        Some(p) => format!("{tool}: {p}"),
        None => tool.to_string(),
    }
}
