//! The Omni desktop app: a window onto an Omni workspace, on Omni Cloud or the user's own server,
//! plus local folders and commands the workspace can use through the device channel.

mod account;
mod cloud;
mod ipc;
#[cfg(target_os = "linux")]
mod linux_downloads;
pub mod local;
mod menu;
mod navigation;
mod notifications;
mod shell;
mod theme;
mod updater;
mod window_state;

use std::collections::HashMap;
use std::sync::Arc;

use omni_desktop_net::bridge::{Bridge, client_builder};
use omni_desktop_net::resolver::Resolver;
use tauri::{Manager, RunEvent};

use crate::cloud::{CloudApi, CloudConfig};
use crate::local::service::LocalFiles;
use crate::shell::{Mode, Shell, manual_workspace};
use crate::theme::ThemeStore;
use crate::updater::{UpdateState, Updater};

/// WebKitGTK's DMA-BUF renderer shows a blank window on many GPU and driver setups.
#[cfg(target_os = "linux")]
fn linux_workarounds() {
    if std::env::var_os("WEBKIT_DISABLE_DMABUF_RENDERER").is_none() {
        // SAFETY: called first thing in main, before any other thread starts.
        unsafe { std::env::set_var("WEBKIT_DISABLE_DMABUF_RENDERER", "1") };
    }
}

fn mode(env: &HashMap<String, String>, settings: &std::path::Path, api: CloudApi) -> Mode {
    let config_error = |message| Mode::ConfigError {
        message,
        settings_path: settings.to_path_buf(),
    };
    let server = match manual_workspace(env, settings) {
        Ok(server) => server,
        Err(message) => return config_error(message),
    };
    if !cfg!(feature = "cloud") {
        return Mode::Ready {
            cloud: None,
            api,
            server,
        };
    }
    match CloudConfig::from_env(env) {
        Ok(cloud) => Mode::Ready {
            cloud: Some(cloud),
            api,
            server,
        },
        Err(message) => config_error(message),
    }
}

fn setup(app: &mut tauri::App) -> Result<(), Box<dyn std::error::Error>> {
    let handle = app.handle().clone();
    let dir = app.path().app_data_dir()?;
    std::fs::create_dir_all(&dir)?;

    let resolver = Arc::new(Resolver::from_system());
    let bridge = tauri::async_runtime::block_on(Bridge::start(resolver))?;
    let client = client_builder(&bridge).build()?;
    let no_redirects = client_builder(&bridge)
        .redirect(reqwest::redirect::Policy::none())
        .build()?;
    let proxy = bridge.proxy();
    app.manage(Arc::new(bridge));

    let env: HashMap<String, String> = std::env::vars().collect();
    let mode = mode(
        &env,
        &dir.join("settings.json"),
        CloudApi::new(client.clone(), no_redirects),
    );

    let theme = ThemeStore::new(&dir);
    app.manage(theme);

    let local = LocalFiles::new(handle.clone(), dir.clone())?;
    app.manage(local.clone());
    let shell = Shell::new(
        handle.clone(),
        dir,
        mode,
        local,
        client.clone(),
        Box::new(menu::refresh),
    );
    app.manage(shell.clone());
    let updater = Updater::new(handle.clone(), proxy, client, Box::new(menu::refresh));
    app.manage(updater.clone());

    menu::refresh(&handle);
    shell.open_main_window();
    updater.start();
    #[cfg(unix)]
    quit_on_signal(handle);
    Ok(())
}

/// Quits the usual way when the system asks the app to stop, as on logout, so commands it runs
/// are ended too.
#[cfg(unix)]
fn quit_on_signal(app: tauri::AppHandle) {
    use tokio::signal::unix::{SignalKind, signal};
    tauri::async_runtime::spawn(async move {
        let (Ok(mut terminate), Ok(mut interrupt), Ok(mut hangup)) = (
            signal(SignalKind::terminate()),
            signal(SignalKind::interrupt()),
            signal(SignalKind::hangup()),
        ) else {
            tracing::warn!("The app can't listen for stop signals");
            return;
        };
        tokio::select! {
            _ = terminate.recv() => {}
            _ = interrupt.recv() => {}
            _ = hangup.recv() => {}
        }
        app.exit(0);
    });
}

pub fn run() {
    #[cfg(target_os = "linux")]
    linux_workarounds();
    tracing_subscriber::fmt()
        .with_env_filter(
            tracing_subscriber::EnvFilter::try_from_default_env().unwrap_or_else(|_| "info".into()),
        )
        .init();

    let app = tauri::Builder::default()
        // First, so a second launch hands over before anything else starts.
        .plugin(tauri_plugin_single_instance::init(|app, _args, _cwd| {
            if let Some(shell) = app.try_state::<Arc<Shell>>() {
                shell.focus_main_window();
            }
        }))
        .plugin(tauri_plugin_updater::Builder::new().build())
        .invoke_handler(tauri::generate_handler![
            ipc::shell_action,
            ipc::folders_action,
            ipc::folders_wait,
            ipc::approval_get,
            ipc::approval_answer,
        ])
        .menu(|app| menu::build(app, false, &UpdateState::None))
        .on_menu_event(menu::on_event)
        .setup(setup)
        .build(tauri::generate_context!())
        .expect("the app failed to start");

    app.run(|app, event| match event {
        // macOS keeps the app running with no windows; clicking the dock icon brings one back.
        #[cfg(target_os = "macos")]
        RunEvent::ExitRequested {
            code: None, api, ..
        } => api.prevent_exit(),
        #[cfg(target_os = "macos")]
        RunEvent::Reopen {
            has_visible_windows: false,
            ..
        } => {
            if let Some(shell) = app.try_state::<Arc<Shell>>() {
                shell.open_main_window();
            }
        }
        RunEvent::Exit => {
            if let Some(local) = app.try_state::<Arc<LocalFiles>>() {
                local.shutdown();
            }
            // A downloaded update installs on quit, as well as on "Restart to update".
            if let Some(updater) = app.try_state::<Arc<Updater>>() {
                updater.install();
            }
        }
        _ => {}
    });
}
