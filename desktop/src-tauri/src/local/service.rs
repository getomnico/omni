//! Shared folders, the tool log, the device channel, the approval windows and the Local folders
//! window. Tool requests only arrive over the channel; the workspace page has no way to call in.

use std::collections::HashMap;
use std::path::PathBuf;
use std::sync::atomic::{AtomicU64, Ordering};
use std::sync::{Arc, Mutex};
use std::time::Duration;

use rfd::MessageLevel;
use serde::{Deserialize, Serialize};
use tauri::{AppHandle, Manager, WebviewUrl, WebviewWindow, WebviewWindowBuilder, WindowEvent};
use tokio::sync::{oneshot, watch};
use tokio_util::sync::CancellationToken;

use super::channel::{ChannelHost, DeviceChannel};
use super::commands::{
    CommandHost, CommandOutcome, ConfirmAnswer, ConfirmRequest, execute_command, now_iso,
};
use super::dialogs;
use super::edit_allowances::EditAllowances;
use super::edits::EditQuestion;
use super::grants::{GrantChange, GrantStore, announce};
use super::log::{ToolLog, ToolLogEntry};
use super::paths::{self, Grant};
use super::protocol::{RootAnnouncement, ToolCall, ToolRequest, ToolResult};
use super::tools;
use crate::theme::window_theme;

/// How long the app's own question about a command or an edit stays up. The workspace waits a
/// little longer.
const CONFIRM_TIMEOUT: Duration = Duration::from_secs(5 * 60);
const LOG_SAVE_INTERVAL: Duration = Duration::from_secs(2);
pub const FOLDERS_WINDOW: &str = "folders";
pub const APPROVAL_WINDOW_PREFIX: &str = "approve-";

const NOTICE_MESSAGE: &str = "Omni can list, search and read files in folders you share. It asks you before it changes a file.\n\n\
Files it reads are sent to your workspace, saved in the chat, and sent to the AI model your workspace uses. Only share folders you're comfortable sending there.\n\n\
Omni never reads .ssh, cloud credentials, browser profiles or .env files, even inside a shared folder.";

fn outcome_note(outcome: CommandOutcome) -> &'static str {
    match outcome {
        CommandOutcome::AllowedByPrefix => "Always allowed",
        CommandOutcome::Confirmed => "Approved in the app",
        CommandOutcome::Declined => "Not run",
        CommandOutcome::Refused => "Refused",
    }
}

/// What the app needs to reach the workspace over the channel.
pub struct ChannelTarget {
    pub origin: String,
    /// Names the server and account whose folders this is; see `account_key`.
    pub account_key: String,
    pub device_token: String,
    pub client: reqwest::Client,
    /// Whether the workspace is asleep, checked without waking it.
    pub is_asleep: Box<dyn Fn() -> futures_util::future::BoxFuture<'static, bool> + Send + Sync>,
    pub on_revoked: Box<dyn Fn() + Send + Sync>,
}

/// A question the app asks the user in an approval window.
enum Question {
    Command(ConfirmRequest),
    Edit(EditQuestion),
}

impl Question {
    fn title(&self) -> &'static str {
        match self {
            Question::Command(_) => "Run a command?",
            Question::Edit(_) => "Change a file?",
        }
    }

    fn window_size(&self) -> (f64, f64) {
        match self {
            Question::Command(_) => (560.0, 440.0),
            Question::Edit(_) => (640.0, 560.0),
        }
    }
}

/// How the user answered a question about an edit.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
enum EditDecision {
    AllowedForChat,
    Approved,
    Declined,
}

fn edit_note(decision: EditDecision) -> &'static str {
    match decision {
        EditDecision::AllowedForChat => "Allowed for this chat",
        EditDecision::Approved => "Approved in the app",
        EditDecision::Declined => "Not made",
    }
}

struct Pending {
    question: Question,
    answer: oneshot::Sender<ConfirmAnswer>,
}

struct Channel {
    origin: String,
    channel: DeviceChannel<LocalFiles>,
}

