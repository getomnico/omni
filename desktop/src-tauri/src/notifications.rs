//! Native notifications for the workspace page. The page has no IPC, so it asks by navigating
//! to an `omni-notify:` address, which the window refuses and this turns into a notification.
//! The web Notification API won't do: macOS webviews don't have it, and clicks don't come back.

use std::collections::HashMap;
use std::sync::Arc;

use tauri::{AppHandle, Manager};
use tauri_plugin_notification::{ActionPerformed, NotificationExt};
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

    pub fn show(self, app: &AppHandle) {
        let shown = app
            .notification()
            .builder()
            .title(self.title)
            .body(self.body)
            .extra(CHAT_ID, self.chat_id)
            .show();
        if let Err(err) = shown {
            tracing::warn!("The notification couldn't be shown: {err}");
        }
    }
}

fn clicked_chat(action: &ActionPerformed) -> Option<&str> {
    action
        .notification()?
        .extra()
        .get(CHAT_ID)?
        .as_str()
        .filter(|id| valid_chat_id(id))
}

/// A click brings the window to the front and asks the page to open the chat.
pub fn listen(app: &AppHandle) -> tauri_plugin_notification::Result<()> {
    let handle = app.clone();
    app.notification().on_action(move |action| {
        let Some(chat_id) = clicked_chat(action) else {
            return;
        };
        let chat_id = chat_id.to_owned();
        let app = handle.clone();
        let _ = handle.run_on_main_thread(move || {
            if let Some(shell) = app.try_state::<Arc<Shell>>() {
                shell.open_chat(&chat_id);
            }
        });
    })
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
