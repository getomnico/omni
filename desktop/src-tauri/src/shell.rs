//! The main window and the flows behind it: sign in through the browser, wake and open the
//! workspace with the device token, renew its session, and sign out.

use std::collections::HashMap;
use std::path::PathBuf;
use std::sync::atomic::{AtomicBool, AtomicU64, Ordering};
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};

use tauri::utils::config::BackgroundThrottlingPolicy;
#[cfg(not(target_os = "linux"))]
use tauri::webview::DownloadEvent;
use tauri::webview::{
    Cookie, NewWindowResponse, PageLoadEvent, PermissionKind, PermissionResponse,
};
use tauri::{AppHandle, Manager, WebviewUrl, WebviewWindow, WebviewWindowBuilder, WindowEvent};
use url::Url;

use crate::account::{Account, AccountError, AccountStore};
use crate::cloud::{
    AuthorizeParams, CloudApi, CloudConfig, CloudError, ExpectedIssuer, Loopback, MIN_OMNI_VERSION,
    ServerSupport, SignInResult, WorkspaceState, authorize_url, create_pkce, create_state,
    desktop_platform, parse_server_address,
};
use crate::local::service::{ChannelTarget, LocalFiles};
use crate::navigation::{
    is_allowed_external, is_bundled_page, open_in_browser, same_origin, workspace_may_load,
};
use crate::notifications::RunNotification;
use crate::theme::{self, ThemeChoice, ThemeStore};
use crate::window_state::{DEFAULT_HEIGHT, DEFAULT_WIDTH, WindowStateStore};

const SIGN_IN_TIMEOUT: Duration = Duration::from_secs(5 * 60);
const WAKE_POLL: Duration = Duration::from_secs(3);
/// A workspace that sends us back to its login page this soon after we renewed the session there is left alone.
const SESSION_RETRY: Duration = Duration::from_secs(60);
pub const MAIN_WINDOW_PREFIX: &str = "main-";
const SIGNED_OUT_NOTICE: &str = "This device was signed out. Sign in again.";
const PAGE_REQUEST_SCHEME: &str = "omni-shell";

/// What the workspace page asks of the app, through the bridge, by opening an `omni-shell:`
/// address that the window refuses.
#[derive(Debug, PartialEq, Eq)]
enum PageRequest {
    SignOut,
    Theme(ThemeChoice),
    LocalFolders,
}

impl PageRequest {
    fn is_request(url: &Url) -> bool {
        url.scheme() == PAGE_REQUEST_SCHEME
    }

    fn parse(url: &Url) -> Option<PageRequest> {
        if !Self::is_request(url) {
            return None;
        }
        let query: Vec<(String, String)> = url.query_pairs().into_owned().collect();
        match (url.host_str(), query.as_slice()) {
            (Some("sign-out"), []) => Some(PageRequest::SignOut),
            (Some("local-folders"), []) => Some(PageRequest::LocalFolders),
            (Some("theme"), [(key, value)]) if key == "preference" => {
                ThemeChoice::parse(value).map(PageRequest::Theme)
            }
            _ => None,
        }
    }
}

const BRIDGE_SCRIPT: &str = include_str!("workspace_bridge.js");

/// How the app finds its workspace.
pub enum Mode {
    /// Signs in through the browser, to Omni Cloud or to a server the user names, and gets a
    /// device token either way.
    Ready {
        /// None in a build without the cloud feature: the app then signs in only by address.
        cloud: Option<CloudConfig>,
        api: CloudApi,
        /// The server address from OMNI_WORKSPACE_URL or settings.json, offered on the sign-in page.
        server: Option<Url>,
    },
    /// The address set by hand, or OMNI_CLOUD_URL, isn't usable.
    ConfigError {
        message: String,
        settings_path: PathBuf,
    },
}

