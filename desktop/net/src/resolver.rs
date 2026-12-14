//! Decides how to reach a host: directly, or through which proxies, in order.

use std::collections::HashMap;
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};

use tokio::sync::Mutex as AsyncMutex;
use url::Url;

use crate::pac::{PacScript, parse_answer};
use crate::settings::{self, ProxyConfig, SystemProxy, bypassed};
use crate::{ProxyChoice, ProxyCredentials};

/// How long a PAC answer for one host is reused.
const ANSWER_TTL: Duration = Duration::from_secs(5 * 60);
/// How long to wait before fetching a PAC script again after it couldn't be fetched.
const PAC_RETRY: Duration = Duration::from_secs(60);
const PAC_MAX_BYTES: usize = 1024 * 1024;

pub struct Resolver {
    system: SystemProxy,
    pac: AsyncMutex<PacState>,
    answers: Mutex<HashMap<String, (Vec<ProxyChoice>, Instant)>>,
}

enum PacState {
    NotLoaded,
    Loaded(Arc<PacScript>),
    Failed { at: Instant },
}

impl Resolver {
    pub fn from_system() -> Resolver {
        Resolver::new(settings::read())
    }

    pub fn new(system: SystemProxy) -> Resolver {
        Resolver {
            system,
            pac: AsyncMutex::new(PacState::NotLoaded),
            answers: Mutex::new(HashMap::new()),
        }
    }

    pub fn system(&self) -> &SystemProxy {
        &self.system
    }

    /// Credentials written into the proxy settings themselves, if any.
    pub fn configured_credentials(&self) -> Option<ProxyCredentials> {
        match &self.system.config {
            ProxyConfig::Manual(manual) => manual.credentials.clone(),
            _ => None,
        }
    }

    /// The ways to reach `url`, best first. Never empty.
    pub async fn resolve(&self, url: &Url) -> Vec<ProxyChoice> {
        let Some(host) = url.host_str() else {
            return vec![ProxyChoice::Direct];
        };
        let host = host.trim_start_matches('[').trim_end_matches(']');
        let choices = match &self.system.config {
            ProxyConfig::Direct => vec![ProxyChoice::Direct],
            ProxyConfig::Manual(manual) => {
                if bypassed(host, &manual.bypass) {
                    vec![ProxyChoice::Direct]
                } else {
                    let server = if url.scheme() == "https" {
                        manual.https.clone()
                    } else {
                        manual.http.clone()
                    };
                    match (server, manual.socks.clone()) {
                        (Some(server), _) => vec![ProxyChoice::Http(server)],
                        (None, Some(socks)) => vec![ProxyChoice::Socks(socks)],
                        (None, None) => vec![ProxyChoice::Direct],
                    }
                }
            }
            ProxyConfig::Pac(_) | ProxyConfig::AutoDetect => {
                if bypassed(host, &[]) {
                    vec![ProxyChoice::Direct]
                } else {
                    self.resolve_pac(url, host).await
                }
            }
        };
        if choices.is_empty() {
            vec![ProxyChoice::Direct]
        } else {
            choices
        }
    }

    async fn resolve_pac(&self, url: &Url, host: &str) -> Vec<ProxyChoice> {
        // Like browsers, the script sees only the scheme and host for https, never the path.
        let script_url = if url.scheme() == "https" {
            format!("https://{host}/")
        } else {
            url.to_string()
        };
        let key = format!("{}://{}", url.scheme(), host);
        if let Some((choices, at)) = self.answers.lock().unwrap().get(&key)
            && at.elapsed() < ANSWER_TTL
        {
            return choices.clone();
        }
        let Some(script) = self.pac_script().await else {
            // No script reachable: go direct, as browsers do.
            return vec![ProxyChoice::Direct];
        };
        let choices = match script.find_proxy(&script_url, host).await {
            Ok(answer) => parse_answer(&answer),
            Err(err) => {
                tracing::warn!("PAC lookup for {host} failed: {err}");
                vec![ProxyChoice::Direct]
            }
        };
        self.answers
            .lock()
            .unwrap()
            .insert(key, (choices.clone(), Instant::now()));
        choices
    }

