//! The only commands pages can invoke, and only the app's own bundled pages. The workspace page
//! has no capability, so Tauri refuses its calls; each command also checks which window and page
//! is asking.

use std::sync::Arc;

use tauri::{State, Webview, WebviewWindow};

use crate::local::commands::ConfirmAnswer;
use crate::local::service::{
    APPROVAL_WINDOW_PREFIX, ApprovalView, FOLDERS_WINDOW, FoldersAction, FoldersState, LocalFiles,
};
use crate::navigation::is_bundled_page;
use crate::shell::{MAIN_WINDOW_PREFIX, Shell, ShellAction};

fn bundled(webview: &Webview, label_ok: impl Fn(&str) -> bool) -> Result<(), String> {
    let on_page = webview.url().is_ok_and(|url| is_bundled_page(&url));
    if on_page && label_ok(webview.label()) {
        Ok(())
    } else {
        Err("Not allowed from this page".into())
    }
}

#[tauri::command]
pub fn shell_action(
    webview: Webview,
    shell: State<'_, Arc<Shell>>,
    action: String,
    server: Option<String>,
) -> Result<(), String> {
    bundled(&webview, |label| label.starts_with(MAIN_WINDOW_PREFIX))?;
    let action = ShellAction::parse(&action, server).ok_or("Unknown action")?;
    shell.handle_action(action);
    Ok(())
}

#[tauri::command]
pub async fn folders_action(
    webview: Webview,
    window: WebviewWindow,
    local: State<'_, Arc<LocalFiles>>,
    request: FoldersAction,
) -> Result<FoldersState, String> {
    bundled(&webview, |label| label == FOLDERS_WINDOW)?;
    local.folders_action(&window, request).await
}

/// Answers when the Local folders window has something new to show.
#[tauri::command]
pub async fn folders_wait(
    webview: Webview,
    local: State<'_, Arc<LocalFiles>>,
    version: u64,
) -> Result<u64, String> {
    bundled(&webview, |label| label == FOLDERS_WINDOW)?;
    Ok(local.folders_wait(version).await)
}

#[tauri::command]
pub fn approval_get(
    webview: Webview,
    local: State<'_, Arc<LocalFiles>>,
) -> Result<ApprovalView, String> {
    bundled(&webview, |label| label.starts_with(APPROVAL_WINDOW_PREFIX))?;
    local
        .approval_view(webview.label())
        .ok_or_else(|| "This question was already answered".into())
}

#[tauri::command]
pub fn approval_answer(
    webview: Webview,
    local: State<'_, Arc<LocalFiles>>,
    run: bool,
    always_allow: bool,
) -> Result<(), String> {
    bundled(&webview, |label| label.starts_with(APPROVAL_WINDOW_PREFIX))?;
    let answer = if run {
        ConfirmAnswer::Run { always_allow }
    } else {
        ConfirmAnswer::Decline
    };
    local.approval_answer(webview.label(), answer);
    Ok(())
}