pub struct LocalFiles {
    app: AppHandle,
    /// The app's data folder; each account's folders are kept under `accounts/` in it.
    dir: PathBuf,
    /// The account whose folders are loaded, by `account_key`.
    account: Mutex<Option<String>>,
    grants: Mutex<GrantStore>,
    edit_allowances: Mutex<EditAllowances>,
    log: Mutex<ToolLog>,
    channel: Mutex<Option<Channel>>,
    /// The target the open channel calls back into; separate so callbacks never wait on `channel`.
    target: Mutex<Option<Arc<ChannelTarget>>>,
    /// Requests still running, so the workspace can stop them.
    running: Mutex<HashMap<String, CancellationToken>>,
    /// Questions about commands and edits, by approval window label.
    approvals: Mutex<HashMap<String, Pending>>,
    next_window: AtomicU64,
    /// Ticks when anything the Local folders window shows changes.
    changes: watch::Sender<u64>,
    env: HashMap<String, String>,
}

/// What the Local folders window shows.
#[derive(Serialize)]
#[serde(rename_all = "camelCase")]
pub struct FoldersState {
    version: u64,
    connected: bool,
    workspace: Option<String>,
    folders: Vec<Grant>,
    log: Vec<ToolLogEntry>,
}

#[derive(Debug, Deserialize)]
#[serde(
    tag = "action",
    rename_all = "kebab-case",
    rename_all_fields = "camelCase"
)]
pub enum FoldersAction {
    State,
    Add,
    Remove {
        root_id: String,
    },
    Reveal {
        root_id: String,
    },
    Set {
        root_id: String,
        read_only: Option<bool>,
        allow_env_files: Option<bool>,
        allow_commands: Option<bool>,
    },
    RemovePrefix {
        root_id: String,
        prefix: String,
    },
}

/// What the approval window shows.
#[derive(Serialize)]
#[serde(
    tag = "kind",
    rename_all = "camelCase",
    rename_all_fields = "camelCase"
)]
pub enum ApprovalView {
    Command {
        command: String,
        folder_label: String,
        offered_prefix: Option<String>,
        no_prefix_reason: Option<&'static str>,
    },
    Edit(EditQuestion),
}

impl LocalFiles {
    pub fn new(app: AppHandle, dir: PathBuf) -> std::io::Result<Arc<LocalFiles>> {
        let grants = GrantStore::signed_out();
        let log = ToolLog::signed_out();
        let mut grant_changes = grants.subscribe();
        let mut log_changes = log.subscribe();
        let local = Arc::new(LocalFiles {
            app,
            dir,
            account: Mutex::new(None),
            grants: Mutex::new(grants),
            edit_allowances: Mutex::new(EditAllowances::default()),
            log: Mutex::new(log),
            channel: Mutex::new(None),
            target: Mutex::new(None),
            running: Mutex::new(HashMap::new()),
            approvals: Mutex::new(HashMap::new()),
            next_window: AtomicU64::new(1),
            changes: watch::Sender::new(0),
            env: std::env::vars().collect(),
        });
        let weak = Arc::downgrade(&local);
        tauri::async_runtime::spawn(async move {
            loop {
                tokio::select! {
                    changed = grant_changes.changed() => {
                        if changed.is_err() { return; }
                        let Some(local) = weak.upgrade() else { return };
                        if let Some(channel) = local.channel.lock().expect("channel lock").as_ref() {
                            channel.channel.roots_changed();
                        }
                        local.notify();
                    }
                    changed = log_changes.changed() => {
                        if changed.is_err() { return; }
                        let Some(local) = weak.upgrade() else { return };
                        local.notify();
                    }
                    () = tokio::time::sleep(LOG_SAVE_INTERVAL) => {
                        let Some(local) = weak.upgrade() else { return };
                        local.flush_log();
                    }
                }
            }
        });
        Ok(local)
    }

    fn notify(&self) {
        self.changes.send_modify(|n| *n += 1);
    }

