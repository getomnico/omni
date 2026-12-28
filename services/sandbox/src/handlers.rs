use std::path::{Path, PathBuf};
use std::sync::Arc;
use std::time::{Duration, SystemTime, UNIX_EPOCH};

use axum::Json;
use axum::extract::{Query, State};
use axum::http::header;
use axum::response::Response;
use nix::fcntl::OFlag;
use tokio::fs;
use tokio::io::AsyncReadExt;

use crate::executor::{
    MAX_OUTPUT_SIZE, bounded_output, run_command, sandboxed_command, truncate_output,
    write_new_file,
};
use crate::models::*;
use crate::versioning;
use crate::{AppState, SandboxConfig, SandboxError};

/// The largest file this service or the AI service holds in memory.
pub const MAX_FILE_BYTES: usize = 100_000_000;

/// Reads a file that user code may have made too big, or may have replaced with a pipe that never
/// ends.
async fn read_user_file(path: &Path, name: &str) -> Result<Vec<u8>, SandboxError> {
    let failed = |e: std::io::Error| SandboxError::Internal(format!("Cannot read file: {e}"));
    let file = fs::OpenOptions::new()
        .read(true)
        // Without this, opening a named pipe waits for a writer.
        .custom_flags(OFlag::O_NONBLOCK.bits())
        .open(path)
        .await
        .map_err(failed)?;
    if !file.metadata().await.map_err(failed)?.is_file() {
        return Err(SandboxError::BadRequest(format!("Not a file: {name}")));
    }

    let mut content = Vec::new();
    file.take(MAX_FILE_BYTES as u64 + 1)
        .read_to_end(&mut content)
        .await
        .map_err(failed)?;
    if content.len() > MAX_FILE_BYTES {
        return Err(SandboxError::BadRequest(format!(
            "File {name} is over the {} MB limit. Use run_bash to work with it.",
            MAX_FILE_BYTES / 1_000_000
        )));
    }
    Ok(content)
}

fn get_chat_dir(scratch_dir: &Path, chat_id: &str) -> Result<PathBuf, SandboxError> {
    if chat_id.is_empty()
        || chat_id.len() > 128
        || !chat_id
            .chars()
            .all(|character| character.is_ascii_alphanumeric() || matches!(character, '-' | '_'))
    {
        return Err(SandboxError::BadRequest("Invalid chat_id".into()));
    }
    Ok(scratch_dir.join(chat_id))
}

fn validate_path(chat_dir: &Path, relative_path: &str) -> Result<PathBuf, SandboxError> {
    if relative_path.is_empty() || relative_path.len() > 256 {
        return Err(SandboxError::BadRequest("Invalid path".into()));
    }

    let relative = Path::new(relative_path);
    if relative.is_absolute() || relative_path.contains('\0') {
        return Err(SandboxError::BadRequest("Path must be relative".into()));
    }
    for component in relative.components() {
        if !matches!(component, std::path::Component::Normal(_)) {
            return Err(SandboxError::BadRequest(
                "Paths may not contain '.', '..', or platform-specific path components".into(),
            ));
        }
    }

    let full_path = chat_dir.join(relative);
    let chat_dir_resolved = chat_dir
        .canonicalize()
        .map_err(|e| SandboxError::Internal(format!("Cannot resolve chat dir: {e}")))?;

    // Canonicalize the file when it exists, otherwise canonicalize its nearest
    // existing ancestor. This rejects symlinks that point outside the chat.
    let resolved = if full_path.exists() {
        full_path
            .canonicalize()
            .map_err(|e| SandboxError::Internal(format!("Cannot resolve path: {e}")))?
    } else {
        let mut ancestor = full_path.as_path();
        while !ancestor.exists() {
            // A link to something that doesn't exist yet. Writing would create its target.
            if ancestor.is_symlink() {
                return Err(SandboxError::BadRequest(
                    "Path traversal not allowed".into(),
                ));
            }
            ancestor = ancestor
                .parent()
                .ok_or_else(|| SandboxError::BadRequest("Invalid path".into()))?;
        }
        let suffix = full_path
            .strip_prefix(ancestor)
            .map_err(|_| SandboxError::BadRequest("Invalid path".into()))?;
        ancestor
            .canonicalize()
            .map_err(|e| SandboxError::Internal(format!("Cannot resolve path: {e}")))?
            .join(suffix)
    };

    if !resolved.starts_with(&chat_dir_resolved) {
        return Err(SandboxError::BadRequest(
            "Path traversal not allowed".into(),
        ));
    }

    Ok(full_path)
}

