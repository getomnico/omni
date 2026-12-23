//! Native notifications for the workspace page. The page has no IPC, so it asks by opening an
//! `omni-notify:` address, which the window refuses and this turns into a notification.
//! The web Notification API won't do: macOS webviews don't have it, and clicks don't come back.
//! Nor will tauri-plugin-notification: it injects an IPC-calling script into every webview.

use std::collections::HashMap;
use std::sync::Arc;

use notify_rust::{Notification, NotificationResponse};
use tauri::{AppHandle, Manager};
use url::Url;

use crate::shell::Shell;

const SCHEME: &str = "omni-notify";
const CHAT_ID: &str = "chatId";
const MAX_CHAT_ID: usize = 64;
const MAX_TITLE: usize = 120;
const MAX_BODY: usize = 240;

#[derive(Debug, PartialEq, Eq)]
pub struct RunNotification {
    pub chat_id: String,
    pub title: String,
    pub body: String,
}

fn valid_chat_id(id: &str) -> bool {
    !id.is_empty() && id.len() <= MAX_CHAT_ID && id.chars().all(|c| c.is_ascii_alphanumeric())
}

impl RunNotification {
    pub fn is_request(url: &Url) -> bool {
        url.scheme() == SCHEME
    }

    /// None when the address is missing a part or carries an id that isn't a chat id.
    pub fn parse(url: &Url) -> Option<Self> {
        if !Self::is_request(url) {
            return None;
        }
        let mut query: HashMap<_, _> = url.query_pairs().into_owned().collect();
        let chat_id = query.remove(CHAT_ID).filter(|id| valid_chat_id(id))?;
        let title = query.remove("title")?.chars().take(MAX_TITLE).collect();
        let body = query.remove("body")?.chars().take(MAX_BODY).collect();
        Some(Self {
            chat_id,
            title,
            body,
        })
    }

    /// Shows the notification and, on a thread of its own, waits for it to be clicked or closed.
    pub fn show(self, app: &AppHandle) {
        let app = app.clone();
        std::thread::spawn(move || {
            let mut notification = Notification::new();
            notification
                .summary(&self.title)
                .body(&self.body)
                .auto_icon();
            identify(&mut notification, &app);
            let shown = match notification.show() {
                Ok(shown) => shown,
                Err(err) => {
                    tracing::warn!("The notification couldn't be shown: {err}");
                    return;
                }
            };
            let waited = shown.wait_for_response(|response: &NotificationResponse| {
                if matches!(response, NotificationResponse::Default) {
                    open_chat(&app, self.chat_id.clone());
                }
            });
            if let Err(err) = waited {
                tracing::warn!("Clicks on the notification can't be heard: {err}");
            }
        });
    }
}

#[cfg(all(unix, not(target_os = "macos")))]
fn identify(notification: &mut Notification, _app: &AppHandle) {
    // Linux reports a click on the notification itself only when it offers this action.
    notification.action("default", "Open");
}

#[cfg(target_os = "macos")]
fn identify(_notification: &mut Notification, app: &AppHandle) {
    // An unbundled development build has no identity of its own to post as.
    let identifier = if tauri::is_dev() {
        "com.apple.Terminal"
    } else {
        app.config().identifier.as_str()
    };
    // Fails once it has been set, which is what every notification after the first does.
    let _ = notify_rust::set_application(identifier);
}

#[cfg(windows)]
fn identify(notification: &mut Notification, app: &AppHandle) {
    // Windows only knows the id of an installed app.
    if !tauri::is_dev() {
        notification.app_id(&app.config().identifier);
    }
}

/// A click brings the window to the front and asks the page to open the chat.
fn open_chat(app: &AppHandle, chat_id: String) {
    let handle = app.clone();
    let _ = app.run_on_main_thread(move || {
        if let Some(shell) = handle.try_state::<Arc<Shell>>() {
            shell.open_chat(&chat_id);
        }
    });
}

#[cfg(test)]
mod tests {
    use super::*;

    fn parse(raw: &str) -> Option<RunNotification> {
        RunNotification::parse(&Url::parse(raw).unwrap())
    }

    #[test]
    fn reads_a_request() {
        assert_eq!(
            parse("omni-notify://show?chatId=01ABC&title=Q3+plan&body=Done%20%26%20ready"),
            Some(RunNotification {
                chat_id: "01ABC".into(),
                title: "Q3 plan".into(),
                body: "Done & ready".into(),
            })
        );
    }

    #[test]
    fn refuses_anything_else() {
        assert_eq!(parse("https://show?chatId=01ABC&title=a&body=b"), None);
        assert_eq!(parse("omni-notify://show?chatId=01ABC&title=a"), None);
        assert_eq!(
            parse("omni-notify://show?chatId=%27%29%3B&title=a&body=b"),
            None
        );
    }

    #[test]
    fn keeps_text_short() {
        let long = "a".repeat(1000);
        let request = parse(&format!(
            "omni-notify://show?chatId=1&title={long}&body={long}"
        ))
        .unwrap();
        assert_eq!(request.title.len(), MAX_TITLE);
        assert_eq!(request.body.len(), MAX_BODY);
    }
}