    pub fn flush_log(&self) {
        if let Err(err) = self.log.lock().expect("log lock").flush() {
            tracing::warn!("The tool log couldn't be saved: {err}");
        }
    }

    /// Stops everything running and saves the log, before the app quits.
    pub fn shutdown(&self) {
        for token in self.running.lock().expect("running lock").values() {
            token.cancel();
        }
        super::command_runner::end_all();
        self.disconnect();
        self.flush_log();
    }

    /// Loads the folders shared by this server and account, so none carry over to another.
    fn use_account(&self, key: Option<&str>) {
        let mut current = self.account.lock().expect("account lock");
        if current.as_deref() == key {
            return;
        }
        for token in self.running.lock().expect("running lock").values() {
            token.cancel();
        }
        *self.edit_allowances.lock().expect("allowances lock") = EditAllowances::default();
        let dir = match key {
            Some(key) => match self.account_dir(key) {
                Ok(dir) => Some(dir),
                Err(err) => {
                    tracing::warn!("The folder list couldn't be opened: {err}");
                    None
                }
            },
            None => None,
        };
        if let Err(err) = self
            .grants
            .lock()
            .expect("grants lock")
            .switch_to(dir.as_ref().map(|d| d.join("folders.json")))
        {
            tracing::warn!("The folder list couldn't be read: {err}");
        }
        if let Err(err) = self
            .log
            .lock()
            .expect("log lock")
            .switch_to(dir.as_ref().map(|d| d.join("tool-log.json")))
        {
            tracing::warn!("The tool log couldn't be saved: {err}");
        }
        *current = key.map(str::to_owned);
    }

    fn account_dir(&self, key: &str) -> std::io::Result<PathBuf> {
        let dir = self.dir.join("accounts").join(key);
        std::fs::create_dir_all(&dir)?;
        // Before folders were kept per account, there was one list for the whole computer
        // user. It goes to the first account that signs in after the update.
        for name in ["folders.json", "tool-log.json"] {
            let legacy = self.dir.join(name);
            let moved = dir.join(name);
            if legacy.exists() && !moved.exists() {
                std::fs::rename(&legacy, &moved)?;
            }
        }
        Ok(dir)
    }

    /// Opens the channel for a signed-in device, or nudges the open one to reconnect now.
    pub fn connect(self: &Arc<Self>, target: ChannelTarget) {
        self.use_account(Some(&target.account_key));
        {
            let channel = self.channel.lock().expect("channel lock");
            if let Some(open) = channel.as_ref()
                && open.origin == target.origin
            {
                open.channel.nudge();
                return;
            }
        }
        self.disconnect();
        let target = Arc::new(target);
        *self.target.lock().expect("target lock") = Some(target.clone());
        let channel = DeviceChannel::start(
            &target.origin,
            &target.device_token,
            target.client.clone(),
            self.clone(),
        );
        *self.channel.lock().expect("channel lock") = Some(Channel {
            origin: target.origin.clone(),
            channel,
        });
        self.notify();
    }

    /// After signing out: closes the channel and puts the account's folders away.
    pub fn sign_out(&self) {
        self.disconnect();
        self.use_account(None);
    }

    pub fn disconnect(&self) {
        let old = self.channel.lock().expect("channel lock").take();
        *self.target.lock().expect("target lock") = None;
        if let Some(old) = old {
            old.channel.stop();
        }
        self.notify();
    }

    pub fn grant(&self, root_id: &str) -> Option<Grant> {
        self.grants.lock().expect("grants lock").get(root_id)
    }

    fn label_of(&self, root_id: &str) -> String {
        self.grant(root_id)
            .map_or_else(|| "(not shared)".into(), |g| g.label)
    }

    fn record(
        &self,
        request: &ToolRequest,
        folder: String,
        result: &ToolResult,
        note: Option<String>,
    ) {
        let bytes = result
            .content
            .as_deref()
            .or(result.error.as_deref())
            .map_or(0, str::len);
        self.log.lock().expect("log lock").add(ToolLogEntry {
            time: now_iso(),
            tool: request.call.name(),
            folder,
            path: request.call.subject().to_owned(),
            ok: result.ok,
            result_bytes: bytes as u64,
            note,
        });
    }

