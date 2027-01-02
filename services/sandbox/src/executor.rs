use std::path::{Path, PathBuf};
use std::process::{Output, Stdio};

use tokio::fs::OpenOptions;
use tokio::io::{AsyncRead, AsyncReadExt, AsyncWriteExt};
use tokio::process::Command;
use tokio::time::{Duration, timeout};

use crate::SandboxConfig;
use crate::models::ExecutionResult;

pub const MAX_OUTPUT_SIZE: usize = 100_000; // 100KB

pub fn truncate_output(output: &str) -> String {
    if output.len() > MAX_OUTPUT_SIZE {
        let mut end = MAX_OUTPUT_SIZE;
        while !output.is_char_boundary(end) {
            end -= 1;
        }
        let mut truncated = output[..end].to_string();
        truncated.push_str("\n... (output truncated)");
        truncated
    } else {
        output.to_string()
    }
}

/// Reads to the end but keeps only the start. Reading on lets the command finish normally.
async fn read_start(stream: Option<impl AsyncRead + Unpin>) -> std::io::Result<Vec<u8>> {
    let mut start = Vec::new();
    if let Some(mut stream) = stream {
        // One byte over the limit tells truncate_output that there was more.
        (&mut stream)
            .take(MAX_OUTPUT_SIZE as u64 + 1)
            .read_to_end(&mut start)
            .await?;
        tokio::io::copy(&mut stream, &mut tokio::io::sink()).await?;
    }
    Ok(start)
}

/// Like `Command::output`, but keeps only the start of each stream. User code decides how much a
/// command prints, and this process is shared by every chat.
pub async fn bounded_output(mut cmd: Command) -> std::io::Result<Output> {
    let mut child = cmd.spawn()?;
    let stdout = read_start(child.stdout.take());
    let stderr = read_start(child.stderr.take());
    let (status, stdout, stderr) = tokio::try_join!(child.wait(), stdout, stderr)?;
    Ok(Output {
        status,
        stdout,
        stderr,
    })
}

/// Writes a file that must not exist yet, so a symlink left there by user code isn't followed.
pub async fn write_new_file(path: &Path, content: &[u8]) -> std::io::Result<()> {
    let mut file = OpenOptions::new()
        .write(true)
        .create_new(true)
        .open(path)
        .await?;
    file.write_all(content).await?;
    file.flush().await
}

/// Holds one folder per chat, emptied when the server starts. A chat id can't contain a dot, so
/// this can't be a chat's folder.
pub fn temp_root(config: &SandboxConfig) -> PathBuf {
    config.scratch_dir.join(".tmp")
}

/// Where a chat's programs keep temporary files. It's outside the chat's folder, which is saved
/// in git after every command.
pub fn chat_temp_dir(config: &SandboxConfig, chat_dir: &Path) -> PathBuf {
    temp_root(config).join(chat_dir.file_name().unwrap_or_default())
}

/// A command that starts through the launcher, so it can only reach `dir` and `temp_dir` and has
/// no network.
/// Everything the server starts on user files goes through here, because those files can make
/// the program run other commands (git hooks, for example).
pub fn sandboxed_command(
    config: &SandboxConfig,
    dir: &Path,
    temp_dir: &Path,
    args: &[&str],
) -> std::io::Result<Command> {
    std::fs::create_dir_all(temp_dir)?;
    let mut cmd = if config.sandbox_enabled {
        let sandbox_exec = config
            .sandbox_exec_path
            .as_deref()
            .unwrap_or("sandbox-exec");
        let mut cmd = Command::new(sandbox_exec);
        cmd.arg(dir).arg(temp_dir).arg("--").args(args);
        cmd
    } else {
        let mut cmd = Command::new(args[0]);
        if args.len() > 1 {
            cmd.args(&args[1..]);
        }
        cmd.current_dir(dir)
            .env_clear()
            .env("PATH", "/usr/local/bin:/usr/bin:/bin")
            .env("HOME", dir)
            .env("TMPDIR", temp_dir)
            .env("PYTHONDONTWRITEBYTECODE", "1");
        cmd
    };
    cmd.stdout(Stdio::piped())
        .stderr(Stdio::piped())
        .kill_on_drop(true);
    Ok(cmd)
}

pub async fn run_command(
    config: &SandboxConfig,
    chat_dir: &Path,
    args: &[&str],
) -> Result<ExecutionResult, String> {
    let cmd = sandboxed_command(config, chat_dir, &chat_temp_dir(config, chat_dir), args)
        .map_err(|e| format!("Cannot prepare the command: {e}"))?;
    let deadline = Duration::from_secs(config.execution_timeout);
    match timeout(deadline, bounded_output(cmd)).await {
        Ok(Ok(output)) => Ok(ExecutionResult {
            stdout: truncate_output(&String::from_utf8_lossy(&output.stdout)),
            stderr: truncate_output(&String::from_utf8_lossy(&output.stderr)),
            exit_code: output.status.code().unwrap_or(1),
        }),
        Ok(Err(e)) => Ok(ExecutionResult {
            stdout: String::new(),
            stderr: format!("Execution error: {e}"),
            exit_code: 1,
        }),
        Err(_) => {
            // Timeout — the child is dropped, which kills it (kill_on_drop)
            Ok(ExecutionResult {
                stdout: String::new(),
                stderr: format!(
                    "Command timed out after {} seconds",
                    config.execution_timeout
                ),
                exit_code: 124,
            })
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[tokio::test]
    async fn read_start_keeps_a_bounded_part_of_a_long_stream() {
        let stream = tokio::io::repeat(b'x').take(500_000_000);
        let start = read_start(Some(stream)).await.unwrap();
        assert_eq!(start.len(), MAX_OUTPUT_SIZE + 1);
        assert!(start.capacity() < 4 * MAX_OUTPUT_SIZE);
    }

    #[test]
    fn truncate_output_does_not_split_a_character() {
        let text = format!("x{}", "é".repeat(MAX_OUTPUT_SIZE));
        let truncated = truncate_output(&text);
        assert!(truncated.ends_with("é\n... (output truncated)"));
    }
}