#[derive(Debug, Clone, PartialEq, Eq)]
enum SignInTarget {
    Cloud,
    /// A server's origin, checked by parse_server_address.
    Server(Url),
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum ShellAction {
    SignInCloud,
    /// The address as the user typed it.
    SignInServer(String),
    CancelSignIn,
    SignOut,
    Retry,
}

impl ShellAction {
    pub fn parse(raw: &str, server: Option<String>) -> Option<ShellAction> {
        match (raw, server) {
            ("sign-in", None) => Some(ShellAction::SignInCloud),
            ("sign-in-server", Some(server)) => Some(ShellAction::SignInServer(server)),
            ("cancel-sign-in", None) => Some(ShellAction::CancelSignIn),
            ("sign-out", None) => Some(ShellAction::SignOut),
            ("retry", None) => Some(ShellAction::Retry),
            _ => None,
        }
    }
}

struct MainWindow {
    label: String,
    /// The workspace it shows, or None for a window of the app's own pages.
    origin: Option<String>,
    /// Set just before the app itself loads one of its pages, which the workspace can't do.
    pages_allowed: Arc<AtomicBool>,
}

#[derive(Default)]
struct State {
    account: Option<Account>,
    window: Option<MainWindow>,
    /// Ends a sign-in still waiting for the browser.
    pending_sign_in: Option<tokio::sync::oneshot::Sender<()>>,
    last_renewed: Option<Instant>,
    /// Filled in on the sign-in page, so the user doesn't type it again.
    server_address: Option<String>,
}

pub struct Shell {
    app: AppHandle,
    pub mode: Mode,
    accounts: AccountStore,
    window_state: WindowStateStore,
    state: Mutex<State>,
    /// Bumped by every sign-in, connect and sign-out, so a slower earlier one stops when it notices.
    generation: AtomicU64,
    next_window: AtomicU64,
    local: Arc<LocalFiles>,
    /// For the workspace and Omni Cloud, through the proxy bridge.
    client: reqwest::Client,
    /// Called when the menu should change, such as after signing in.
    pub on_menu_change: Box<dyn Fn(&AppHandle) + Send + Sync>,
}

#[derive(serde::Deserialize)]
#[serde(rename_all = "camelCase")]
struct SettingsFile {
    workspace_url: Option<String>,
}

/// The server to sign in to, set by hand. The env var wins over the settings file so a developer
/// can point one run elsewhere.
pub fn manual_workspace(
    env: &HashMap<String, String>,
    settings: &std::path::Path,
) -> Result<Option<Url>, String> {
    if let Some(raw) = env.get("OMNI_WORKSPACE_URL").filter(|v| !v.is_empty()) {
        return parse_server_address(raw)
            .map(Some)
            .map_err(|err| format!("OMNI_WORKSPACE_URL: {err}"));
    }
    let raw = match std::fs::read(settings) {
        Ok(raw) => raw,
        Err(err) if err.kind() == std::io::ErrorKind::NotFound => return Ok(None),
        Err(err) => return Err(format!("{} couldn't be read: {err}", settings.display())),
    };
    let parsed: SettingsFile = serde_json::from_slice(&raw)
        .map_err(|err| format!("{} must contain a JSON object: {err}", settings.display()))?;
    parsed
        .workspace_url
        .map(|raw| parse_server_address(&raw))
        .transpose()
        .map_err(|err| format!("workspaceUrl in {}: {err}", settings.display()))
}

fn bundled_url(page: &str, query: &[(&str, &str)]) -> Url {
    let base = if cfg!(windows) {
        "http://tauri.localhost/"
    } else {
        "tauri://localhost/"
    };
    let mut url = Url::parse(base)
        .and_then(|b| b.join(page))
        .expect("a valid page URL");
    if !query.is_empty() {
        url.query_pairs_mut().extend_pairs(query);
    }
    url
}

fn login_redirect(url: &Url, origin: &str) -> Option<String> {
    if !same_origin(url, origin) || url.path() != "/login" {
        return None;
    }
    let to = url
        .query_pairs()
        .find(|(k, _)| k == "redirect_to")
        .map(|(_, v)| v.into_owned());
    Some(match to {
        Some(to) if to.starts_with('/') && !to.starts_with("//") => to,
        _ => "/".into(),
    })
}

fn js_string(value: &str) -> String {
    serde_json::to_string(value).expect("a serializable string")
}

/// A path in the Downloads folder that doesn't exist yet: "report.pdf", then "report (2).pdf".
pub(crate) fn unique_download_path(dir: &std::path::Path, name: &str) -> PathBuf {
    let name = std::path::Path::new(name)
        .file_name()
        .map_or_else(|| "download".into(), |n| n.to_string_lossy().into_owned());
    let (stem, ext) = match name.rsplit_once('.') {
        Some((stem, ext)) if !stem.is_empty() => (stem.to_owned(), format!(".{ext}")),
        _ => (name.clone(), String::new()),
    };
    let mut candidate = dir.join(&name);
    let mut n = 2;
    while candidate.exists() {
        candidate = dir.join(format!("{stem} ({n}){ext}"));
        n += 1;
    }
    candidate
}

#[derive(Default)]
struct StatusPage<'a> {
    title: &'a str,
    message: Option<&'a str>,
    spinner: bool,
    retry: bool,
    /// Retries every so often, and as soon as the computer is back online.
    auto_retry: bool,
    sign_out: bool,
}

fn untrusted_certificate_message(host: &str) -> String {
    format!(
        "{host} uses a security certificate this computer doesn't trust, so Omni won't connect to it. If the server uses its own certificate, add it to this computer's trusted certificates, or ask your admin."
    )
}

impl Shell {
    pub fn new(
        app: AppHandle,
        dir: PathBuf,
        mode: Mode,
        local: Arc<LocalFiles>,
        client: reqwest::Client,
        on_menu_change: Box<dyn Fn(&AppHandle) + Send + Sync>,
    ) -> Arc<Shell> {
        let accounts = AccountStore::new(&dir);
        let (account, server_address) = match &mode {
            Mode::Ready { server, .. } => {
                let server = server.as_ref().map(|u| u.origin().ascii_serialization());
                let account = accounts.load();
                let address = server.or_else(|| {
                    account
                        .as_ref()
                        .filter(|a| a.slug.is_none())
                        .map(|a| a.origin.clone())
                });
                (account, address)
            }
            Mode::ConfigError { .. } => (None, None),
        };
        Arc::new(Shell {
            app,
            mode,
            accounts,
            window_state: WindowStateStore::new(&dir),
            state: Mutex::new(State {
                account,
                server_address,
                ..Default::default()
            }),
            generation: AtomicU64::new(0),
            next_window: AtomicU64::new(1),
            local,
            client,
            on_menu_change,
        })
    }

