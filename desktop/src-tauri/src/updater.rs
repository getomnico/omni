//! Checks for a newer desktop release on launch and every 6 hours, downloads it in the
//! background, and offers "Restart to update". It never restarts on its own.

use std::sync::{Arc, Mutex};
use std::time::Duration;

use serde::Deserialize;
use tauri::AppHandle;
use tauri_plugin_updater::{Update, UpdaterExt};
use url::Url;

use crate::cloud::is_loopback_host;

const RELEASES_API: &str = "https://api.github.com/repos/getomnico/omni/releases?per_page=30";
const TAG_PREFIX: &str = "desktop-tauri-v";
const CHECK_INTERVAL: Duration = Duration::from_secs(6 * 60 * 60);
/// Set at build time by the release workflow. Builds without it don't update themselves.
const PUBKEY: Option<&str> = option_env!("OMNI_UPDATER_PUBKEY");

#[derive(Clone, PartialEq, Eq)]
pub enum UpdateState {
    None,
    /// Downloaded; installs on restart or quit.
    Ready {
        version: String,
    },
    /// This install can't update itself (a deb), so the user gets the release page.
    Manual {
        version: String,
        url: Url,
    },
}

struct Ready {
    update: Update,
    bytes: Vec<u8>,
}

pub struct Updater {
    app: AppHandle,
    proxy: reqwest::Proxy,
    client: reqwest::Client,
    state: Mutex<UpdateState>,
    ready: Mutex<Option<Ready>>,
    on_change: Box<dyn Fn(&AppHandle) + Send + Sync>,
}

#[derive(Deserialize)]
struct GithubRelease {
    tag_name: String,
    html_url: String,
    draft: bool,
    prerelease: bool,
}

fn parse_version(raw: &str) -> Option<semver::Version> {
    let version = semver::Version::parse(raw).ok()?;
    version.pre.is_empty().then_some(version)
}

struct Release {
    version: semver::Version,
    tag: String,
    url: Url,
}

/// The newest published desktop release. The repo also carries server releases, so match on the tag prefix.
fn newest(releases: Vec<GithubRelease>) -> Option<Release> {
    releases
        .into_iter()
        .filter(|r| !r.draft && !r.prerelease)
        .filter_map(|r| {
            let version = parse_version(r.tag_name.strip_prefix(TAG_PREFIX)?)?;
            Some(Release {
                version,
                url: Url::parse(&r.html_url).ok()?,
                tag: r.tag_name,
            })
        })
        .max_by(|a, b| a.version.cmp(&b.version))
}

/// Testing hook: point the updater at another latest.json, such as a local server.
fn feed_override() -> Option<Url> {
    let raw = std::env::var("OMNI_UPDATE_FEED_URL")
        .ok()
        .filter(|v| !v.is_empty())?;
    let url = Url::parse(&raw).ok()?;
    let local = url.host_str().is_some_and(is_loopback_host);
    (url.scheme() == "https" || url.scheme() == "http" && local).then_some(url)
}

/// AppImage, Windows and macOS update themselves. A deb only learns that a newer release exists.
fn can_self_update() -> bool {
    !cfg!(target_os = "linux") || std::env::var_os("APPIMAGE").is_some()
}

impl Updater {
    pub fn new(
        app: AppHandle,
        proxy: reqwest::Proxy,
        client: reqwest::Client,
        on_change: Box<dyn Fn(&AppHandle) + Send + Sync>,
    ) -> Arc<Updater> {
        Arc::new(Updater {
            app,
            proxy,
            client,
            state: Mutex::new(UpdateState::None),
            ready: Mutex::new(None),
            on_change,
        })
    }

    pub fn state(&self) -> UpdateState {
        self.state.lock().expect("update state lock").clone()
    }

    fn set_state(&self, next: UpdateState) {
        *self.state.lock().expect("update state lock") = next;
        (self.on_change)(&self.app);
    }

