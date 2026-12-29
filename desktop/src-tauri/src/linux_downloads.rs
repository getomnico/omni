//! Downloads on Linux, handled once on WebKitGTK's shared web context.
//!
//! Tauri's per-window download hook can't be used here. Every window's hook stays connected to
//! the shared context after the window closes, the oldest one runs first, and a closed window's
//! hook cancels the download. The app replaces its window when it signs in, so every download
//! after that was cancelled.

use std::cell::Cell;
use std::path::PathBuf;
use std::rc::Rc;
use std::sync::atomic::{AtomicBool, Ordering};

use tauri::WebviewWindow;
use url::Url;
use webkit2gtk::{DownloadExt, WebContextExt, WebViewExt};

use crate::shell::unique_download_path;

static INSTALLED: AtomicBool = AtomicBool::new(false);

/// Saves downloads to the Downloads folder, without overwriting, and shows each one in the file
/// manager when it's done. Only the first call does anything.
pub fn install(window: &WebviewWindow, downloads: Option<PathBuf>) {
    if INSTALLED.load(Ordering::SeqCst) {
        return;
    }
    // Set on the main thread once the hook is connected, so a window closed before its closure ran doesn't count.
    let result = window.with_webview(move |webview| {
        if INSTALLED.load(Ordering::SeqCst) {
            return;
        }
        let Some(context) = webview.inner().context() else {
            tracing::warn!("The window has no web context, so downloads won't be saved");
            return;
        };
        INSTALLED.store(true, Ordering::SeqCst);
        context.connect_download_started(move |_, download| {
            let downloads = downloads.clone();
            download.connect_decide_destination(move |download, suggested| {
                let Some(dir) = downloads.as_ref() else {
                    tracing::warn!("There's no Downloads folder, so a download was refused");
                    download.cancel();
                    return true;
                };
                let path = unique_download_path(dir, suggested);
                download.set_destination(&path.to_string_lossy());
                true
            });
            let failed = Rc::new(Cell::new(false));
            download.connect_failed({
                let failed = failed.clone();
                move |_, error| {
                    tracing::warn!("A download failed: {error}");
                    failed.set(true);
                }
            });
            download.connect_finished(move |download| {
                if failed.get() {
                    return;
                }
                if let Some(destination) = download.destination() {
                    // Older WebKitGTK reports a file URI rather than a path.
                    let path = Url::parse(destination.as_str())
                        .ok()
                        .and_then(|url| url.to_file_path().ok())
                        .unwrap_or_else(|| PathBuf::from(destination.as_str()));
                    let _ = tauri_plugin_opener::reveal_item_in_dir(path);
                }
            });
        });
    });
    if let Err(err) = result {
        tracing::warn!("Downloads couldn't be set up: {err}");
    }
}