    fn state(&self) -> std::sync::MutexGuard<'_, State> {
        self.state.lock().expect("shell state lock")
    }

    pub fn signed_in(&self) -> bool {
        self.state().account.is_some()
    }

    fn bump(&self) -> u64 {
        self.generation.fetch_add(1, Ordering::SeqCst) + 1
    }

    fn current(&self, generation: u64) -> bool {
        self.generation.load(Ordering::SeqCst) == generation
    }

    fn menu_changed(&self) {
        (self.on_menu_change)(&self.app);
    }

    pub fn main_window(&self) -> Option<WebviewWindow> {
        let label = self.state().window.as_ref().map(|w| w.label.clone())?;
        self.app.get_webview_window(&label)
    }

    pub fn focus_main_window(&self) {
        if let Some(window) = self.main_window() {
            if window.is_minimized().unwrap_or(false) {
                let _ = window.unminimize();
            }
            let _ = window.show();
            let _ = window.set_focus();
        }
    }

    /// The page listens for this and opens the chat without reloading.
    pub fn open_chat(&self, chat_id: &str) {
        self.focus_main_window();
        if let Some(window) = self.main_window() {
            let detail = serde_json::json!({ "chatId": chat_id });
            let _ = window.eval(format!(
                "window.dispatchEvent(new CustomEvent('omni-desktop:open-chat', {{ detail: {detail} }}))"
            ));
        }
    }

    /// Opens the window for the first time, or again on macOS after the last one was closed.
    pub fn open_main_window(self: &Arc<Self>) {
        match &self.mode {
            Mode::ConfigError {
                message,
                settings_path,
            } => {
                let path = settings_path.display().to_string();
                self.show_page("setup.html", &[("settingsPath", &path), ("error", message)]);
            }
            Mode::Ready { .. } => {
                let account = self.state().account.clone();
                match account {
                    Some(account) => {
                        let shell = self.clone();
                        tauri::async_runtime::spawn(async move { shell.connect(account).await });
                    }
                    None => self.show_sign_in(&[]),
                }
            }
        }
    }

    /// The window for a workspace, or for the app's own pages when origin is None. Replaces the
    /// old one when that changes, so the new page gets its own script and navigation rules.
    fn window_for(
        self: &Arc<Self>,
        origin: Option<String>,
        device_id: Option<&str>,
    ) -> Option<WebviewWindow> {
        {
            let state = self.state();
            if let Some(current) = state.window.as_ref()
                && current.origin == origin
                && let Some(window) = self.app.get_webview_window(&current.label)
            {
                return Some(window);
            }
        }
        let label = format!(
            "{MAIN_WINDOW_PREFIX}{}",
            self.next_window.fetch_add(1, Ordering::SeqCst)
        );
        let pages_allowed = Arc::new(AtomicBool::new(true));
        let window =
            match self.build_window(&label, origin.clone(), device_id, pages_allowed.clone()) {
                Ok(window) => window,
                Err(err) => {
                    tracing::error!("The window couldn't be opened: {err}");
                    return None;
                }
            };
        let old = self.state().window.replace(MainWindow {
            label,
            origin,
            pages_allowed,
        });
        if let Some(old) = old.and_then(|old| self.app.get_webview_window(&old.label)) {
            self.window_state.save(&old);
            let _ = old.destroy();
        }
        Some(window)
    }

    fn build_window(
        self: &Arc<Self>,
        label: &str,
        origin: Option<String>,
        device_id: Option<&str>,
        pages_allowed: Arc<AtomicBool>,
    ) -> tauri::Result<WebviewWindow> {
        let mut builder =
            WebviewWindowBuilder::new(&self.app, label, WebviewUrl::App("status.html".into()))
                .title("Omni")
                .inner_size(DEFAULT_WIDTH, DEFAULT_HEIGHT)
                .min_inner_size(480.0, 400.0)
                .visible(false)
                .disable_drag_drop_handler()
                // A hidden window must keep hearing that a run finished (macOS suspends it).
                .background_throttling(BackgroundThrottlingPolicy::Disabled)
                .theme(theme::window_theme(&self.app))
                .enable_clipboard_access();

        if let Some(origin) = origin.clone() {
            let script = BRIDGE_SCRIPT
                .replace("__OMNI_ORIGIN__", &js_string(&origin))
                .replace(
                    "__OMNI_DEVICE_ID__",
                    &device_id.map_or_else(|| "null".into(), js_string),
                )
                .replace(
                    "__OMNI_VERSION__",
                    &js_string(&self.app.package_info().version.to_string()),
                )
                .replace("__OMNI_PLATFORM__", &js_string(std::env::consts::OS));
            builder = builder.initialization_script(script);
        }

        let nav_origin = origin.clone();
        let nav_pages = pages_allowed.clone();
        let nav_app = self.app.clone();
        let nav_shell = Arc::downgrade(self);
        builder = builder.on_navigation(move |url| {
            if PageRequest::is_request(url) {
                if nav_origin.is_some()
                    && let Some(shell) = nav_shell.upgrade()
                {
                    shell.handle_page_request(url);
                }
                return false;
            }
            if RunNotification::is_request(url) {
                if nav_origin.is_some()
                    && let Some(notification) = RunNotification::parse(url)
                {
                    notification.show(&nav_app);
                }
                return false;
            }
            if is_bundled_page(url) {
                // Once per page the app loads itself, so the workspace can't navigate here.
                return nav_origin.is_none() || nav_pages.swap(false, Ordering::SeqCst);
            }
            match &nav_origin {
                Some(origin) => workspace_may_load(url, origin),
                None => false,
            }
        });

        let popup_origin = origin.clone();
        let popup_app = self.app.clone();
        let popup_shell = Arc::downgrade(self);
        builder = builder.on_new_window(move |url, _features| {
            if PageRequest::is_request(&url) {
                if popup_origin.is_some()
                    && let Some(shell) = popup_shell.upgrade()
                {
                    shell.handle_page_request(&url);
                }
                return NewWindowResponse::Deny;
            }
            if RunNotification::is_request(&url) {
                if popup_origin.is_some()
                    && let Some(notification) = RunNotification::parse(&url)
                {
                    notification.show(&popup_app);
                }
                return NewWindowResponse::Deny;
            }
            if is_allowed_external(&url, popup_origin.as_deref()) {
                open_in_browser(&url);
            }
            NewWindowResponse::Deny
        });

        // WebKitGTK windows share one web context, and every window's download hook stays on it
        // after the window closes. A closed window's hook cancels each download, so Linux
        // handles downloads once on the context instead (linux_downloads.rs).
        #[cfg(not(target_os = "linux"))]
        {
            let downloads = self.app.path().download_dir().ok();
            builder = builder.on_download(move |_webview, event| match event {
                DownloadEvent::Requested { url, destination } => {
                    let Some(dir) = downloads.as_ref() else {
                        tracing::warn!("There's no Downloads folder, so a download was refused");
                        return false;
                    };
                    let name = destination
                        .file_name()
                        .map(|n| n.to_string_lossy().into_owned())
                        .or_else(|| {
                            url.path_segments()
                                .and_then(|mut s| s.next_back())
                                .map(str::to_owned)
                        })
                        .unwrap_or_else(|| "download".into());
                    *destination = unique_download_path(dir, &name);
                    true
                }
                DownloadEvent::Finished { path, success, .. } => {
                    if success && let Some(path) = path {
                        let _ = tauri_plugin_opener::reveal_item_in_dir(path);
                    }
                    true
                }
                _ => true,
            });
        }

        let permission_origin = origin.clone();
        builder = builder.on_permission_request(move |webview, kind| {
            let on_workspace = permission_origin
                .as_deref()
                .zip(webview.url().ok())
                .is_some_and(|(origin, url)| same_origin(&url, origin));
            match kind {
                PermissionKind::Notifications | PermissionKind::ClipboardRead if on_workspace => {
                    PermissionResponse::Allow
                }
                _ => PermissionResponse::Deny,
            }
        });

        let weak = Arc::downgrade(self);
        let load_origin = origin.clone();
        builder = builder.on_page_load(move |window, payload| {
            let Some(shell) = weak.upgrade() else { return };
            if payload.event() == PageLoadEvent::Finished && !window.is_visible().unwrap_or(true) {
                let _ = window.show();
            }
            let Some(origin) = load_origin.as_deref() else {
                return;
            };
            // The workspace sends a signed-out visitor to its login page. With a device token, open a new session instead.
            // A server redirect reports the address it started from, so the finished load is checked too.
            if let Some(next) = login_redirect(payload.url(), origin) {
                shell.renew_session(next);
            }
        });

        let window = builder.build()?;
        #[cfg(target_os = "linux")]
        crate::linux_downloads::install(&window, self.app.path().download_dir().ok());
        self.window_state.restore(&window);
        let weak = Arc::downgrade(self);
        let saved = window.clone();
        window.on_window_event(move |event| {
            if let (WindowEvent::CloseRequested { .. }, Some(shell)) = (event, weak.upgrade()) {
                shell.window_state.save(&saved);
            }
        });
        Ok(window)
    }

    fn show_page(self: &Arc<Self>, page: &str, query: &[(&str, &str)]) {
        let Some(window) = self.window_for(None, None) else {
            return;
        };
        self.load_page(&window, page, query);
    }

    fn load_page(&self, window: &WebviewWindow, page: &str, query: &[(&str, &str)]) {
        if let Some(current) = self
            .state()
            .window
            .as_ref()
            .filter(|w| w.label == window.label())
        {
            current.pages_allowed.store(true, Ordering::SeqCst);
        }
        let _ = window.navigate(bundled_url(page, query));
    }

    fn show_sign_in(self: &Arc<Self>, query: &[(&str, &str)]) {
        let address = self.state().server_address.clone();
        let mut query = query.to_vec();
        if let Some(address) = address.as_deref() {
            query.push(("server", address));
        }
        if matches!(&self.mode, Mode::Ready { cloud: Some(_), .. }) {
            query.push(("cloud", "1"));
        }
        self.show_page("signin.html", &query);
    }

    fn show_status(self: &Arc<Self>, status: StatusPage<'_>) {
        let mut query = vec![("title", status.title)];
        if let Some(message) = status.message {
            query.push(("message", message));
        }
        for (flag, on) in [
            ("spinner", status.spinner),
            ("retry", status.retry),
            ("autoRetry", status.auto_retry),
            ("signOut", status.sign_out),
        ] {
            if on {
                query.push((flag, "1"));
            }
        }
        self.show_page("status.html", &query);
    }

    fn handle_page_request(self: &Arc<Self>, url: &Url) {
        match PageRequest::parse(url) {
            Some(PageRequest::SignOut) => self.handle_action(ShellAction::SignOut),
            Some(PageRequest::Theme(choice)) => {
                self.app.state::<ThemeStore>().apply(&self.app, choice)
            }
            Some(PageRequest::LocalFolders) => {
                if let Err(err) = self.local.open_folders_window() {
                    tracing::warn!("The Local folders window couldn't be opened: {err}");
                }
            }
            None => tracing::warn!("Ignored an unknown request from the workspace page"),
        }
    }

    pub fn handle_action(self: &Arc<Self>, action: ShellAction) {
        let shell = self.clone();
        match action {
            ShellAction::SignInCloud => {
                tauri::async_runtime::spawn(
                    async move { shell.sign_in(SignInTarget::Cloud).await },
                );
            }
            ShellAction::SignInServer(raw) => {
                self.state().server_address = Some(raw.trim().to_owned());
                match parse_server_address(&raw) {
                    Ok(origin) => {
                        tauri::async_runtime::spawn(async move {
                            shell.sign_in(SignInTarget::Server(origin)).await
                        });
                    }
                    Err(message) => self.show_sign_in(&[("error", &message)]),
                }
            }
            ShellAction::CancelSignIn => {
                if let Some(cancel) = self.state().pending_sign_in.take() {
                    let _ = cancel.send(());
                }
                self.bump();
                self.show_sign_in(&[]);
            }
            ShellAction::SignOut => {
                tauri::async_runtime::spawn(async move { shell.sign_out().await });
            }
            ShellAction::Retry => {
                let account = self.state().account.clone();
                match account {
                    Some(account) => {
                        tauri::async_runtime::spawn(async move { shell.connect(account).await });
                    }
                    None => self.open_main_window(),
                }
            }
        }
    }

    async fn sign_in(self: &Arc<Self>, target: SignInTarget) {
        let Mode::Ready { cloud, api, .. } = &self.mode else {
            return;
        };
        if let Some(cancel) = self.state().pending_sign_in.take() {
            let _ = cancel.send(());
        }
        let generation = self.bump();
        let (endpoint, issuer, waiting) = match &target {
            SignInTarget::Cloud => {
                let Some(cloud) = cloud else {
                    return self.show_sign_in(&[]);
                };
                (
                    cloud.url.join("/desktop").expect("a valid path"),
                    ExpectedIssuer::Cloud {
                        base_domain: cloud.base_domain.clone(),
                    },
                    "cloud",
                )
            }
            SignInTarget::Server(origin) => {
                self.show_sign_in(&[("checking", "1")]);
                let host = origin.origin().ascii_serialization();
                let support = api.server_support(origin).await;
                if !self.current(generation) {
                    return;
                }
                match support {
                    Ok(ServerSupport::Supported) => {}
                    Ok(ServerSupport::TooOld) => {
                        return self.show_sign_in(&[("error", &too_old_message(&host))]);
                    }
                    Ok(ServerSupport::Failed(status)) => {
                        let message = format!(
                            "{host} answered with an error ({status}). Try again later, or ask your admin."
                        );
                        return self.show_sign_in(&[("error", &message)]);
                    }
                    Ok(ServerSupport::NotOmni) => {
                        let message = format!(
                            "{host} isn't an Omni server. Check the address and try again."
                        );
                        return self.show_sign_in(&[("error", &message)]);
                    }
                    Err(err) => {
                        tracing::warn!("The server couldn't be reached: {err}");
                        let message = if err.is_untrusted_certificate() {
                            untrusted_certificate_message(&host)
                        } else {
                            format!(
                                "Omni couldn't reach {host}. Check the address and your connection."
                            )
                        };
                        return self.show_sign_in(&[("error", &message)]);
                    }
                }
                (
                    origin.join("/desktop/authorize").expect("a valid path"),
                    ExpectedIssuer::Server {
                        origin: origin.origin().ascii_serialization(),
                        base_domain: cloud.as_ref().map(|c| c.base_domain.clone()),
                    },
                    "server",
                )
            }
        };
        let pkce = create_pkce();
        let state = create_state();
        let listener = match Loopback::start(state.clone(), issuer).await {
            Ok(listener) => listener,
            Err(err) => {
                tracing::error!("The sign-in listener couldn't start: {err}");
                return self.show_sign_in(&[("error", "Sign-in failed. Try again.")]);
            }
        };
        if !self.current(generation) {
            return;
        }
        let (cancel, cancelled) = tokio::sync::oneshot::channel();
        self.state().pending_sign_in = Some(cancel);
        self.show_sign_in(&[("waiting", waiting)]);
        let device_name = hostname::get()
            .ok()
            .and_then(|h| h.into_string().ok())
            .unwrap_or_else(|| "Omni desktop".into());
        let url = authorize_url(
            &endpoint,
            &AuthorizeParams {
                redirect_uri: &listener.redirect_uri,
                challenge: &pkce.challenge,
                state: &state,
                device_name: &device_name,
                platform: desktop_platform(),
            },
        );
        if let Err(err) = tauri_plugin_opener::open_url(url.as_str(), None::<&str>) {
            tracing::error!("The browser couldn't be opened: {err}");
            return self.show_sign_in(&[("error", "Omni couldn't open your browser.")]);
        }

        let result = tokio::select! {
            result = listener.wait(SIGN_IN_TIMEOUT) => result,
            _ = cancelled => return,
        };
        if !self.current(generation) {
            return;
        }
        let (code, workspace) = match result {
            None => return self.show_sign_in(&[("error", "Sign-in timed out. Try again.")]),
            Some(SignInResult::Failed(message)) => {
                return self.show_sign_in(&[("error", &message)]);
            }
            Some(SignInResult::Ok { code, workspace }) => (code, workspace),
        };
        let device = match api
            .exchange_code(&workspace.origin, &code, &pkce.verifier)
            .await
        {
            Ok(device) => device,
            Err(err) => {
                tracing::warn!("The sign-in code couldn't be exchanged: {err}");
                if self.current(generation) {
                    self.show_sign_in(&[("error", "Sign-in failed. Try again.")]);
                }
                return;
            }
        };
        // Cancelled, or another sign-in started, while the code was exchanged: drop this device.
        if !self.current(generation) {
            if let Err(err) = api
                .revoke_device(&workspace.origin, &device.device_token)
                .await
            {
                tracing::warn!("A cancelled sign-in's device couldn't be revoked: {err}");
            }
            return;
        }
        let account = Account {
            origin: workspace.origin,
            slug: workspace.slug,
            device_id: device.device_id,
            device_token: device.device_token,
            user_id: device.user_id,
        };
        if let Err(err) = self.accounts.save(&account) {
            tracing::error!("The sign-in couldn't be saved: {err:?}");
            let message = match err {
                AccountError::SecureStorage(_) => err.to_string(),
                AccountError::Io(_) => "Sign-in failed. Try again.".into(),
            };
            return self.show_sign_in(&[("error", &message)]);
        }
        if !self.current(generation) {
            return;
        }
        self.state().account = Some(account.clone());
        self.menu_changed();
        self.focus_main_window();
        self.connect(account).await;
    }

    /// Checks a Cloud workspace with Omni Cloud and waits while it wakes, then opens the workspace.
    async fn connect(self: &Arc<Self>, account: Account) {
        let Mode::Ready { cloud, api, .. } = &self.mode else {
            return;
        };
        let generation = self.bump();
        let opening = format!("Opening {}", account_name(&account));
        self.show_status(StatusPage {
            title: &opening,
            spinner: true,
            ..Default::default()
        });
        if let (Some(slug), Some(cloud)) = (account.slug.as_deref(), cloud)
            && !self.wait_until_awake(cloud, api, slug, generation).await
        {
            return;
        }
        // A newer app may need more than the server it signed in to has. Anything else that goes
        // wrong here shows up when the workspace opens.
        if let Ok(origin) = Url::parse(&account.origin)
            && let Ok(ServerSupport::TooOld) = api.server_support(&origin).await
        {
            if self.current(generation) {
                let message = too_old_message(&account_name(&account));
                self.show_status(StatusPage {
                    title: "Omni needs an upgrade",
                    message: Some(&message),
                    retry: true,
                    sign_out: true,
                    ..Default::default()
                });
            }
            return;
        }
        if !self.current(generation) {
            return;
        }
        self.open_workspace(&account, generation, "/").await;
    }

    /// False when the workspace can't be opened now, or another sign-in or connect took over.
    async fn wait_until_awake(
        self: &Arc<Self>,
        cloud: &CloudConfig,
        api: &CloudApi,
        slug: &str,
        generation: u64,
    ) -> bool {
        let mut shown = "";
        loop {
            let state = match api.workspace_state(&cloud.url, slug).await {
                Ok(state) => state,
                Err(err) => {
                    tracing::warn!("Omni Cloud couldn't be reached: {err}");
                    if self.current(generation) {
                        self.show_status(StatusPage {
                            title: "Can't reach Omni Cloud",
                            message: Some("Check your connection. If it works, Omni Cloud may be down; try again in a few minutes."),
                            retry: true,
                            auto_retry: true,
                            ..Default::default()
                        });
                    }
                    return false;
                }
            };
            if !self.current(generation) {
                return false;
            }
            match state {
                WorkspaceState::Ready => return true,
                WorkspaceState::Unavailable => {
                    let message = format!(
                        "{slug} isn't available. If you think this is a mistake, contact Omni support."
                    );
                    self.show_status(StatusPage {
                        title: "Workspace unavailable",
                        message: Some(&message),
                        retry: true,
                        sign_out: true,
                        ..Default::default()
                    });
                    return false;
                }
                WorkspaceState::Waking => {
                    if shown != "waking" {
                        shown = "waking";
                        let message = format!(
                            "{slug} went to sleep while nobody was using it. It's starting again, and this window updates on its own."
                        );
                        self.show_status(StatusPage {
                            title: "Waking your workspace",
                            message: Some(&message),
                            spinner: true,
                            ..Default::default()
                        });
                    }
                    tokio::time::sleep(WAKE_POLL).await;
                    if !self.current(generation) {
                        return false;
                    }
                }
            }
        }
    }

    fn renew_session(self: &Arc<Self>, path: String) {
        let account = {
            let mut state = self.state();
            let Some(account) = state.account.clone() else {
                return;
            };
            if state
                .last_renewed
                .is_some_and(|at| at.elapsed() < SESSION_RETRY)
            {
                return;
            }
            state.last_renewed = Some(Instant::now());
            account
        };
        let shell = self.clone();
        let generation = self.generation.load(Ordering::SeqCst);
        tauri::async_runtime::spawn(async move {
            shell.open_workspace(&account, generation, &path).await
        });
    }

    /// Gets a session with the device token, puts it in the window's cookies and loads path in the workspace.
    async fn open_workspace(self: &Arc<Self>, account: &Account, generation: u64, path: &str) {
        let Mode::Ready { cloud, api, .. } = &self.mode else {
            return;
        };
        let issued = match api
            .request_session(&account.origin, &account.device_token)
            .await
        {
            Ok(issued) => issued,
            Err(err) => {
                if !self.current(generation) {
                    return;
                }
                if matches!(err, CloudError::Revoked) {
                    return self.signed_out(Some(SIGNED_OUT_NOTICE));
                }
                tracing::warn!("The workspace couldn't be reached: {err}");
                let host = Url::parse(&account.origin)
                    .ok()
                    .and_then(|u| u.host_str().map(str::to_owned))
                    .unwrap_or_default();
                if err.is_untrusted_certificate() {
                    return self.show_status(StatusPage {
                        title: "Certificate not trusted",
                        message: Some(&untrusted_certificate_message(&host)),
                        retry: true,
                        sign_out: true,
                        ..Default::default()
                    });
                }
                let message = format!(
                    "Omni couldn't connect to {host}. It will keep trying, and you can keep working once it's back."
                );
                return self.show_status(StatusPage {
                    title: "Can't reach your workspace",
                    message: Some(&message),
                    retry: true,
                    auto_retry: true,
                    sign_out: true,
                    ..Default::default()
                });
            }
        };
        if !self.current(generation) {
            return;
        }
        // The address was checked when this device signed in: the server answered as itself.
        let Ok(origin_url) = Url::parse(&account.origin) else {
            return;
        };
        let Some(window) = self.window_for(Some(account.origin.clone()), Some(&account.device_id))
        else {
            return;
        };
        let host = origin_url.host_str().unwrap_or_default().to_owned();
        let expires = cookie_expiry(issued.expires_at);
        let cookie = Cookie::build((issued.cookie_name, issued.token))
            .domain(host)
            .path("/")
            .http_only(true)
            .secure(origin_url.scheme() == "https")
            .same_site(tauri::webview::cookie::SameSite::Lax)
            .expires(expires)
            .build();
        if let Err(err) = window.set_cookie(cookie) {
            tracing::error!("The session cookie couldn't be set: {err}");
        }
        if let Ok(target) = origin_url.join(path) {
            let _ = window.navigate(target);
        }
        let cloud_url = cloud.as_ref().map(|c| c.url.clone());
        self.connect_local_files(account, cloud_url, api.clone());
    }

    /// Opens the device channel for local folders. The workspace was just seen awake.
    fn connect_local_files(
        self: &Arc<Self>,
        account: &Account,
        cloud_url: Option<Url>,
        api: CloudApi,
    ) {
        let slug = account.slug.clone();
        let weak = Arc::downgrade(self);
        let revoked_account = account.clone();
        self.local.connect(ChannelTarget {
            origin: account.origin.clone(),
            account_key: account.folders_key(),
            device_token: account.device_token.clone(),
            client: self.client.clone(),
            // Only Cloud workspaces sleep. A server of the user's own that's down is retried.
            is_asleep: Box::new(move || {
                let api = api.clone();
                let cloud_url = cloud_url.clone();
                let slug = slug.clone();
                Box::pin(async move {
                    match (slug, cloud_url) {
                        (Some(slug), Some(cloud_url)) => {
                            api.workspace_asleep(&cloud_url, &slug).await
                        }
                        _ => false,
                    }
                })
            }),
            on_revoked: Box::new(move || {
                let Some(shell) = weak.upgrade() else { return };
                if shell.state().account.as_ref() == Some(&revoked_account) {
                    shell.signed_out(Some(SIGNED_OUT_NOTICE));
                }
            }),
        });
    }

    fn signed_out(self: &Arc<Self>, notice: Option<&str>) {
        self.local.sign_out();
        let account = {
            let mut state = self.state();
            let account = state.account.take();
            if let Some(account) = account.as_ref().filter(|a| a.slug.is_none()) {
                state.server_address = Some(account.origin.clone());
            }
            account
        };
        if let Some(account) = account {
            self.accounts.clear(&account);
        }
        self.menu_changed();
        match notice {
            Some(notice) => self.show_sign_in(&[("notice", notice)]),
            None => self.show_sign_in(&[]),
        }
    }

    pub async fn sign_out(self: &Arc<Self>) {
        let Mode::Ready { api, .. } = &self.mode else {
            return;
        };
        let Some(account) = self.state().account.clone() else {
            return;
        };
        self.bump();
        self.local.sign_out();
        let revoked = match api
            .revoke_device(&account.origin, &account.device_token)
            .await
        {
            Ok(()) => true,
            Err(err) => {
                tracing::warn!("The device couldn't be revoked: {err}");
                false
            }
        };
        if let Some(window) = self.main_window() {
            let _ = window.clear_all_browsing_data();
        }
        self.signed_out((!revoked).then_some(
            "You're signed out here, but Omni couldn't reach your workspace. Remove this device in Settings → Desktop devices.",
        ));
    }
}