fn validate_component_path(
    chat_dir: &Path,
    path: &str,
    extension: &str,
) -> Result<PathBuf, SandboxError> {
    if !path.ends_with(extension) {
        return Err(SandboxError::BadRequest(format!(
            "Component path must end in {extension}"
        )));
    }
    validate_path(chat_dir, path)
}

pub async fn health() -> Json<HealthResponse> {
    Json(HealthResponse {
        status: "healthy".into(),
    })
}

pub async fn execute_bash(
    State(state): State<Arc<AppState>>,
    Json(req): Json<BashRequest>,
) -> Result<Json<ExecutionResult>, SandboxError> {
    let chat_dir = get_chat_dir(&state.config.scratch_dir, &req.chat_id)?;
    fs::create_dir_all(&chat_dir)
        .await
        .map_err(|e| SandboxError::Internal(format!("Cannot create chat dir: {e}")))?;

    let result = run_command(&state.config, &chat_dir, &["bash", "-c", &req.command])
        .await
        .map_err(|e| SandboxError::Internal(e))?;

    versioning::commit(
        &state.config,
        &chat_dir,
        &req.chat_id,
        &state.git_locks,
        &versioning::commit_message("run_bash", None),
    )
    .await;

    Ok(Json(result))
}

pub async fn execute_python(
    State(state): State<Arc<AppState>>,
    Json(req): Json<PythonRequest>,
) -> Result<Json<ExecutionResult>, SandboxError> {
    let chat_dir = get_chat_dir(&state.config.scratch_dir, &req.chat_id)?;
    fs::create_dir_all(&chat_dir)
        .await
        .map_err(|e| SandboxError::Internal(format!("Cannot create chat dir: {e}")))?;

    let script_path = chat_dir.join("_script.py");
    let _ = fs::remove_file(&script_path).await;
    write_new_file(&script_path, req.code.as_bytes())
        .await
        .map_err(|e| SandboxError::Internal(format!("Cannot write script: {e}")))?;

    let script_str = script_path.to_string_lossy().to_string();
    let result = run_command(&state.config, &chat_dir, &["python3", &script_str])
        .await
        .map_err(|e| SandboxError::Internal(e))?;

    // Clean up script file (best effort)
    let _ = fs::remove_file(&script_path).await;

    versioning::commit(
        &state.config,
        &chat_dir,
        &req.chat_id,
        &state.git_locks,
        &versioning::commit_message("run_python", None),
    )
    .await;

    Ok(Json(result))
}

pub async fn write_file(
    State(state): State<Arc<AppState>>,
    Json(req): Json<FileWriteRequest>,
) -> Result<Json<FileResult>, SandboxError> {
    let chat_dir = get_chat_dir(&state.config.scratch_dir, &req.chat_id)?;
    fs::create_dir_all(&chat_dir)
        .await
        .map_err(|e| SandboxError::Internal(format!("Cannot create chat dir: {e}")))?;

    let file_path = validate_path(&chat_dir, &req.path)?;

    if let Some(parent) = file_path.parent() {
        fs::create_dir_all(parent)
            .await
            .map_err(|e| SandboxError::Internal(format!("Cannot create directories: {e}")))?;
    }

    let byte_count = req.content.len();
    fs::write(&file_path, &req.content)
        .await
        .map_err(|e| SandboxError::Internal(format!("Cannot write file: {e}")))?;

    versioning::commit(
        &state.config,
        &chat_dir,
        &req.chat_id,
        &state.git_locks,
        &versioning::commit_message("write_file", Some(&req.path)),
    )
    .await;

    Ok(Json(FileResult {
        content: format!("File written successfully ({byte_count} bytes)"),
        path: req.path,
    }))
}