    fn main_window(&self) -> Option<WebviewWindow> {
        self.app
            .webview_windows()
            .into_iter()
            .find(|(label, _)| label.starts_with("main-"))
            .map(|(_, w)| w)
    }

    fn focus(window: &WebviewWindow) {
        if window.is_minimized().unwrap_or(false) {
            let _ = window.unminimize();
        }
        let _ = window.show();
        let _ = window.set_focus();
    }

    /// Explains what sharing means the first time, then shows the folder picker.
    pub async fn pick_folder_with(
        &self,
        parent: Option<&WebviewWindow>,
    ) -> Option<RootAnnouncement> {
        if !self.grants.lock().expect("grants lock").notice_shown() {
            let shared = dialogs::confirm(
                &self.app,
                parent,
                MessageLevel::Info,
                "Share a folder with Omni?",
                NOTICE_MESSAGE,
                "Choose folder",
            )
            .await;
            if !shared {
                return None;
            }
            if let Err(err) = self.grants.lock().expect("grants lock").mark_notice_shown() {
                tracing::warn!("The folder list couldn't be saved: {err}");
            }
        }
        let picked = dialogs::pick_folder(&self.app, parent, "Share a folder with Omni").await?;
        let added = self.grants.lock().expect("grants lock").add(&picked);
        match added {
            Ok(grant) => Some(announce(&grant)),
            Err(err) => {
                dialogs::tell(&self.app, parent, "That folder can't be shared", &err.0).await;
                None
            }
        }
    }

    async fn confirm_allow_commands(&self, parent: &WebviewWindow) -> bool {
        dialogs::confirm(
            &self.app,
            Some(parent),
            MessageLevel::Warning,
            "Let Omni ask to run commands in this folder?",
            "Omni can then ask to run shell commands here, such as tests or git status. Commands run with your access and can change any file you can. You approve each one, unless you choose to always allow it.",
            "Allow commands",
        )
        .await
    }

    pub fn open_folders_window(&self) -> tauri::Result<()> {
        if let Some(window) = self.app.get_webview_window(FOLDERS_WINDOW) {
            Self::focus(&window);
            return Ok(());
        }
        let window = WebviewWindowBuilder::new(
            &self.app,
            FOLDERS_WINDOW,
            WebviewUrl::App("folders.html".into()),
        )
        .title("Local folders")
        .theme(window_theme(&self.app))
        .inner_size(720.0, 640.0)
        .min_inner_size(520.0, 420.0)
        .disable_drag_drop_handler()
        .on_navigation(crate::navigation::is_bundled_page)
        .on_new_window(|_, _| tauri::webview::NewWindowResponse::Deny)
        .build()?;
        crate::menu::remove_from_secondary(&window);
        Ok(())
    }

    pub fn folders_state(&self) -> FoldersState {
        let (connected, workspace) = match self.channel.lock().expect("channel lock").as_ref() {
            Some(open) => (
                open.channel.is_connected(),
                url::Url::parse(&open.origin)
                    .ok()
                    .and_then(|u| u.host_str().map(str::to_owned)),
            ),
            None => (false, None),
        };
        FoldersState {
            version: *self.changes.borrow(),
            connected,
            workspace,
            folders: self.grants.lock().expect("grants lock").list(),
            log: self.log.lock().expect("log lock").list(),
        }
    }

    /// Waits until the Local folders window has something new to show, or a while has passed.
    pub async fn folders_wait(&self, version: u64) -> u64 {
        let mut changes = self.changes.subscribe();
        if *changes.borrow() == version {
            let _ = tokio::time::timeout(Duration::from_secs(30), changes.changed()).await;
        }
        *changes.borrow()
    }

