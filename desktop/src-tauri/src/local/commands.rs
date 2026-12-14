//! Runs a command in a shared folder after the user's own answer on this device.

use std::collections::HashMap;
use std::future::Future;

use tokio_util::sync::CancellationToken;

use super::command_policy::{always_allow_refusal, matching_prefix, suggest_prefix};
use super::command_runner::{CommandEnd, describe_run, run_command};
use super::paths::{Grant, ToolError, ToolOrIo, real_root};
use super::protocol::{
    CommandDecision, DecisionKind, ToolCall, ToolRequest, ToolResult, cap_content,
};

/// What the user is asked about a command no stored prefix covers.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct ConfirmRequest {
    pub request_id: String,
    pub command: String,
    pub folder_label: String,
    /// The prefix "Always allow" would store, or None when it can't be offered.
    pub offered_prefix: Option<String>,
    /// Why "Always allow" isn't offered, when it isn't.
    pub no_prefix_reason: Option<&'static str>,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum ConfirmAnswer {
    Decline,
    Run { always_allow: bool },
}

pub trait CommandHost: Send + Sync {
    fn grant(&self, root_id: &str) -> Option<Grant>;
    /// The app's own question to the user. `stop` fires when the workspace stops waiting, so the
    /// question can be taken away.
    fn confirm(
        &self,
        request: ConfirmRequest,
        stop: CancellationToken,
    ) -> impl Future<Output = ConfirmAnswer> + Send;
    fn allow_prefix(&self, root_id: &str, prefix: &str);
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum CommandOutcome {
    AllowedByPrefix,
    Confirmed,
    Declined,
    Refused,
}

#[derive(Debug, Clone)]
pub struct CommandResult {
    pub result: ToolResult,
    pub outcome: CommandOutcome,
    pub exit_code: Option<i32>,
}

/// The time now as the workspace expects it: RFC 3339 in UTC with milliseconds.
pub fn now_iso() -> String {
    let format = time::macros::format_description!(
        "[year]-[month]-[day]T[hour]:[minute]:[second].[subsecond digits:3]Z"
    );
    time::OffsetDateTime::now_utc()
        .format(&format)
        .expect("a formattable time")
}

fn refused(
    id: &str,
    error: impl Into<String>,
    outcome: CommandOutcome,
    decision: Option<CommandDecision>,
) -> CommandResult {
    CommandResult {
        result: ToolResult::failure(id, error, decision),
        outcome,
        exit_code: None,
    }
}

fn decision(kind: DecisionKind, prefix: Option<String>) -> CommandDecision {
    CommandDecision {
        decision: kind,
        prefix,
        decided_at: now_iso(),
        exit_code: None,
    }
}

/// Runs a command in a shared folder. A command no "always allow" prefix covers needs the user's
/// answer on this device, whatever the workspace says, so a compromised workspace can't run one
/// silently.
pub async fn execute_command<H: CommandHost>(
    request: &ToolRequest,
    host: &H,
    stop: &CancellationToken,
    env: &HashMap<String, String>,
) -> CommandResult {
    let id = request.id.as_str();
    let ToolCall::RunCommand {
        command,
        timeout_seconds,
    } = &request.call
    else {
        return refused(id, "Not a command", CommandOutcome::Refused, None);
    };
    let Some(grant) = host.grant(&request.root_id) else {
        return refused(
            id,
            "That folder is no longer shared from this device",
            CommandOutcome::Refused,
            None,
        );
    };
    if grant.read_only {
        return refused(
            id,
            format!(
                "{} is shared read-only, so commands can't run in it",
                grant.label
            ),
            CommandOutcome::Refused,
            None,
        );
    }
    if !grant.allow_commands {
        return refused(
            id,
            format!(
                "Commands are turned off for {}. The user can turn them on in the desktop app under File → Local folders.",
                grant.label
            ),
            CommandOutcome::Refused,
            None,
        );
    }

    let (outcome, decided) = match matching_prefix(command, &grant.command_prefixes) {
        Some(prefix) => (
            CommandOutcome::AllowedByPrefix,
            decision(DecisionKind::AllowedByPrefix, Some(prefix.into())),
        ),
        None => {
            let offered_prefix = suggest_prefix(command);
            let ask = ConfirmRequest {
                request_id: request.id.clone(),
                command: command.clone(),
                folder_label: grant.label.clone(),
                no_prefix_reason: if offered_prefix.is_none() {
                    always_allow_refusal(command)
                } else {
                    None
                },
                offered_prefix: offered_prefix.clone(),
            };
            let answer = tokio::select! {
                answer = host.confirm(ask, stop.clone()) => Some(answer),
                () = stop.cancelled() => None,
            };
            // Stopped before the user answered: nobody decided, so there's nothing to record.
            let Some(answer) = answer.filter(|_| !stop.is_cancelled()) else {
                return refused(
                    id,
                    "Stopped before the command ran",
                    CommandOutcome::Declined,
                    None,
                );
            };
            match answer {
                ConfirmAnswer::Decline => {
                    return refused(
                        id,
                        "The user chose not to run this command",
                        CommandOutcome::Declined,
                        Some(decision(DecisionKind::Declined, None)),
                    );
                }
                ConfirmAnswer::Run { always_allow } => {
                    if always_allow && let Some(prefix) = &offered_prefix {
                        host.allow_prefix(&grant.root_id, prefix);
                    }
                    (
                        CommandOutcome::Confirmed,
                        decision(DecisionKind::Approved, None),
                    )
                }
            }
        }
    };

    // The folder may have been removed or changed while the user was deciding.
    let cwd = match host.grant(&request.root_id) {
        None => Err(ToolOrIo::Tool(ToolError::new(
            "That folder is no longer shared from this device",
        ))),
        Some(grant) if !grant.allow_commands => Err(ToolOrIo::Tool(ToolError(format!(
            "Commands were turned off for {}",
            grant.label
        )))),
        Some(grant) => real_root(&grant),
    };
    let cwd = match cwd {
        Ok(cwd) => cwd,
        Err(ToolOrIo::Tool(ToolError(message))) => {
            return refused(id, message, CommandOutcome::Refused, Some(decided));
        }
        Err(ToolOrIo::Io(_)) => {
            return refused(
                id,
                "The folder couldn't be opened",
                CommandOutcome::Refused,
                Some(decided),
            );
        }
    };

    let run = run_command(command, &cwd, *timeout_seconds, stop, env).await;
    let exit_code = match run.end {
        CommandEnd::Exited(code) => Some(code),
        _ => None,
    };
    let content = cap_content(describe_run(&run, *timeout_seconds));
    CommandResult {
        result: ToolResult::success(
            id,
            content,
            Some(CommandDecision {
                exit_code,
                ..decided
            }),
        ),
        outcome,
        exit_code,
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::local::command_runner::tests::{quick_env, temp_dir};
    use crate::local::protocol::parse_tool_request;
    use serde_json::json;
    use std::path::PathBuf;
    use std::sync::Mutex;

    struct Harness {
        dir: PathBuf,
        grant: Mutex<Grant>,
        answer: ConfirmAnswer,
        asked: Mutex<Vec<ConfirmRequest>>,
        allowed: Mutex<Vec<String>>,
    }

    impl Drop for Harness {
        fn drop(&mut self) {
            let _ = std::fs::remove_dir_all(&self.dir);
        }
    }

    impl CommandHost for Harness {
        fn grant(&self, root_id: &str) -> Option<Grant> {
            let grant = self.grant.lock().unwrap();
            (grant.root_id == root_id).then(|| grant.clone())
        }

        async fn confirm(
            &self,
            request: ConfirmRequest,
            _stop: CancellationToken,
        ) -> ConfirmAnswer {
            self.asked.lock().unwrap().push(request);
            self.answer
        }

        fn allow_prefix(&self, _root_id: &str, prefix: &str) {
            self.allowed.lock().unwrap().push(prefix.into());
            self.grant
                .lock()
                .unwrap()
                .command_prefixes
                .push(prefix.into());
        }
    }

    fn harness(change: impl FnOnce(&mut Grant)) -> Harness {
        let dir = temp_dir();
        std::fs::write(dir.join("file.txt"), "hello\n").unwrap();
        let mut grant = Grant {
            root_id: "r1".into(),
            path: dir.clone(),
            label: "project".into(),
            read_only: false,
            allow_env_files: false,
            allow_commands: true,
            command_prefixes: vec![],
        };
        change(&mut grant);
        Harness {
            dir,
            grant: Mutex::new(grant),
            answer: ConfirmAnswer::Run {
                always_allow: false,
            },
            asked: Mutex::new(vec![]),
            allowed: Mutex::new(vec![]),
        }
    }

    async fn run(h: &Harness, command: &str, stop: &CancellationToken) -> CommandResult {
        let request = parse_tool_request(&json!({
            "id": "q1", "chat_id": "c1", "root_id": "r1", "approval_id": "a1", "tool": "local_run_command",
            "input": { "command": command, "timeout_seconds": 10 }
        }))
        .unwrap();
        execute_command(&request, h, stop, &quick_env()).await
    }

    #[cfg(unix)]
    #[tokio::test]
    async fn asks_on_the_device_then_runs_and_reports_the_exit_code() {
        let h = harness(|_| {});
        let CommandResult {
            result,
            outcome,
            exit_code,
        } = run(&h, "cat file.txt; exit 1", &CancellationToken::new()).await;
        assert_eq!(outcome, CommandOutcome::Confirmed);
        assert_eq!(exit_code, Some(1));
        assert!(result.ok);
        let decision = result.command.unwrap();
        assert_eq!(decision.decision, DecisionKind::Approved);
        assert_eq!(decision.exit_code, Some(1));
        assert!(
            time::OffsetDateTime::parse(
                &decision.decided_at,
                &time::format_description::well_known::Rfc3339
            )
            .is_ok()
        );
        assert!(
            result
                .content
                .unwrap()
                .starts_with("hello\n\n[Exit code 1, after ")
        );
        let asked = h.asked.lock().unwrap();
        assert_eq!(asked.len(), 1);
        assert_eq!(asked[0].command, "cat file.txt; exit 1");
        assert_eq!(asked[0].folder_label, "project");
        assert_eq!(asked[0].offered_prefix, None);
        assert_eq!(
            asked[0].no_prefix_reason,
            Some("it uses pipes, redirects, several commands or shell expansions")
        );
    }

    #[cfg(unix)]
    #[tokio::test]
    async fn always_allow_stores_the_prefix_and_later_matching_commands_run_without_asking() {
        let mut h = harness(|_| {});
        h.answer = ConfirmAnswer::Run { always_allow: true };
        let first = run(&h, "echo hi --first", &CancellationToken::new()).await;
        assert_eq!(first.outcome, CommandOutcome::Confirmed);
        assert_eq!(*h.allowed.lock().unwrap(), ["echo hi"]);
        let second = run(&h, "echo hi again", &CancellationToken::new()).await;
        assert_eq!(second.outcome, CommandOutcome::AllowedByPrefix);
        let decision = second.result.command.unwrap();
        assert_eq!(decision.decision, DecisionKind::AllowedByPrefix);
        assert_eq!(decision.prefix.as_deref(), Some("echo hi"));
        assert_eq!(decision.exit_code, Some(0));
        assert!(second.result.content.unwrap().starts_with("hi again\n"));
        assert_eq!(h.asked.lock().unwrap().len(), 1);
        // A chained command never rides on an allowed prefix.
        run(&h, "echo hi; echo bye", &CancellationToken::new()).await;
        assert_eq!(h.asked.lock().unwrap().len(), 2);
    }

    #[tokio::test]
    async fn a_declined_command_does_not_run() {
        let mut h = harness(|_| {});
        h.answer = ConfirmAnswer::Decline;
        let CommandResult {
            result, outcome, ..
        } = run(&h, "touch made.txt", &CancellationToken::new()).await;
        assert_eq!(outcome, CommandOutcome::Declined);
        assert!(result.error.unwrap().contains("chose not to run"));
        let decision = result.command.unwrap();
        assert_eq!(decision.decision, DecisionKind::Declined);
        assert_eq!(decision.exit_code, None);
        assert!(!h.dir.join("made.txt").exists());
    }

    #[tokio::test]
    async fn refuses_when_commands_are_off_or_the_folder_is_read_only_without_asking() {
        for change in [
            |g: &mut Grant| g.allow_commands = false,
            |g: &mut Grant| g.read_only = true,
        ] {
            let h = harness(change);
            let CommandResult {
                result, outcome, ..
            } = run(&h, "git status", &CancellationToken::new()).await;
            assert_eq!(outcome, CommandOutcome::Refused);
            assert!(!result.ok);
            assert_eq!(result.command, None);
            assert!(h.asked.lock().unwrap().is_empty());
        }
    }

    #[tokio::test]
    async fn a_cancel_while_the_question_is_up_means_the_command_never_runs() {
        let h = harness(|_| {});
        let stop = CancellationToken::new();
        stop.cancel();
        let CommandResult { result, .. } = run(&h, "touch made.txt", &stop).await;
        assert!(!result.ok);
        assert!(!h.dir.join("made.txt").exists());
    }

    #[cfg(unix)]
    #[tokio::test]
    async fn runs_git_status_in_a_repository() {
        let h = harness(|_| {});
        std::process::Command::new("git")
            .args(["init", "-q"])
            .current_dir(&h.dir)
            .status()
            .unwrap();
        let content = run(&h, "git status --short", &CancellationToken::new())
            .await
            .result
            .content
            .unwrap();
        assert!(content.contains("?? file.txt"));
        assert!(content.contains("[Exit code 0, after "));
    }
}
