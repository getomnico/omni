//! The app menu. Signing in adds Local folders and Sign out; a downloaded update adds its item.

use std::sync::{Arc, Mutex};

use tauri::menu::{Menu, MenuEvent, MenuItem, PredefinedMenuItem, Submenu};
use tauri::{AppHandle, Manager, Runtime, WebviewWindow, Wry};

use crate::local::service::LocalFiles;
use crate::shell::{MAIN_WINDOW_PREFIX, Shell, ShellAction};
use crate::updater::{UpdateState, Updater};

const LOCAL_FOLDERS: &str = "local-folders";
const SIGN_OUT: &str = "sign-out";
const RESTART_TO_UPDATE: &str = "restart-to-update";
const RELEASE_PAGE: &str = "release-page";
const RELOAD: &str = "reload";
const ZOOM_IN: &str = "zoom-in";
const ZOOM_OUT: &str = "zoom-out";
const ZOOM_RESET: &str = "zoom-reset";
const DEVTOOLS: &str = "devtools";
const QUIT: &str = "quit";

const ZOOM_STEP: f64 = 0.1;

pub fn build(app: &AppHandle, signed_in: bool, update: &UpdateState) -> tauri::Result<Menu<Wry>> {
    let item = |id: &str, label: &str, accelerator: Option<&str>| {
        MenuItem::with_id(app, id, label, true, accelerator)
    };
    let separator = || PredefinedMenuItem::separator(app);

    let file = Submenu::new(app, "File", true)?;
    match update {
        UpdateState::Ready { .. } => file.append_items(&[
            &item(RESTART_TO_UPDATE, "Restart to update", None)?,
            &separator()?,
        ])?,
        UpdateState::Manual { version, .. } => file.append_items(&[
            &item(
                RELEASE_PAGE,
                &format!("New version available ({version})"),
                None,
            )?,
            &separator()?,
        ])?,
        UpdateState::None => {}
    }
    if signed_in {
        file.append_items(&[
            &item(LOCAL_FOLDERS, "Local folders…", None)?,
            &item(SIGN_OUT, "Sign out", None)?,
            &separator()?,
        ])?;
    }
    if cfg!(target_os = "macos") {
        file.append(&PredefinedMenuItem::close_window(app, None)?)?;
    } else {
        // muda's built-in Quit item does nothing on Linux.
        file.append(&item(QUIT, "Quit", Some("CmdOrCtrl+Q"))?)?;
    }

    let edit = Submenu::with_items(
        app,
        "Edit",
        true,
        &[
            &PredefinedMenuItem::undo(app, None)?,
            &PredefinedMenuItem::redo(app, None)?,
            &separator()?,
            &PredefinedMenuItem::cut(app, None)?,
            &PredefinedMenuItem::copy(app, None)?,
            &PredefinedMenuItem::paste(app, None)?,
            &PredefinedMenuItem::select_all(app, None)?,
        ],
    )?;

    let view = Submenu::with_items(
        app,
        "View",
        true,
        &[
            &item(RELOAD, "Reload", Some("CmdOrCtrl+R"))?,
            &separator()?,
            &item(ZOOM_RESET, "Actual size", Some("CmdOrCtrl+0"))?,
            &item(ZOOM_IN, "Zoom in", Some("CmdOrCtrl+="))?,
            &item(ZOOM_OUT, "Zoom out", Some("CmdOrCtrl+-"))?,
            &separator()?,
            &PredefinedMenuItem::fullscreen(app, None)?,
        ],
    )?;
    if cfg!(debug_assertions) {
        view.append(&item(DEVTOOLS, "Developer tools", Some("CmdOrCtrl+Alt+I"))?)?;
    }

    let window = Submenu::with_items(
        app,
        "Window",
        true,
        &[
            &PredefinedMenuItem::minimize(app, None)?,
            &PredefinedMenuItem::maximize(app, None)?,
        ],
    )?;

    let menu = Menu::new(app)?;
    if cfg!(target_os = "macos") {
        let name = app.package_info().name.clone();
        menu.append(&Submenu::with_items(
            app,
            &name,
            true,
            &[
                &PredefinedMenuItem::about(app, None, None)?,
                &separator()?,
                &PredefinedMenuItem::services(app, None)?,
                &separator()?,
                &PredefinedMenuItem::hide(app, None)?,
                &PredefinedMenuItem::hide_others(app, None)?,
                &PredefinedMenuItem::show_all(app, None)?,
                &separator()?,
                &PredefinedMenuItem::quit(app, None)?,
            ],
        )?)?;
    }
    menu.append_items(&[&file, &edit, &view, &window])?;
    Ok(menu)
}