    pub async fn folders_action(
        &self,
        window: &WebviewWindow,
        action: FoldersAction,
    ) -> Result<FoldersState, String> {
        let result = match action {
            FoldersAction::State => Ok(()),
            FoldersAction::Add => {
                self.pick_folder_with(Some(window)).await;
                Ok(())
            }
            FoldersAction::Remove { root_id } => {
                let removed = self.grants.lock().expect("grants lock").remove(&root_id);
                if removed.is_ok() {
                    self.edit_allowances
                        .lock()
                        .expect("edit allowances lock")
                        .forget_root(&root_id);
                }
                removed
            }
            FoldersAction::Set {
                root_id,
                read_only,
                allow_env_files,
                allow_commands,
            } => {
                if allow_commands == Some(true) && !self.confirm_allow_commands(window).await {
                    Ok(())
                } else {
                    let change = GrantChange {
                        read_only,
                        allow_env_files,
                        allow_commands,
                    };
                    self.grants
                        .lock()
                        .expect("grants lock")
                        .update(&root_id, change)
                }
            }
            FoldersAction::RemovePrefix { root_id, prefix } => self
                .grants
                .lock()
                .expect("grants lock")
                .remove_command_prefix(&root_id, &prefix),
            FoldersAction::Reveal { root_id } => {
                if let Some(grant) = self.grant(&root_id)
                    && let Err(err) = tauri_plugin_opener::open_path(&grant.path, None::<&str>)
                {
                    tracing::warn!("The folder couldn't be shown: {err}");
                }
                Ok(())
            }
        };
        result.map_err(|err| err.0)?;
        Ok(self.folders_state())
    }

    pub fn approval_view(&self, label: &str) -> Option<ApprovalView> {
        let approvals = self.approvals.lock().expect("approvals lock");
        let pending = approvals.get(label)?;
        Some(match &pending.question {
            Question::Command(request) => ApprovalView::Command {
                command: request.command.clone(),
                folder_label: request.folder_label.clone(),
                offered_prefix: request.offered_prefix.clone(),
                no_prefix_reason: request.no_prefix_reason,
            },
            Question::Edit(question) => ApprovalView::Edit(question.clone()),
        })
    }

    pub fn approval_answer(&self, label: &str, answer: ConfirmAnswer) {
        if let Some(pending) = self.approvals.lock().expect("approvals lock").remove(label) {
            let _ = pending.answer.send(answer);
        }
        if let Some(window) = self.app.get_webview_window(label) {
            let _ = window.close();
        }
    }

    fn open_approval_window(
        &self,
        label: &str,
        title: &str,
        (width, height): (f64, f64),
    ) -> tauri::Result<WebviewWindow> {
        let window =
            WebviewWindowBuilder::new(&self.app, label, WebviewUrl::App("approve.html".into()))
                .title(title)
                .theme(window_theme(&self.app))
                .inner_size(width, height)
                .min_inner_size(420.0, 320.0)
                .always_on_top(true)
                .center()
                .focused(true)
                .disable_drag_drop_handler()
                .on_navigation(crate::navigation::is_bundled_page)
                .on_new_window(|_, _| tauri::webview::NewWindowResponse::Deny)
                .build()?;
        crate::menu::remove_from_secondary(&window);
        if let Some(main) = self.main_window() {
            let _ = main.request_user_attention(Some(tauri::UserAttentionType::Informational));
        }
        Ok(window)
    }

    async fn handle_command(self: &Arc<Self>, request: ToolRequest) -> ToolResult {
        let folder = self.label_of(&request.root_id);
        let stop = CancellationToken::new();
        self.running
            .lock()
            .expect("running lock")
            .insert(request.id.clone(), stop.clone());
        let run = execute_command(&request, self.as_ref(), &stop, &self.env).await;
        self.running
            .lock()
            .expect("running lock")
            .remove(&request.id);
        let ended = if stop.is_cancelled() {
            Some("stopped".to_owned())
        } else {
            run.exit_code.map(|code| format!("exit code {code}"))
        };
        let note = [Some(outcome_note(run.outcome).to_owned()), ended]
            .into_iter()
            .flatten()
            .collect::<Vec<_>>()
            .join(", ");
        self.record(&request, folder, &run.result, Some(note));
        run.result
    }

