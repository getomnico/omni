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
const TAG_PREFIX: &str = "v";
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
    assets: Vec<GithubAsset>,
}

#[derive(Deserialize)]
struct GithubAsset {
    name: String,
}

/// What a release must carry for this install to use it.
#[derive(Clone, Copy)]
enum Needs {
    /// The signed update feed.
    UpdateFeed,
    /// A deb, for installs that update by hand.
    Deb,
}

impl Needs {
    fn met_by(self, release: &GithubRelease) -> bool {
        release.assets.iter().any(|a| match self {
            Needs::UpdateFeed => a.name == "latest.json",
            Needs::Deb => a.name.ends_with(".deb"),
        })
    }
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

/// The newest published Omni release that has what this install needs. The app ships with Omni
/// releases, but its files are attached after the release is out, and a release can lack them.
fn newest(releases: Vec<GithubRelease>, needs: Needs) -> Option<Release> {
    releases
        .into_iter()
        .filter(|r| !r.draft && !r.prerelease && needs.met_by(r))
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

    async fn latest_release(&self, needs: Needs) -> anyhow::Result<Option<Release>> {
        let response = self
            .client
            .get(RELEASES_API)
            .header(reqwest::header::ACCEPT, "application/vnd.github+json")
            .header(reqwest::header::USER_AGENT, "omni-desktop")
            .send()
            .await?
            .error_for_status()?;
        Ok(newest(response.json().await?, needs))
    }

    async fn check(&self, pubkey: &str) -> anyhow::Result<()> {
        if !matches!(self.state(), UpdateState::None) {
            return Ok(());
        }
        let current = self.app.package_info().version.clone();
        if !can_self_update() {
            if let Some(release) = self.latest_release(Needs::Deb).await?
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
            None => match self.latest_release(Needs::UpdateFeed).await? {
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

    fn release(tag: &str, draft: bool, prerelease: bool, assets: &[&str]) -> GithubRelease {
        GithubRelease {
            tag_name: tag.into(),
            html_url: format!("https://github.com/getomnico/omni/releases/tag/{tag}"),
            draft,
            prerelease,
            assets: assets
                .iter()
                .map(|name| GithubAsset {
                    name: (*name).into(),
                })
                .collect(),
        }
    }

    const APP: &[&str] = &[
        "Omni_1.0.0_amd64.deb",
        "Omni_1.0.0_amd64.AppImage",
        "latest.json",
    ];

    #[test]
    fn picks_the_newest_published_release_with_the_app() {
        let found = newest(
            vec![
                release("v0.2.0", false, false, APP),
                release("v0.10.0", false, false, APP),
                release("v0.11.0", true, false, APP),
                release("v0.12.0", false, true, APP),
                release("v0.13.0-beta.1", false, false, APP),
                release("v0.14.0", false, false, &["omni-cli-linux-amd64"]),
                release("desktop-v9.0.0", false, false, APP),
            ],
            Needs::UpdateFeed,
        )
        .unwrap();
        assert_eq!(found.version.to_string(), "0.10.0");
        assert_eq!(found.tag, "v0.10.0");
    }

    #[test]
    fn a_deb_install_needs_a_deb_and_not_the_feed() {
        let releases = || {
            vec![
                release("v1.0.0", false, false, &["Omni_1.0.0_amd64.deb"]),
                release("v1.1.0", false, false, &["latest.json"]),
            ]
        };
        assert_eq!(newest(releases(), Needs::Deb).unwrap().tag, "v1.0.0");
        assert_eq!(newest(releases(), Needs::UpdateFeed).unwrap().tag, "v1.1.0");
    }
}