pub async fn write_file_binary(
    State(state): State<Arc<AppState>>,
    Json(req): Json<BinaryFileWriteRequest>,
) -> Result<Json<FileResult>, SandboxError> {
    use base64::Engine;

    let chat_dir = get_chat_dir(&state.config.scratch_dir, &req.chat_id)?;
    fs::create_dir_all(&chat_dir)
        .await
        .map_err(|e| SandboxError::Internal(format!("Cannot create chat dir: {e}")))?;

    let file_path = validate_path(&chat_dir, &req.path)?;

    if let Some(parent) = file_path.parent() {
        fs::create_dir_all(parent)
            .await
            .map_err(|e| SandboxError::Internal(format!("Cannot create directories: {e}")))?;
    }

    let decoded_bytes = base64::engine::general_purpose::STANDARD
        .decode(&req.content_base64)
        .map_err(|e| SandboxError::BadRequest(format!("Invalid base64 content: {e}")))?;

    let byte_count = decoded_bytes.len();
    fs::write(&file_path, &decoded_bytes)
        .await
        .map_err(|e| SandboxError::Internal(format!("Cannot write file: {e}")))?;

    versioning::commit(
        &state.config,
        &chat_dir,
        &req.chat_id,
        &state.git_locks,
        &versioning::commit_message("write_file", Some(&req.path)),
    )
    .await;

    Ok(Json(FileResult {
        content: format!("Binary file written successfully ({byte_count} bytes)"),
        path: req.path,
    }))
}

pub async fn edit_file(
    State(state): State<Arc<AppState>>,
    Json(req): Json<FileEditRequest>,
) -> Result<Json<FileResult>, SandboxError> {
    let chat_dir = get_chat_dir(&state.config.scratch_dir, &req.chat_id)?;

    let file_path = validate_path(&chat_dir, &req.path)?;

    if !file_path.exists() {
        return Err(SandboxError::NotFound(format!(
            "File not found: {}",
            req.path
        )));
    }

    let raw = read_user_file(&file_path, &req.path).await?;

    let content = String::from_utf8(raw).map_err(|_| {
        SandboxError::BadRequest(format!(
            "File {} is binary and cannot be edited with edit_file. Use run_python or run_bash to modify it.",
            req.path
        ))
    })?;

    if req.old_string.is_empty() {
        return Err(SandboxError::BadRequest(
            "old_string must not be empty".into(),
        ));
    }

    let match_count = content.matches(&req.old_string).count();
    if match_count == 0 {
        return Err(SandboxError::BadRequest(
            "old_string not found in file. Use read_file to check the exact content, then retry."
                .into(),
        ));
    }
    let replace_all = req.replace_all.unwrap_or(false);
    if match_count > 1 && !replace_all {
        return Err(SandboxError::BadRequest(format!(
            "old_string matches {match_count} locations. Either include more surrounding context to make it unique, or pass replace_all=true to replace every occurrence."
        )));
    }

    let replacements = if replace_all { match_count } else { 1 };
    let updated_len =
        content.len() - replacements * req.old_string.len() + replacements * req.new_string.len();
    if updated_len > MAX_FILE_BYTES {
        return Err(SandboxError::BadRequest(format!(
            "The edited file would be over the {} MB limit",
            MAX_FILE_BYTES / 1_000_000
        )));
    }
    let updated = if replace_all {
        content.replace(&req.old_string, &req.new_string)
    } else {
        content.replacen(&req.old_string, &req.new_string, 1)
    };

    fs::write(&file_path, updated)
        .await
        .map_err(|e| SandboxError::Internal(format!("Cannot write file: {e}")))?;

    versioning::commit(
        &state.config,
        &chat_dir,
        &req.chat_id,
        &state.git_locks,
        &versioning::commit_message("edit_file", Some(&req.path)),
    )
    .await;

    Ok(Json(FileResult {
        content: format!(
            "File edited successfully ({replacements} replacement{}). Call present_artifact if the user should see the updated file.",
            if replacements == 1 { "" } else { "s" }
        ),
        path: req.path,
    }))
}