    /// Asks the user about a change to a file, unless they allowed edits for this chat. Nothing
    /// the workspace sends can answer for them.
    async fn decide_edit(&self, request: &ToolRequest, grant: &Grant) -> EditDecision {
        let allowed = self
            .edit_allowances
            .lock()
            .expect("edit allowances lock")
            .allows(&request.chat_id, &request.root_id);
        if allowed {
            return EditDecision::AllowedForChat;
        }
        // Only for the wording: the write itself resolves the path again when it runs.
        let replaces = match &request.call {
            ToolCall::WriteFile { path, .. } => {
                matches!(paths::resolve_for_write(grant, path), Ok((_, true)))
            }
            _ => false,
        };
        let Some(question) = EditQuestion::for_call(&request.call, &grant.label, replaces) else {
            return EditDecision::Declined;
        };
        let stop = CancellationToken::new();
        self.running
            .lock()
            .expect("running lock")
            .insert(request.id.clone(), stop.clone());
        let answer = self.ask(Question::Edit(question), stop.clone()).await;
        self.running
            .lock()
            .expect("running lock")
            .remove(&request.id);
        // The workspace stopped waiting while the user decided: it already told the model the
        // edit didn't happen, so it mustn't happen now.
        if stop.is_cancelled() {
            return EditDecision::Declined;
        }
        match answer {
            ConfirmAnswer::Decline => EditDecision::Declined,
            ConfirmAnswer::Run {
                always_allow: false,
            } => EditDecision::Approved,
            ConfirmAnswer::Run { always_allow: true } => {
                self.edit_allowances
                    .lock()
                    .expect("edit allowances lock")
                    .allow(&request.chat_id, &request.root_id);
                EditDecision::AllowedForChat
            }
        }
    }

    async fn handle_file_tool(self: &Arc<Self>, request: ToolRequest) -> ToolResult {
        let folder = self.label_of(&request.root_id);
        // A missing or read-only folder is refused by the tool itself, without asking.
        let writable = self
            .grant(&request.root_id)
            .filter(|grant| !grant.read_only);
        let decision = match (&writable, request.call.is_write()) {
            (Some(grant), true) => Some(self.decide_edit(&request, grant).await),
            _ => None,
        };
        if decision == Some(EditDecision::Declined) {
            let result =
                ToolResult::failure(&request.id, "The user chose not to make this change", None);
            self.record(
                &request,
                folder,
                &result,
                Some(edit_note(EditDecision::Declined).into()),
            );
            return result;
        }
        let edit_approved = decision.is_some();
        let local = self.clone();
        let req = request.clone();
        let result = tauri::async_runtime::spawn_blocking(move || {
            tools::execute(&req, &|id: &str| local.grant(id), edit_approved)
        })
        .await
        .unwrap_or_else(|_| ToolResult::failure(&request.id, "The file operation failed", None));
        self.record(
            &request,
            folder,
            &result,
            decision.map(|d| edit_note(d).to_owned()),
        );
        result
    }

