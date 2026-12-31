//! Native dialogs. rfd's dialogs have to be created on the main thread, where Tauri runs the
//! GTK loop, and are then driven from a thread of their own, as tauri-plugin-dialog does.

use std::future::Future;
use std::path::PathBuf;

use rfd::{AsyncFileDialog, AsyncMessageDialog, MessageButtons, MessageDialogResult, MessageLevel};
use tauri::{AppHandle, Manager, WebviewWindow};
use tokio::sync::oneshot;

async fn on_main_thread<T, F>(
    app: &AppHandle,
    build: impl FnOnce() -> F + Send + 'static,
) -> Option<T>
where
    T: Send + 'static,
    F: Future<Output = T> + Send + 'static,
{
    let (send, receive) = oneshot::channel();
    let scheduled = app.run_on_main_thread(move || {
        let dialog = build();
        std::thread::spawn(move || {
            let _ = send.send(tauri::async_runtime::block_on(dialog));
        });
    });
    if let Err(err) = scheduled {
        tracing::warn!("The dialog couldn't be shown: {err}");
        return None;
    }
    receive.await.ok()
}

/// Asks a yes-or-no question with the given label on the yes button. True only for yes.
pub async fn confirm(
    app: &AppHandle,
    parent: Option<&WebviewWindow>,
    level: MessageLevel,
    title: &str,
    detail: &str,
    yes: &str,
) -> bool {
    let (title, detail, yes_label) = (title.to_owned(), detail.to_owned(), yes.to_owned());
    let parent = parent.cloned();
    let label = yes_label.clone();
    let answer = on_main_thread(app, move || {
        let mut dialog = AsyncMessageDialog::new()
            .set_level(level)
            .set_title(title)
            .set_description(detail)
            .set_buttons(MessageButtons::OkCancelCustom(label, "Cancel".into()));
        if let Some(parent) = &parent {
            dialog = dialog.set_parent(parent);
        }
        dialog.show()
    })
    .await;
    // GTK reports the custom yes button as plain Ok; the other backends report its label.
    match answer {
        Some(MessageDialogResult::Ok | MessageDialogResult::Yes) => true,
        Some(MessageDialogResult::Custom(chosen)) => chosen == yes_label,
        _ => false,
    }
}

pub async fn tell(app: &AppHandle, parent: Option<&WebviewWindow>, title: &str, detail: &str) {
    let (title, detail) = (title.to_owned(), detail.to_owned());
    let parent = parent.cloned();
    on_main_thread(app, move || {
        let mut dialog = AsyncMessageDialog::new()
            .set_level(MessageLevel::Warning)
            .set_title(title)
            .set_description(detail)
            .set_buttons(MessageButtons::Ok);
        if let Some(parent) = &parent {
            dialog = dialog.set_parent(parent);
        }
        dialog.show()
    })
    .await;
}

pub async fn pick_folder(
    app: &AppHandle,
    parent: Option<&WebviewWindow>,
    title: &str,
) -> Option<PathBuf> {
    let title = title.to_owned();
    let parent = parent.cloned();
    let home = app.path().home_dir().ok();
    on_main_thread(app, move || {
        let mut dialog = AsyncFileDialog::new()
            .set_title(title)
            .set_can_create_directories(true);
        // GTK otherwise opens on Recent, where a folder picker can't pick and a typed path is ignored.
        if let Some(home) = home {
            dialog = dialog.set_directory(home);
        }
        if let Some(parent) = &parent {
            dialog = dialog.set_parent(parent);
        }
        dialog.pick_folder()
    })
    .await
    .flatten()
    .map(|handle| handle.path().to_path_buf())
}
