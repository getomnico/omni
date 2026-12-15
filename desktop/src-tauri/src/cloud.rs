//! Omni Cloud: where it is, the browser sign-in that returns a device token, and the calls the app
//! makes with that token.

use std::collections::HashMap;
use std::time::Duration;

use base64::Engine;
use base64::engine::general_purpose::URL_SAFE_NO_PAD;
use rand::RngCore;
use reqwest::{Client, StatusCode, header};
use serde::Deserialize;
use sha2::{Digest, Sha256};
use time::OffsetDateTime;
use tokio::io::{AsyncReadExt, AsyncWriteExt};
use tokio::net::TcpListener;
use tokio::sync::oneshot;
use url::Url;

const DEFAULT_CLOUD_URL: &str = "https://app.cloud.getomni.co";
const DEFAULT_BASE_DOMAIN: &str = "cloud.getomni.co";

/// Where Omni Cloud is. Workspaces live at https://<slug>.<base domain>. Both can be changed for
/// development: OMNI_CLOUD_URL for the Cloud web app, OMNI_CLOUD_BASE_DOMAIN for the workspaces.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct CloudConfig {
    pub url: Url,
    pub base_domain: String,
}

pub fn is_loopback_host(host: &str) -> bool {
    matches!(host, "localhost" | "127.0.0.1" | "[::1]" | "::1")
}

impl CloudConfig {
    pub fn from_env(env: &HashMap<String, String>) -> Result<CloudConfig, String> {
        let raw = env
            .get("OMNI_CLOUD_URL")
            .filter(|v| !v.is_empty())
            .map_or(DEFAULT_CLOUD_URL, String::as_str);
        let url =
            Url::parse(raw).map_err(|_| format!("OMNI_CLOUD_URL isn't a valid URL: {raw}"))?;
        let local = url.host_str().is_some_and(is_loopback_host);
        if url.scheme() != "https" && !(url.scheme() == "http" && local) {
            return Err(format!("OMNI_CLOUD_URL must use https: {url}"));
        }
        let base_domain = env
            .get("OMNI_CLOUD_BASE_DOMAIN")
            .filter(|v| !v.is_empty())
            .map_or(DEFAULT_BASE_DOMAIN, String::as_str)
            .to_lowercase();
        Ok(CloudConfig { url, base_domain })
    }
}

/// A workspace on Omni Cloud.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct CloudWorkspace {
    /// Its origin, such as https://acme.cloud.getomni.co, without a trailing slash.
    pub origin: String,
    pub slug: String,
}

pub struct Pkce {
    pub verifier: String,
    pub challenge: String,
}

fn random_token(bytes: usize) -> String {
    let mut buf = vec![0u8; bytes];
    rand::rng().fill_bytes(&mut buf);
    URL_SAFE_NO_PAD.encode(buf)
}

pub fn create_pkce() -> Pkce {
    let verifier = random_token(32);
    let challenge = URL_SAFE_NO_PAD.encode(Sha256::digest(verifier.as_bytes()));
    Pkce {
        verifier,
        challenge,
    }
}

pub fn create_state() -> String {
    random_token(24)
}

pub fn desktop_platform() -> &'static str {
    if cfg!(target_os = "macos") {
        "macos"
    } else if cfg!(windows) {
        "windows"
    } else {
        "linux"
    }
}

pub struct AuthorizeParams<'a> {
    pub redirect_uri: &'a str,
    pub challenge: &'a str,
    pub state: &'a str,
    pub device_name: &'a str,
    pub platform: &'a str,
}

pub fn authorize_url(cloud_url: &Url, params: &AuthorizeParams<'_>) -> Url {
    let mut url = cloud_url.join("/desktop").expect("a valid path");
    let device_name: String = params.device_name.chars().take(100).collect();
    url.query_pairs_mut()
        .append_pair("redirect_uri", params.redirect_uri)
        .append_pair("code_challenge", params.challenge)
        .append_pair("code_challenge_method", "S256")
        .append_pair("state", params.state)
        .append_pair("device_name", &device_name)
        .append_pair("platform", params.platform);
    url
}