    /// Asks in a window of the app's own. Closing it, a stop from the workspace or no answer in
    /// time all count as no.
    async fn ask(&self, question: Question, stop: CancellationToken) -> ConfirmAnswer {
        let label = format!(
            "{APPROVAL_WINDOW_PREFIX}{}",
            self.next_window.fetch_add(1, Ordering::SeqCst)
        );
        let (answer, answered) = oneshot::channel();
        let (title, size) = (question.title(), question.window_size());
        // The window asks for its question as soon as it loads, so it's stored first.
        self.approvals
            .lock()
            .expect("approvals lock")
            .insert(label.clone(), Pending { question, answer });
        let window = match self.open_approval_window(&label, title, size) {
            Ok(window) => window,
            Err(err) => {
                tracing::warn!("The approval window couldn't be opened: {err}");
                self.approvals
                    .lock()
                    .expect("approvals lock")
                    .remove(&label);
                return ConfirmAnswer::Decline;
            }
        };
        // Closing the window without answering counts as no.
        let closed_label = label.clone();
        let app = self.app.clone();
        window.on_window_event(move |event| {
            if matches!(event, WindowEvent::Destroyed)
                && let Some(local) = app.try_state::<Arc<LocalFiles>>()
                && let Some(pending) = local
                    .approvals
                    .lock()
                    .expect("approvals lock")
                    .remove(&closed_label)
            {
                let _ = pending.answer.send(ConfirmAnswer::Decline);
            }
        });
        // The caller drops this future when the workspace stops the request, so the window is
        // taken away on drop rather than after the select.
        let _open = OpenApproval {
            local: self,
            label,
            window,
        };
        tokio::select! {
            answer = answered => answer.unwrap_or(ConfirmAnswer::Decline),
            () = stop.cancelled() => ConfirmAnswer::Decline,
            () = tokio::time::sleep(CONFIRM_TIMEOUT) => ConfirmAnswer::Decline,
        }
    }
}

/// An approval window that's still up. Dropping it forgets the question and closes the window.
struct OpenApproval<'a> {
    local: &'a LocalFiles,
    label: String,
    window: WebviewWindow,
}

impl Drop for OpenApproval<'_> {
    fn drop(&mut self) {
        self.local
            .approvals
            .lock()
            .expect("approvals lock")
            .remove(&self.label);
        let _ = self.window.destroy();
    }
}

impl CommandHost for LocalFiles {
    fn grant(&self, root_id: &str) -> Option<Grant> {
        LocalFiles::grant(self, root_id)
    }

    /// Asks in a window of the app's own, with the full command and the folder.
    async fn confirm(&self, request: ConfirmRequest, stop: CancellationToken) -> ConfirmAnswer {
        self.ask(Question::Command(request), stop).await
    }

    fn allow_prefix(&self, root_id: &str, prefix: &str) {
        if let Err(err) = self
            .grants
            .lock()
            .expect("grants lock")
            .add_command_prefix(root_id, prefix)
        {
            tracing::warn!("The command couldn't be always allowed: {}", err.0);
        }
    }
}

impl ChannelHost for LocalFiles {
    fn roots(&self) -> Vec<RootAnnouncement> {
        self.grants.lock().expect("grants lock").announcement()
    }

    async fn handle(&self, request: ToolRequest) -> ToolResult {
        let Some(local) = self
            .app
            .try_state::<Arc<LocalFiles>>()
            .map(|s| s.inner().clone())
        else {
            return ToolResult::failure(&request.id, "The app is shutting down", None);
        };
        match request.call {
            ToolCall::RunCommand { .. } => local.handle_command(request).await,
            _ => local.handle_file_tool(request).await,
        }
    }

    fn cancel(&self, request_id: &str) {
        if let Some(token) = self.running.lock().expect("running lock").get(request_id) {
            token.cancel();
        }
    }

    async fn pick_folder(&self, request_id: String) -> ToolResult {
        let parent = self.main_window();
        if let Some(parent) = &parent {
            Self::focus(parent);
        }
        let picked = self.pick_folder_with(parent.as_ref()).await;
        let content = serde_json::to_string(&picked).expect("a serializable folder");
        ToolResult::success(&request_id, content, None)
    }

    async fn is_asleep(&self) -> anyhow::Result<bool> {
        let target = self.target.lock().expect("target lock").clone();
        match target {
            Some(target) => Ok((target.is_asleep)().await),
            None => Ok(true),
        }
    }

    fn on_revoked(&self) {
        let target = self.target.lock().expect("target lock").clone();
        self.disconnect();
        if let Some(target) = target {
            (target.on_revoked)();
        }
    }

    fn on_connected_change(&self, _connected: bool) {
        self.notify();
    }
}