/// Written for anyone, since the person signing in often doesn't run the server.
fn too_old_message(server: &str) -> String {
    format!(
        "{server} runs an older version of Omni. This app needs Omni {MIN_OMNI_VERSION} or later, so ask whoever runs Omni for you to upgrade it."
    )
}

/// The Cloud workspace's name, or the server's host.
fn account_name(account: &Account) -> String {
    match &account.slug {
        Some(slug) => slug.clone(),
        None => Url::parse(&account.origin)
            .ok()
            .and_then(|u| u.host_str().map(str::to_owned))
            .unwrap_or_else(|| account.origin.clone()),
    }
}

fn cookie_expiry(at: time::OffsetDateTime) -> tauri::webview::cookie::Expiration {
    tauri::webview::cookie::Expiration::DateTime(at)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn reads_requests_from_the_workspace_page() {
        let parse = |raw: &str| PageRequest::parse(&Url::parse(raw).unwrap());
        assert_eq!(parse("omni-shell://sign-out"), Some(PageRequest::SignOut));
        assert_eq!(
            parse("omni-shell://local-folders"),
            Some(PageRequest::LocalFolders)
        );
        assert_eq!(
            parse("omni-shell://theme?preference=dark"),
            Some(PageRequest::Theme(ThemeChoice::Dark))
        );
        assert_eq!(parse("omni-shell://sign-out?x=1"), None);
        assert_eq!(parse("omni-shell://theme?preference=blue"), None);
        assert_eq!(parse("omni-shell://quit"), None);
        assert_eq!(parse("https://acme.cloud.getomni.co/logout"), None);
    }

    #[test]
    fn login_redirects_are_kept_on_the_workspace() {
        let origin = "https://acme.cloud.getomni.co";
        let url = |raw: &str| Url::parse(raw).unwrap();
        assert_eq!(
            login_redirect(
                &url("https://acme.cloud.getomni.co/login?redirect_to=/chat/1"),
                origin
            )
            .as_deref(),
            Some("/chat/1")
        );
        assert_eq!(
            login_redirect(
                &url("https://acme.cloud.getomni.co/login?redirect_to=//evil.com"),
                origin
            )
            .as_deref(),
            Some("/")
        );
        assert_eq!(
            login_redirect(&url("https://acme.cloud.getomni.co/login"), origin).as_deref(),
            Some("/")
        );
        assert_eq!(
            login_redirect(&url("https://acme.cloud.getomni.co/chat"), origin),
            None
        );
        assert_eq!(login_redirect(&url("https://evil.com/login"), origin), None);
    }

    #[test]
    fn shell_actions() {
        assert_eq!(
            ShellAction::parse("sign-in", None),
            Some(ShellAction::SignInCloud)
        );
        assert_eq!(
            ShellAction::parse("sign-in-server", Some("omni.example.com".into())),
            Some(ShellAction::SignInServer("omni.example.com".into()))
        );
        assert_eq!(ShellAction::parse("sign-in-server", None), None);
        assert_eq!(ShellAction::parse("sign-out", Some("x".into())), None);
        assert_eq!(
            ShellAction::parse("cancel-sign-in", None),
            Some(ShellAction::CancelSignIn)
        );
    }

    #[test]
    fn manual_workspace_addresses() {
        let env = HashMap::from([(
            "OMNI_WORKSPACE_URL".to_owned(),
            "http://127.0.0.1:3000".to_owned(),
        )]);
        let missing =
            std::env::temp_dir().join(format!("omni-settings-{}.json", uuid::Uuid::new_v4()));
        assert_eq!(
            manual_workspace(&env, &missing).unwrap().unwrap().as_str(),
            "http://127.0.0.1:3000/"
        );
        assert_eq!(manual_workspace(&HashMap::new(), &missing).unwrap(), None);
        std::fs::write(&missing, r#"{"workspaceUrl": "ftp://x"}"#).unwrap();
        assert!(manual_workspace(&HashMap::new(), &missing).is_err());
        std::fs::remove_file(missing).unwrap();
    }

    #[test]
    fn downloads_never_overwrite() {
        let dir = std::env::temp_dir().join(format!("omni-dl-{}", uuid::Uuid::new_v4()));
        std::fs::create_dir_all(&dir).unwrap();
        assert_eq!(
            unique_download_path(&dir, "report.pdf"),
            dir.join("report.pdf")
        );
        std::fs::write(dir.join("report.pdf"), "x").unwrap();
        assert_eq!(
            unique_download_path(&dir, "report.pdf"),
            dir.join("report (2).pdf")
        );
        assert_eq!(
            unique_download_path(&dir, "../../etc/passwd"),
            dir.join("passwd")
        );
        std::fs::remove_dir_all(dir).unwrap();
    }
}