    async fn pac_script(&self) -> Option<Arc<PacScript>> {
        let mut state = self.pac.lock().await;
        match &*state {
            PacState::Loaded(script) => return Some(script.clone()),
            PacState::Failed { at } if at.elapsed() < PAC_RETRY => return None,
            _ => {}
        }
        let url = match &self.system.config {
            ProxyConfig::Pac(url) => Some(url.clone()),
            ProxyConfig::AutoDetect => tokio::task::spawn_blocking(settings::detect_pac_url)
                .await
                .ok()
                .flatten(),
            _ => None,
        };
        let loaded = match url {
            Some(url) => fetch_pac(&url)
                .await
                .and_then(|text| PacScript::compile(text).map_err(|e| e.to_string())),
            None => Err("no PAC script found".to_owned()),
        };
        match loaded {
            Ok(script) => {
                let script = Arc::new(script);
                *state = PacState::Loaded(script.clone());
                Some(script)
            }
            Err(err) => {
                tracing::warn!("PAC script unavailable: {err}");
                *state = PacState::Failed { at: Instant::now() };
                None
            }
        }
    }
}

async fn fetch_pac(url: &Url) -> Result<String, String> {
    if url.scheme() == "file" {
        let path = url
            .to_file_path()
            .map_err(|_| "bad PAC file path".to_owned())?;
        return tokio::fs::read_to_string(path)
            .await
            .map_err(|e| e.to_string());
    }
    // The script itself is always fetched directly, as browsers do.
    let client = reqwest::Client::builder()
        .no_proxy()
        .timeout(Duration::from_secs(15))
        .build()
        .map_err(|e| e.to_string())?;
    let response = client
        .get(url.as_str())
        .send()
        .await
        .map_err(|e| e.to_string())?;
    if !response.status().is_success() {
        return Err(format!("PAC fetch returned {}", response.status()));
    }
    let bytes = response.bytes().await.map_err(|e| e.to_string())?;
    if bytes.len() > PAC_MAX_BYTES {
        return Err("PAC script too large".into());
    }
    String::from_utf8(bytes.to_vec()).map_err(|_| "PAC script isn't UTF-8".into())
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::ProxyServer;
    use crate::settings::ManualProxies;

    fn manual() -> Resolver {
        Resolver::new(SystemProxy {
            config: ProxyConfig::Manual(ManualProxies {
                https: Some(ProxyServer {
                    host: "squid".into(),
                    port: 3128,
                }),
                bypass: vec![".corp.example".into()],
                ..Default::default()
            }),
            source: "test",
        })
    }

    #[tokio::test]
    async fn uses_manual_proxies_and_bypass() {
        let resolver = manual();
        let proxied = resolver
            .resolve(&Url::parse("https://acme.getomni.co/api").unwrap())
            .await;
        assert_eq!(
            proxied,
            vec![ProxyChoice::Http(ProxyServer {
                host: "squid".into(),
                port: 3128
            })]
        );
        let direct = resolver
            .resolve(&Url::parse("https://wiki.corp.example/").unwrap())
            .await;
        assert_eq!(direct, vec![ProxyChoice::Direct]);
        let local = resolver
            .resolve(&Url::parse("http://localhost:3000/").unwrap())
            .await;
        assert_eq!(local, vec![ProxyChoice::Direct]);
    }

    #[tokio::test]
    async fn uses_pac_files() {
        let dir = std::env::temp_dir().join(format!("omni-pac-{}", std::process::id()));
        std::fs::create_dir_all(&dir).unwrap();
        let path = dir.join("proxy.pac");
        std::fs::write(&path, r#"function FindProxyForURL(u, h) { return dnsDomainIs(h, ".getomni.co") ? "PROXY squid:3128; DIRECT" : "DIRECT"; }"#).unwrap();
        let resolver = Resolver::new(SystemProxy {
            config: ProxyConfig::Pac(Url::from_file_path(&path).unwrap()),
            source: "test",
        });
        let choices = resolver
            .resolve(&Url::parse("https://acme.getomni.co/x").unwrap())
            .await;
        assert_eq!(
            choices,
            vec![
                ProxyChoice::Http(ProxyServer {
                    host: "squid".into(),
                    port: 3128
                }),
                ProxyChoice::Direct
            ]
        );
        let other = resolver
            .resolve(&Url::parse("https://example.com/").unwrap())
            .await;
        assert_eq!(other, vec![ProxyChoice::Direct]);
        std::fs::remove_dir_all(dir).unwrap();
    }

    #[tokio::test]
    async fn goes_direct_when_the_pac_script_is_missing() {
        let resolver = Resolver::new(SystemProxy {
            config: ProxyConfig::Pac(Url::parse("file:///nonexistent/omni.pac").unwrap()),
            source: "test",
        });
        let choices = resolver
            .resolve(&Url::parse("https://acme.getomni.co/").unwrap())
            .await;
        assert_eq!(choices, vec![ProxyChoice::Direct]);
    }
}