pub async fn read_file(
    State(state): State<Arc<AppState>>,
    Json(req): Json<FileReadRequest>,
) -> Result<Json<FileResult>, SandboxError> {
    let chat_dir = get_chat_dir(&state.config.scratch_dir, &req.chat_id)?;
    fs::create_dir_all(&chat_dir)
        .await
        .map_err(|e| SandboxError::Internal(format!("Cannot create chat dir: {e}")))?;

    let file_path = validate_path(&chat_dir, &req.path)?;

    if !file_path.exists() {
        return Err(SandboxError::NotFound(format!(
            "File not found: {}",
            req.path
        )));
    }

    let raw = String::from_utf8(read_user_file(&file_path, &req.path).await?)
        .map_err(|e| SandboxError::Internal(format!("Cannot read file: {e}")))?;

    let total = raw.lines().count();

    const MAX_FULL_READ_BYTES: usize = 20_000; // ~20KB

    let has_range = req.start_line.is_some() || req.end_line.is_some();

    if !has_range && raw.len() > MAX_FULL_READ_BYTES {
        let size_kb = raw.len() / 1024;
        return Err(SandboxError::BadRequest(format!(
            "File is {size_kb}KB ({total} lines) which exceeds the {}KB limit for a full read. \
             Use start_line/end_line to read a specific range, or use run_bash with grep to find relevant sections first.",
            MAX_FULL_READ_BYTES / 1024
        )));
    }

    let start = req.start_line.unwrap_or(1).max(1).min(total.max(1));
    let end = req.end_line.unwrap_or(total).max(1).min(total.max(1));

    let mut content = String::new();
    if total > 0 && start <= end {
        for (number, line) in (1..=end).zip(raw.lines()).skip(start - 1) {
            if content.len() > MAX_OUTPUT_SIZE {
                break;
            }
            if number > start {
                content.push('\n');
            }
            content.push_str(&format!("{number} | {line}"));
        }
    }

    Ok(Json(FileResult {
        content: truncate_output(&content),
        path: req.path,
    }))
}

pub async fn build_component(
    State(state): State<Arc<AppState>>,
    Json(req): Json<BuildComponentRequest>,
) -> Result<Json<BuildComponentResponse>, SandboxError> {
    let chat_dir = get_chat_dir(&state.config.scratch_dir, &req.chat_id)?;
    fs::create_dir_all(&chat_dir)
        .await
        .map_err(|e| SandboxError::Internal(format!("Cannot create chat dir: {e}")))?;

    let source_path = validate_component_path(&chat_dir, &req.source_path, ".svelte")?;
    let output_path = validate_component_path(&chat_dir, &req.output_path, ".html")?;
    if source_path == output_path {
        return Err(SandboxError::BadRequest(
            "Component source and output must be different files".into(),
        ));
    }

    let source_metadata = fs::metadata(&source_path).await.map_err(|_| {
        SandboxError::NotFound(format!("Component source not found: {}", req.source_path))
    })?;
    if !source_metadata.is_file() {
        return Err(SandboxError::BadRequest(
            "Component source must be a regular file".into(),
        ));
    }
    const MAX_COMPONENT_SOURCE_BYTES: u64 = 1_000_000;
    if source_metadata.len() > MAX_COMPONENT_SOURCE_BYTES {
        return Err(SandboxError::BadRequest(format!(
            "Component source exceeds {MAX_COMPONENT_SOURCE_BYTES} bytes"
        )));
    }

    let result = run_command(
        &state.config,
        &chat_dir,
        &[
            "/usr/local/bin/omni-component-build",
            "--source",
            &req.source_path,
            "--output",
            &req.output_path,
        ],
    )
    .await
    .map_err(SandboxError::Internal)?;
    if result.exit_code != 0 {
        let details = if result.stderr.is_empty() {
            result.stdout
        } else {
            result.stderr
        };
        return Err(SandboxError::BadRequest(format!(
            "Component build failed: {details}"
        )));
    }

    let output_metadata = fs::metadata(&output_path)
        .await
        .map_err(|_| SandboxError::Internal("Component compiler produced no output".into()))?;
    if !output_metadata.is_file() {
        return Err(SandboxError::Internal(
            "Component compiler output is not a file".into(),
        ));
    }
    const MAX_COMPONENT_OUTPUT_BYTES: u64 = 10_000_000;
    if output_metadata.len() > MAX_COMPONENT_OUTPUT_BYTES {
        return Err(SandboxError::BadRequest(format!(
            "Built component exceeds {MAX_COMPONENT_OUTPUT_BYTES} bytes"
        )));
    }

    versioning::commit(
        &state.config,
        &chat_dir,
        &req.chat_id,
        &state.git_locks,
        &versioning::commit_message("build_component", Some(&req.output_path)),
    )
    .await;
    let version = versioning::head_version(&state.config, &chat_dir, &req.output_path).await;

    Ok(Json(BuildComponentResponse {
        path: req.output_path,
        size_bytes: output_metadata.len(),
        content_type: "text/html".into(),
        version,
    }))
}