fn is_slug(slug: &str) -> bool {
    let bytes = slug.as_bytes();
    let edge = |b: &u8| b.is_ascii_lowercase() || b.is_ascii_digit();
    !bytes.is_empty()
        && edge(&bytes[0])
        && edge(&bytes[bytes.len() - 1])
        && bytes.iter().all(|b| edge(b) || *b == b'-')
}

/// The workspace that answered, from the redirect's iss. It must be exactly https://<slug>.<base
/// domain>. With the base domain localhost, for development, http and a port are allowed too.
pub fn parse_issuer(iss: Option<&str>, base_domain: &str) -> Option<CloudWorkspace> {
    let iss = iss?;
    let url = Url::parse(iss).ok()?;
    let origin = url.origin().ascii_serialization();
    if origin != iss.trim_end_matches('/') {
        return None;
    }
    let dev = base_domain == "localhost";
    if url.scheme() != "https" && !(dev && url.scheme() == "http") {
        return None;
    }
    if url.port().is_some() && !dev {
        return None;
    }
    let host = url.host_str()?;
    let slug = host.strip_suffix(&format!(".{base_domain}"))?;
    is_slug(slug).then(|| CloudWorkspace {
        origin,
        slug: slug.to_owned(),
    })
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum SignInResult {
    Ok {
        code: String,
        workspace: CloudWorkspace,
    },
    Failed(String),
}

/// Reads the redirect back to the app. None when the state doesn't match, so the caller keeps waiting.
pub fn read_callback(
    params: &HashMap<String, String>,
    expected_state: &str,
    base_domain: &str,
) -> Option<SignInResult> {
    if params.get("state").map(String::as_str) != Some(expected_state) {
        return None;
    }
    let failed = |message: &str| Some(SignInResult::Failed(message.into()));
    match params.get("error").map(String::as_str) {
        Some("access_denied") => return failed("Sign-in was cancelled."),
        Some(_) => return failed("Sign-in failed. Try again."),
        None => {}
    }
    let Some(code) = params.get("code").filter(|c| !c.is_empty()) else {
        return failed("Sign-in failed. Try again.");
    };
    match parse_issuer(params.get("iss").map(String::as_str), base_domain) {
        Some(workspace) => Some(SignInResult::Ok {
            code: code.clone(),
            workspace,
        }),
        None => failed("Omni couldn't tell which workspace answered. Try again."),
    }
}

const CALLBACK_PATH: &str = "/callback";

fn page(title: &str, body: &str) -> String {
    format!(
        "<!doctype html><html lang=\"en\"><head><meta charset=\"utf-8\"><title>{title}</title>\
         <style>body{{font-family:system-ui,sans-serif;display:flex;align-items:center;justify-content:center;height:100vh;margin:0;color:#1c1d21;background:#fbfaf7}}\
         main{{max-width:420px;text-align:center}}h1{{font-size:22px;font-weight:600}}p{{color:#5f6168}}</style></head>\
         <body><main><h1>{title}</h1><p>{body}</p></main></body></html>"
    )
}

fn respond(status: &str, body: &str) -> Vec<u8> {
    format!(
        "HTTP/1.1 {status}\r\ncontent-type: text/html; charset=utf-8\r\ncache-control: no-store\r\n\
         connection: close\r\ncontent-length: {}\r\n\r\n{body}",
        body.len()
    )
    .into_bytes()
}

/// Listens on 127.0.0.1 on a random port for the browser's redirect back. A request that isn't
/// ours (wrong state) gets an error page while the listener keeps waiting.
pub struct Loopback {
    pub redirect_uri: String,
    result: oneshot::Receiver<SignInResult>,
    cancel: Option<oneshot::Sender<()>>,
}

impl Loopback {
    pub async fn start(state: String, base_domain: String) -> std::io::Result<Loopback> {
        let listener = TcpListener::bind("127.0.0.1:0").await?;
        let port = listener.local_addr()?.port();
        let (result_tx, result) = oneshot::channel();
        let (cancel, mut cancelled) = oneshot::channel::<()>();
        tokio::spawn(async move {
            let mut result_tx = Some(result_tx);
            loop {
                let (mut socket, _) = tokio::select! {
                    _ = &mut cancelled => return,
                    accepted = listener.accept() => match accepted {
                        Ok(accepted) => accepted,
                        Err(_) => continue,
                    },
                };
                let mut buf = vec![0u8; 8192];
                let mut read = 0;
                let head = loop {
                    let n = match tokio::time::timeout(
                        Duration::from_secs(5),
                        socket.read(&mut buf[read..]),
                    )
                    .await
                    {
                        Ok(Ok(n)) if n > 0 => n,
                        _ => break None,
                    };
                    read += n;
                    if let Some(end) = buf[..read].windows(4).position(|w| w == b"\r\n\r\n") {
                        break Some(String::from_utf8_lossy(&buf[..end]).into_owned());
                    }
                    if read == buf.len() {
                        break None;
                    }
                };
                let Some(head) = head else { continue };
                let target = head.lines().next().and_then(|line| {
                    let mut parts = line.split(' ');
                    (parts.next() == Some("GET"))
                        .then(|| parts.next())
                        .flatten()
                        .map(str::to_owned)
                });
                let url = target.and_then(|t| Url::parse(&format!("http://127.0.0.1{t}")).ok());
                let Some(url) = url.filter(|u| u.path() == CALLBACK_PATH) else {
                    let _ = socket.write_all(&respond("404 Not Found", "")).await;
                    continue;
                };
                let params: HashMap<String, String> = url.query_pairs().into_owned().collect();
                match read_callback(&params, &state, &base_domain) {
                    None => {
                        let body = page(
                            "This sign-in doesn't match",
                            "Go back to Omni and start the sign-in again.",
                        );
                        let _ = socket.write_all(&respond("400 Bad Request", &body)).await;
                    }
                    Some(result) => {
                        let body = page("You can go back to Omni", "You can close this tab.");
                        let _ = socket.write_all(&respond("200 OK", &body)).await;
                        if let Some(tx) = result_tx.take() {
                            let _ = tx.send(result);
                        }
                        return;
                    }
                }
            }
        });
        Ok(Loopback {
            redirect_uri: format!("http://127.0.0.1:{port}{CALLBACK_PATH}"),
            result,
            cancel: Some(cancel),
        })
    }

    /// The first accepted result, or None on timeout or when the listener is closed.
    pub async fn wait(mut self, timeout: Duration) -> Option<SignInResult> {
        let result = tokio::time::timeout(timeout, &mut self.result)
            .await
            .ok()
            .and_then(Result::ok);
        if let Some(cancel) = self.cancel.take() {
            let _ = cancel.send(());
        }
        result
    }
}

#[derive(Debug, thiserror::Error)]
pub enum CloudError {
    /// The device was revoked, or its token is no longer valid.
    #[error("This device was signed out")]
    Revoked,
    #[error("{0}")]
    Failed(String),
    #[error(transparent)]
    Http(#[from] reqwest::Error),
}

pub struct Device {
    pub device_id: String,
    pub device_token: String,
}

pub struct DesktopSession {
    pub token: String,
    pub cookie_name: String,
    pub expires_at: OffsetDateTime,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum WorkspaceState {
    Ready,
    Waking,
    Unavailable,
}

/// The HTTP calls to Omni Cloud and to the signed-in workspace.
#[derive(Clone)]
pub struct CloudApi {
    client: Client,
    /// Follows no redirects, to see where Omni Cloud would send the browser.
    no_redirects: Client,
}

#[derive(Deserialize)]
struct TokenBody {
    device_id: String,
    device_token: String,
}

#[derive(Deserialize)]
struct SessionBody {
    session_token: String,
    cookie_name: String,
    #[serde(with = "time::serde::rfc3339")]
    expires_at: OffsetDateTime,
}

#[derive(Deserialize)]
struct StateBody {
    state: String,
    app_url: Option<String>,
}

impl CloudApi {
    pub fn new(client: Client, no_redirects: Client) -> CloudApi {
        CloudApi {
            client,
            no_redirects,
        }
    }

    pub async fn exchange_code(
        &self,
        origin: &str,
        code: &str,
        verifier: &str,
    ) -> Result<Device, CloudError> {
        let response = self
            .client
            .post(format!("{origin}/api/desktop/token"))
            .header(header::ACCEPT, "application/json")
            .json(&serde_json::json!({ "code": code, "code_verifier": verifier }))
            .send()
            .await?;
        let status = response.status();
        if !status.is_success() {
            return Err(CloudError::Failed(format!("Sign-in failed ({status}).")));
        }
        let body: TokenBody = response
            .json()
            .await
            .map_err(|_| CloudError::Failed(format!("Sign-in failed ({status}).")))?;
        if body.device_id.is_empty() || body.device_token.is_empty() {
            return Err(CloudError::Failed(format!("Sign-in failed ({status}).")));
        }
        Ok(Device {
            device_id: body.device_id,
            device_token: body.device_token,
        })
    }

    pub async fn request_session(
        &self,
        origin: &str,
        device_token: &str,
    ) -> Result<DesktopSession, CloudError> {
        let response = self
            .client
            .post(format!("{origin}/api/desktop/session"))
            .bearer_auth(device_token)
            .header(header::ACCEPT, "application/json")
            .send()
            .await?;
        let status = response.status();
        if matches!(status, StatusCode::UNAUTHORIZED | StatusCode::FORBIDDEN) {
            return Err(CloudError::Revoked);
        }
        let failed = || CloudError::Failed(format!("Couldn't open a session ({status})."));
        if !status.is_success() {
            return Err(failed());
        }
        let body: SessionBody = response.json().await.map_err(|_| failed())?;
        if body.session_token.is_empty() || body.cookie_name.is_empty() {
            return Err(failed());
        }
        Ok(DesktopSession {
            token: body.session_token,
            cookie_name: body.cookie_name,
            expires_at: body.expires_at,
        })
    }

    /// Revokes this device at the workspace. A device that's already revoked counts as done.
    pub async fn revoke_device(&self, origin: &str, device_token: &str) -> Result<(), CloudError> {
        let response = self
            .client
            .delete(format!("{origin}/api/desktop/device"))
            .bearer_auth(device_token)
            .send()
            .await?;
        let status = response.status();
        if !status.is_success() && status != StatusCode::UNAUTHORIZED {
            return Err(CloudError::Failed(format!("Couldn't sign out ({status}).")));
        }
        Ok(())
    }

    /// What Omni Cloud says about a workspace. Asking also starts a wake if it's asleep.
    pub async fn workspace_state(
        &self,
        cloud_url: &Url,
        slug: &str,
    ) -> Result<WorkspaceState, CloudError> {
        let url = cloud_url
            .join(&format!("/wake/{}/status", urlencode(slug)))
            .expect("a valid path");
        let response = self
            .client
            .get(url)
            .header(header::ACCEPT, "application/json")
            .send()
            .await?;
        let status = response.status();
        if !status.is_success() {
            return Err(CloudError::Failed(format!("Omni Cloud answered {status}.")));
        }
        let body: StateBody = response.json().await?;
        Ok(match (body.state.as_str(), body.app_url) {
            ("ready", Some(_)) => WorkspaceState::Ready,
            ("waking", _) => WorkspaceState::Waking,
            _ => WorkspaceState::Unavailable,
        })
    }

    /// Whether a workspace is asleep, without waking it. Omni Cloud's /redirect page answers with a
    /// redirect: to /wake/<slug> when the workspace is asleep or unavailable, to the workspace
    /// otherwise. Anything else counts as asleep, so the caller never wakes it by mistake.
    pub async fn workspace_asleep(&self, cloud_url: &Url, slug: &str) -> bool {
        let url = cloud_url
            .join(&format!("/redirect/{}", urlencode(slug)))
            .expect("a valid path");
        let Ok(response) = self.no_redirects.get(url).send().await else {
            return true;
        };
        if !response.status().is_redirection() {
            return true;
        }
        let Some(location) = response
            .headers()
            .get(header::LOCATION)
            .and_then(|v| v.to_str().ok())
        else {
            return true;
        };
        match cloud_url.join(location) {
            Ok(target) => target.origin() == cloud_url.origin(),
            Err(_) => true,
        }
    }
}

fn urlencode(segment: &str) -> String {
    url::form_urlencoded::byte_serialize(segment.as_bytes()).collect()
}

#[cfg(test)]
mod tests {
    use super::*;

    fn params(pairs: &[(&str, &str)]) -> HashMap<String, String> {
        pairs
            .iter()
            .map(|(k, v)| (k.to_string(), v.to_string()))
            .collect()
    }

    #[test]
    fn pkce_challenge_is_the_sha256_of_the_verifier() {
        let pkce = create_pkce();
        assert!(pkce.verifier.len() >= 43);
        assert_eq!(
            pkce.challenge,
            URL_SAFE_NO_PAD.encode(Sha256::digest(pkce.verifier.as_bytes()))
        );
        assert_ne!(create_state(), create_state());
    }

    #[test]
    fn builds_the_authorize_url() {
        let url = authorize_url(
            &Url::parse("https://app.cloud.getomni.co").unwrap(),
            &AuthorizeParams {
                redirect_uri: "http://127.0.0.1:5555/callback",
                challenge: "abc",
                state: "xyz",
                device_name: &"n".repeat(150),
                platform: "linux",
            },
        );
        assert_eq!(url.path(), "/desktop");
        let query: HashMap<String, String> = url.query_pairs().into_owned().collect();
        assert_eq!(query["redirect_uri"], "http://127.0.0.1:5555/callback");
        assert_eq!(query["code_challenge_method"], "S256");
        assert_eq!(query["device_name"].len(), 100);
    }

    #[test]
    fn accepts_only_workspaces_under_the_base_domain() {
        let base = "cloud.getomni.co";
        assert_eq!(
            parse_issuer(Some("https://acme.cloud.getomni.co"), base),
            Some(CloudWorkspace {
                origin: "https://acme.cloud.getomni.co".into(),
                slug: "acme".into()
            })
        );
        assert!(parse_issuer(Some("https://acme.cloud.getomni.co/"), base).is_some());
        for bad in [
            "http://acme.cloud.getomni.co",
            "https://acme.cloud.getomni.co:8443",
            "https://acme.cloud.getomni.co/path",
            "https://evil.com",
            "https://a.b.cloud.getomni.co",
            "https://-acme.cloud.getomni.co",
            "https://cloud.getomni.co",
            "https://acme.cloud.getomni.co.evil.com",
            "not a url",
        ] {
            assert_eq!(parse_issuer(Some(bad), base), None, "{bad}");
        }
        assert_eq!(parse_issuer(None, base), None);
        assert_eq!(
            parse_issuer(Some("http://acme.localhost:3000"), "localhost").map(|w| w.origin),
            Some("http://acme.localhost:3000".into())
        );
    }

    #[test]
    fn reads_the_callback() {
        let base = "cloud.getomni.co";
        let ok = params(&[
            ("state", "s1"),
            ("code", "c1"),
            ("iss", "https://acme.cloud.getomni.co"),
        ]);
        assert!(matches!(
            read_callback(&ok, "s1", base),
            Some(SignInResult::Ok { .. })
        ));
        assert_eq!(read_callback(&ok, "other", base), None);
        let denied = params(&[("state", "s1"), ("error", "access_denied")]);
        assert_eq!(
            read_callback(&denied, "s1", base),
            Some(SignInResult::Failed("Sign-in was cancelled.".into()))
        );
        let no_iss = params(&[("state", "s1"), ("code", "c1")]);
        assert!(
            matches!(read_callback(&no_iss, "s1", base), Some(SignInResult::Failed(m)) if m.contains("which workspace"))
        );
    }

    #[tokio::test]
    async fn the_loopback_listener_waits_for_the_matching_state() {
        let listener = Loopback::start("good".into(), "cloud.getomni.co".into())
            .await
            .unwrap();
        let base = listener.redirect_uri.clone();
        let client = Client::builder().no_proxy().build().unwrap();
        let wrong = client
            .get(format!("{base}?state=bad&code=x"))
            .send()
            .await
            .unwrap();
        assert_eq!(wrong.status(), StatusCode::BAD_REQUEST);
        let other = client
            .get(base.replace("/callback", "/other"))
            .send()
            .await
            .unwrap();
        assert_eq!(other.status(), StatusCode::NOT_FOUND);
        let good = client
            .get(format!(
                "{base}?state=good&code=c1&iss=https%3A%2F%2Facme.cloud.getomni.co"
            ))
            .send()
            .await
            .unwrap();
        assert_eq!(good.status(), StatusCode::OK);
        let result = listener.wait(Duration::from_secs(5)).await;
        assert!(matches!(result, Some(SignInResult::Ok { code, .. }) if code == "c1"));
    }
}