/// Rebuilds the menu from the current sign-in and update state.
pub fn refresh(app: &AppHandle) {
    let signed_in = app
        .try_state::<Arc<Shell>>()
        .is_some_and(|shell| shell.signed_in());
    let update = app
        .try_state::<Arc<Updater>>()
        .map_or(UpdateState::None, |u| u.state());
    match build(app, signed_in, &update) {
        Ok(menu) => {
            if let Err(err) = app.set_menu(menu) {
                tracing::warn!("The menu couldn't be set: {err}");
            }
            for window in app.webview_windows().into_values() {
                remove_from_secondary(&window);
            }
        }
        Err(err) => tracing::warn!("The menu couldn't be built: {err}"),
    }
}

/// The webview can set its zoom but not report it, so the menu keeps it.
static ZOOM: Mutex<f64> = Mutex::new(1.0);

fn zoom(app: &AppHandle, change: impl Fn(f64) -> f64) {
    let Some(window) = app.try_state::<Arc<Shell>>().and_then(|s| s.main_window()) else {
        return;
    };
    let mut zoom = ZOOM.lock().expect("zoom lock");
    *zoom = (change(*zoom) * 10.0).round().clamp(5.0, 30.0) / 10.0;
    if let Err(err) = window.set_zoom(*zoom) {
        tracing::warn!("The zoom couldn't be changed: {err}");
    }
}

pub fn on_event(app: &AppHandle, event: MenuEvent) {
    match event.id().as_ref() {
        LOCAL_FOLDERS => {
            if let Some(local) = app.try_state::<Arc<LocalFiles>>()
                && let Err(err) = local.open_folders_window()
            {
                tracing::warn!("The Local folders window couldn't be opened: {err}");
            }
        }
        SIGN_OUT => {
            if let Some(shell) = app.try_state::<Arc<Shell>>() {
                shell.handle_action(ShellAction::SignOut);
            }
        }
        RESTART_TO_UPDATE => {
            if let Some(updater) = app.try_state::<Arc<Updater>>() {
                updater.restart_to_update();
            }
        }
        RELEASE_PAGE => {
            if let Some(updater) = app.try_state::<Arc<Updater>>() {
                updater.open_release_page();
            }
        }
        RELOAD => {
            if let Some(window) = app.try_state::<Arc<Shell>>().and_then(|s| s.main_window()) {
                let _ = window.reload();
            }
        }
        ZOOM_IN => zoom(app, |z| z + ZOOM_STEP),
        ZOOM_OUT => zoom(app, |z| z - ZOOM_STEP),
        ZOOM_RESET => zoom(app, |_| 1.0),
        QUIT => app.exit(0),
        DEVTOOLS => {
            #[cfg(debug_assertions)]
            if let Some(window) = app.try_state::<Arc<Shell>>().and_then(|s| s.main_window()) {
                window.open_devtools();
            }
        }
        _ => {}
    }
}

/// Linux and Windows put the app menu on every window, and each rebuild puts it back. Only the
/// workspace windows should show it, not the folders or approval windows.
pub fn remove_from_secondary<R: Runtime>(window: &WebviewWindow<R>) {
    if cfg!(target_os = "macos") || window.label().starts_with(MAIN_WINDOW_PREFIX) {
        return;
    }
    if let Err(err) = window.remove_menu() {
        tracing::warn!(
            "The menu couldn't be removed from {}: {err}",
            window.label()
        );
    }
}