pub async fn file_stat(
    State(state): State<Arc<AppState>>,
    Json(req): Json<FileStatRequest>,
) -> Result<Json<FileStatResponse>, SandboxError> {
    let chat_dir = get_chat_dir(&state.config.scratch_dir, &req.chat_id)?;

    if !chat_dir.exists() {
        return Ok(Json(FileStatResponse {
            path: req.path,
            size_bytes: 0,
            content_type: String::new(),
            exists: false,
            version: None,
        }));
    }

    let file_path = validate_path(&chat_dir, &req.path)?;

    if !file_path.exists() {
        return Ok(Json(FileStatResponse {
            path: req.path,
            size_bytes: 0,
            content_type: String::new(),
            exists: false,
            version: None,
        }));
    }

    let metadata = fs::metadata(&file_path)
        .await
        .map_err(|e| SandboxError::Internal(format!("Cannot stat file: {e}")))?;

    let content_type = mime_guess::from_path(&file_path)
        .first_or_octet_stream()
        .to_string();

    // present_artifact pins the artifact to the version being presented, so a
    // later edit never changes what an earlier artifact card shows.
    versioning::ensure_repo(&state.config, &chat_dir).await;
    let version = versioning::head_version(&state.config, &chat_dir, &req.path).await;

    Ok(Json(FileStatResponse {
        path: req.path,
        size_bytes: metadata.len(),
        content_type,
        exists: true,
        version,
    }))
}

pub async fn file_versions(
    State(state): State<Arc<AppState>>,
    Json(req): Json<FileVersionsRequest>,
) -> Result<Json<Vec<FileVersionResponse>>, SandboxError> {
    let chat_dir = get_chat_dir(&state.config.scratch_dir, &req.chat_id)?;

    if !chat_dir.exists() {
        return Err(SandboxError::NotFound("Chat directory not found".into()));
    }

    let file_path = validate_path(&chat_dir, &req.path)?;
    if !file_path.exists() {
        return Err(SandboxError::NotFound(format!(
            "File not found: {}",
            req.path
        )));
    }

    let versions = versioning::list_versions(&state.config, &chat_dir, &req.path)
        .await
        .map_err(SandboxError::Internal)?;

    Ok(Json(
        versions
            .into_iter()
            .map(|v| FileVersionResponse {
                sha: v.sha,
                timestamp: v.timestamp,
                message: v.message,
            })
            .collect(),
    ))
}

async fn read_artifact_bytes(
    state: &AppState,
    req: &FileDownloadQuery,
) -> Result<(PathBuf, Vec<u8>), SandboxError> {
    let chat_dir = get_chat_dir(&state.config.scratch_dir, &req.chat_id)?;

    if !chat_dir.exists() {
        return Err(SandboxError::NotFound("Chat directory not found".into()));
    }

    let file_path = validate_path(&chat_dir, &req.path)?;

    let body = if let Some(version) = &req.version {
        versioning::read_version(&state.config, &chat_dir, version, &req.path)
            .await
            .map_err(SandboxError::NotFound)?
    } else {
        if !file_path.exists() {
            return Err(SandboxError::NotFound(format!(
                "File not found: {}",
                req.path
            )));
        }
        read_user_file(&file_path, &req.path).await?
    };
    Ok((file_path, body))
}

pub async fn download_file(
    State(state): State<Arc<AppState>>,
    Query(req): Query<FileDownloadQuery>,
) -> Result<Response, SandboxError> {
    let (file_path, body) = read_artifact_bytes(&state, &req).await?;

    let content_type = mime_guess::from_path(&file_path)
        .first_or_octet_stream()
        .to_string();

    Ok(Response::builder()
        .header(header::CONTENT_TYPE, content_type)
        // Artifact bytes may be read by sandboxed iframe previews (unique
        // origin), so allow cross-origin reads; auth is path-based.
        .header(header::ACCESS_CONTROL_ALLOW_ORIGIN, "*")
        .body(axum::body::Body::from(body))
        .unwrap())
}

const PDF_CONVERSION_TIMEOUT: Duration = Duration::from_secs(90);
const CONVERTIBLE_EXTENSIONS: [&str; 6] = ["docx", "doc", "pptx", "ppt", "xlsx", "xls"];