    pub fn start(self: &Arc<Self>) {
        let Some(pubkey) = PUBKEY else {
            tracing::info!("This build has no update key, so it doesn't check for updates");
            return;
        };
        if cfg!(debug_assertions) && feed_override().is_none() {
            return;
        }
        let updater = self.clone();
        tauri::async_runtime::spawn(async move {
            loop {
                if let Err(err) = updater.check(pubkey).await {
                    tracing::warn!("Update check failed: {err:#}");
                }
                tokio::time::sleep(CHECK_INTERVAL).await;
            }
        });
    }

    async fn latest_release(&self) -> anyhow::Result<Option<Release>> {
        let response = self
            .client
            .get(RELEASES_API)
            .header(reqwest::header::ACCEPT, "application/vnd.github+json")
            .header(reqwest::header::USER_AGENT, "omni-desktop")
            .send()
            .await?
            .error_for_status()?;
        Ok(newest(response.json().await?))
    }

    async fn check(&self, pubkey: &str) -> anyhow::Result<()> {
        if !matches!(self.state(), UpdateState::None) {
            return Ok(());
        }
        let current = self.app.package_info().version.clone();
        if !can_self_update() {
            if let Some(release) = self.latest_release().await?
                && release.version > current
            {
                self.set_state(UpdateState::Manual {
                    version: release.version.to_string(),
                    url: release.url,
                });
            }
            return Ok(());
        }
        // Resolved before each check so a new desktop release is picked up without relaunching.
        let endpoint = match feed_override() {
            Some(url) => url,
            None => match self.latest_release().await? {
                Some(release) if release.version > current => Url::parse(&format!(
                    "https://github.com/getomnico/omni/releases/download/{}/latest.json",
                    release.tag
                ))?,
                _ => return Ok(()),
            },
        };
        let proxy = self.proxy.clone();
        let updater = self
            .app
            .updater_builder()
            .pubkey(pubkey)
            .endpoints(vec![endpoint])?
            .configure_client(move |builder| builder.no_proxy().proxy(proxy.clone()))
            .build()?;
        let Some(update) = updater.check().await? else {
            return Ok(());
        };
        tracing::info!("Update {} found, downloading", update.version);
        let bytes = update.download(|_, _| {}, || {}).await?;
        let version = update.version.clone();
        *self.ready.lock().expect("ready lock") = Some(Ready { update, bytes });
        self.set_state(UpdateState::Ready { version });
        Ok(())
    }

    /// Installs a downloaded update. On Windows the installer takes over and the app exits.
    pub fn install(&self) -> bool {
        let Some(ready) = self.ready.lock().expect("ready lock").take() else {
            return false;
        };
        match ready.update.install(&ready.bytes) {
            Ok(()) => true,
            Err(err) => {
                tracing::error!("The update couldn't be installed: {err}");
                false
            }
        }
    }

    pub fn restart_to_update(&self) {
        if self.install() {
            self.app.restart();
        }
    }

    pub fn open_release_page(&self) {
        if let UpdateState::Manual { url, .. } = self.state() {
            crate::navigation::open_in_browser(&url);
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn release(tag: &str, draft: bool, prerelease: bool) -> GithubRelease {
        GithubRelease {
            tag_name: tag.into(),
            html_url: format!("https://github.com/getomnico/omni/releases/tag/{tag}"),
            draft,
            prerelease,
        }
    }

    #[test]
    fn picks_the_newest_published_desktop_release() {
        let found = newest(vec![
            release("v0.1.40", false, false),
            release("desktop-v9.0.0", false, false),
            release("desktop-tauri-v0.2.0", false, false),
            release("desktop-tauri-v0.10.0", false, false),
            release("desktop-tauri-v0.11.0", true, false),
            release("desktop-tauri-v0.12.0", false, true),
            release("desktop-tauri-v0.13.0-beta.1", false, false),
        ])
        .unwrap();
        assert_eq!(found.version.to_string(), "0.10.0");
        assert_eq!(found.tag, "desktop-tauri-v0.10.0");
        assert_eq!(
            newest(vec![release("v1.0.0", false, false)]).map(|r| r.tag),
            None
        );
    }
}