/// Converts an Office document to PDF with headless LibreOffice so the web UI
/// can show a faithful, paginated preview.
pub async fn preview_pdf(
    State(state): State<Arc<AppState>>,
    Query(req): Query<FileDownloadQuery>,
) -> Result<Response, SandboxError> {
    let extension = Path::new(&req.path)
        .extension()
        .and_then(|ext| ext.to_str())
        .map(str::to_ascii_lowercase)
        .filter(|ext| CONVERTIBLE_EXTENSIONS.contains(&ext.as_str()))
        .ok_or_else(|| SandboxError::BadRequest("File type cannot be converted to PDF".into()))?;

    let (_, body) = read_artifact_bytes(&state, &req).await?;

    let nanos = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map_err(|e| SandboxError::Internal(e.to_string()))?
        .as_nanos();
    // Outside /tmp, which user code can write to. A chat id can't contain a dot, so this can't
    // be a chat's folder.
    let work_dir = state
        .config
        .scratch_dir
        .join(format!(".preview-{}-{nanos}", std::process::id()));
    fs::create_dir_all(&work_dir)
        .await
        .map_err(|e| SandboxError::Internal(format!("Cannot create work dir: {e}")))?;

    let result = convert_to_pdf(&state.config, &work_dir, &extension, &body).await;
    let _ = fs::remove_dir_all(&work_dir).await;
    let pdf = result?;

    Ok(Response::builder()
        .header(header::CONTENT_TYPE, "application/pdf")
        .header(header::ACCESS_CONTROL_ALLOW_ORIGIN, "*")
        .body(axum::body::Body::from(pdf))
        .unwrap())
}

async fn convert_to_pdf(
    config: &SandboxConfig,
    work_dir: &Path,
    extension: &str,
    body: &[u8],
) -> Result<Vec<u8>, SandboxError> {
    let input = work_dir.join(format!("input.{extension}"));
    fs::write(&input, body)
        .await
        .map_err(|e| SandboxError::Internal(format!("Cannot stage file: {e}")))?;

    // A private profile dir lets concurrent conversions run side by side.
    let profile = format!(
        "-env:UserInstallation=file://{}",
        work_dir.join("profile").display()
    );
    let args = [
        "soffice",
        &profile,
        "--headless",
        "--norestore",
        "--convert-to",
        "pdf",
        "--outdir",
        &work_dir.to_string_lossy(),
        &input.to_string_lossy(),
    ];
    let command = sandboxed_command(config, work_dir, &args);
    let child = bounded_output(command, MAX_OUTPUT_SIZE);

    let output = tokio::time::timeout(PDF_CONVERSION_TIMEOUT, child)
        .await
        .map_err(|_| SandboxError::Internal("PDF conversion timed out".into()))?
        .map_err(|e| SandboxError::Internal(format!("Cannot run soffice: {e}")))?;
    if !output.status.success() {
        return Err(SandboxError::Internal(format!(
            "PDF conversion failed: {}",
            String::from_utf8_lossy(&output.stderr)
        )));
    }

    read_user_file(&work_dir.join("input.pdf"), "input.pdf").await
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::path::PathBuf;

    #[test]
    fn test_get_chat_dir_accepts_safe_id() {
        let scratch = PathBuf::from("/scratch");
        let dir = get_chat_dir(&scratch, "abc-123").unwrap();
        assert_eq!(dir, PathBuf::from("/scratch/abc-123"));
    }

    #[test]
    fn test_get_chat_dir_rejects_traversal() {
        let scratch = PathBuf::from("/scratch");
        assert!(get_chat_dir(&scratch, "../etc/passwd").is_err());
        assert!(get_chat_dir(&scratch, "../../").is_err());
    }

    #[test]
    fn test_component_path_requires_fixed_extensions_and_no_traversal() {
        let root = std::env::temp_dir().join(format!("omni-component-test-{}", std::process::id()));
        std::fs::create_dir_all(&root).unwrap();

        assert!(validate_component_path(&root, "../App.svelte", ".svelte").is_err());
        assert!(validate_component_path(&root, "App.ts", ".svelte").is_err());
        assert!(validate_component_path(&root, "components/App.svelte", ".svelte").is_ok());

        std::fs::remove_dir_all(root).unwrap();
    }

    #[test]
    fn test_truncate_output_short() {
        use crate::executor::truncate_output;
        let short = "hello".to_string();
        assert_eq!(truncate_output(&short), "hello");
    }

    #[test]
    fn test_truncate_output_long() {
        use crate::executor::truncate_output;
        let long = "x".repeat(200_000);
        let result = truncate_output(&long);
        assert!(result.len() < 200_000);
        assert!(result.ends_with("... (output truncated)"));
    }
}
