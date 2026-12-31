//! Where the app signs in: Omni Cloud or a server the user names. The browser sign-in that
//! returns a device token, and the calls the app makes with that token.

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

const DEFAULT_CLOUD_URL: &str = "https://cloud.getomni.co";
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

/// The origin of a server address the user typed or set in OMNI_WORKSPACE_URL or settings.json.
/// A bare host name means https, or http for this computer. Plain http is only for this computer.
pub fn parse_server_address(raw: &str) -> Result<Url, String> {
    let raw = raw.trim();
    if raw.is_empty() {
        return Err("Enter your Omni server's address.".into());
    }
    let parse = |with_scheme: String| {
        Url::parse(&with_scheme)
            .ok()
            .filter(|u| u.host_str().is_some())
            .ok_or_else(|| format!("{raw} isn't a web address."))
    };
    let url = if raw.contains("://") {
        parse(raw.to_owned())?
    } else {
        let url = parse(format!("https://{raw}"))?;
        if url.host_str().is_some_and(is_loopback_host) {
            parse(format!("http://{raw}"))?
        } else {
            url
        }
    };
    // Not names under .localhost: some systems ask DNS for them, so they may not be this computer.
    let local = url.host_str().is_some_and(is_loopback_host);
    if url.scheme() != "https" && !(url.scheme() == "http" && local) {
        return Err(format!(
            "{raw} must use https. Plain http only works for this computer."
        ));
    }
    if !url.username().is_empty()
        || url.password().is_some()
        || url.path() != "/"
        || url.query().is_some()
        || url.fragment().is_some()
    {
        return Err(format!(
            "Enter only the server's address, such as https://omni.example.com, not {raw}."
        ));
    }
    Url::parse(&url.origin().ascii_serialization())
        .map_err(|_| format!("{raw} isn't a web address."))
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

/// The workspace that answered a sign-in.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Workspace {
    /// Its origin, such as https://acme.cloud.getomni.co, without a trailing slash.
    pub origin: String,
    /// Its name on Omni Cloud, or None for a server that isn't on Omni Cloud.
    pub slug: Option<String>,
}

/// Who may answer a sign-in.
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum ExpectedIssuer {
    /// Any workspace on Omni Cloud, since Omni Cloud picks it.
    Cloud { base_domain: String },
    /// Only the server the user chose, at exactly this origin.
    /// base_domain is Omni Cloud's, when the app signs in to Cloud, so a Cloud workspace typed by
    /// address is known as one.
    Server {
        origin: String,
        base_domain: Option<String>,
    },
}

impl ExpectedIssuer {
    fn accept(&self, iss: Option<&str>) -> Result<Workspace, String> {
        match self {
            ExpectedIssuer::Cloud { base_domain } => parse_issuer(iss, base_domain)
                .ok_or_else(|| "Omni couldn't tell which workspace answered. Try again.".into()),
            ExpectedIssuer::Server {
                origin,
                base_domain,
            } => {
                let iss =
                    iss.ok_or("This server didn't say who it is. Ask your admin to update Omni.")?;
                if iss.trim_end_matches('/') == origin {
                    return Ok(Workspace {
                        origin: origin.clone(),
                        slug: base_domain
                            .as_deref()
                            .and_then(|base| parse_issuer(Some(origin), base))
                            .and_then(|w| w.slug),
                    });
                }
                // The state matched, so this is the chosen server, set up under another address.
                Err(match Url::parse(iss).ok().filter(|u| u.has_host()) {
                    Some(url) => format!(
                        "This server's address is {}. Sign in with that address instead.",
                        url.origin().ascii_serialization()
                    ),
                    None => "This server gave an address Omni can't use. Ask your admin to check its APP_URL.".into(),
                })
            }
        }
    }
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

/// Omni Cloud's /desktop page picks the workspace and sends the browser on to its
/// /desktop/authorize, which a server the user names offers directly.
pub fn authorize_url(endpoint: &Url, params: &AuthorizeParams<'_>) -> Url {
    let mut url = endpoint.clone();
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
pub fn parse_issuer(iss: Option<&str>, base_domain: &str) -> Option<Workspace> {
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
    is_slug(slug).then(|| Workspace {
        origin,
        slug: Some(slug.to_owned()),
    })
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum SignInResult {
    Ok { code: String, workspace: Workspace },
    Failed(String),
}

/// Reads the redirect back to the app. None when the state doesn't match, so the caller keeps waiting.
pub fn read_callback(
    params: &HashMap<String, String>,
    expected_state: &str,
    issuer: &ExpectedIssuer,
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
    match issuer.accept(params.get("iss").map(String::as_str)) {
        Ok(workspace) => Some(SignInResult::Ok {
            code: code.clone(),
            workspace,
        }),
        Err(message) => failed(&message),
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
    pub async fn start(state: String, issuer: ExpectedIssuer) -> std::io::Result<Loopback> {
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
                match read_callback(&params, &state, &issuer) {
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

impl CloudError {
    /// Whether the server's TLS certificate wasn't trusted, as with a self-signed one.
    pub fn is_untrusted_certificate(&self) -> bool {
        let CloudError::Http(err) = self else {
            return false;
        };
        let mut source: Option<&dyn std::error::Error> = Some(err);
        while let Some(current) = source {
            if current.to_string().to_lowercase().contains("certificate") {
                return true;
            }
            source = current.source();
        }
        false
    }
}

pub struct Device {
    pub device_id: String,
    pub device_token: String,
    /// The account the device signed in as. Servers from before it was sent leave it out.
    pub user_id: Option<String>,
}

pub struct DesktopSession {
    pub token: String,
    pub cookie_name: String,
    pub expires_at: OffsetDateTime,
}

/// The desktop API version this app needs, matched against the server's /api/desktop/info.
/// Raise it, and MIN_OMNI_VERSION with it, when the app starts using something older servers lack.
const DESKTOP_API: u32 = 1;
/// The first Omni release with DESKTOP_API, named in the message that asks for an upgrade.
pub const MIN_OMNI_VERSION: &str = "0.2.5";

/// Whether a server can be used by this app.
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum ServerSupport {
    Supported,
    /// An Omni server older than MIN_OMNI_VERSION.
    TooOld,
    NotOmni,
    Failed(StatusCode),
}

#[derive(Deserialize)]
#[serde(rename_all = "camelCase")]
struct DesktopInfo {
    desktop_api: u32,
}

/// Every Omni release answers /api/v1/health without signing in, with each service's status.
#[derive(Deserialize)]
struct OmniHealth {
    status: String,
    services: HashMap<String, serde_json::Value>,
}

fn support_from_info(body: &[u8]) -> ServerSupport {
    match serde_json::from_slice::<DesktopInfo>(body) {
        Ok(info) if info.desktop_api >= DESKTOP_API => ServerSupport::Supported,
        Ok(_) => ServerSupport::TooOld,
        Err(_) => ServerSupport::NotOmni,
    }
}

fn is_omni_health(body: &[u8]) -> bool {
    serde_json::from_slice::<OmniHealth>(body).is_ok_and(|health| {
        matches!(health.status.as_str(), "healthy" | "degraded")
            && health.services.contains_key("postgres")
    })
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
    #[serde(default)]
    user_id: Option<String>,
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
            user_id: body.user_id.filter(|id| !id.is_empty()),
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

    /// Asks the server which desktop API it has. A server without /api/desktop/info is an Omni
    /// from before the desktop app if it answers Omni's health check.
    pub async fn server_support(&self, origin: &Url) -> Result<ServerSupport, CloudError> {
        let info = origin.join("/api/desktop/info").expect("a valid path");
        let response = self
            .no_redirects
            .get(info)
            .header(header::ACCEPT, "application/json")
            .send()
            .await?;
        let status = response.status();
        // A sign-in proxy in front of the server: only the browser can get past it.
        if status.is_redirection() {
            return Ok(ServerSupport::Supported);
        }
        if status.is_success() {
            return Ok(support_from_info(&response.bytes().await?));
        }
        if status != StatusCode::NOT_FOUND {
            return Ok(ServerSupport::Failed(status));
        }
        let health = origin.join("/api/v1/health").expect("a valid path");
        let response = self.no_redirects.get(health).send().await?;
        // Health answers 503 while one of Omni's services is down, with the same body.
        let omni = matches!(
            response.status(),
            StatusCode::OK | StatusCode::SERVICE_UNAVAILABLE
        ) && is_omni_health(&response.bytes().await?);
        Ok(if omni {
            ServerSupport::TooOld
        } else {
            ServerSupport::NotOmni
        })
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
    fn defaults_to_the_omni_cloud_portal() {
        let config = CloudConfig::from_env(&HashMap::new()).unwrap();
        assert_eq!(config.url.as_str(), "https://cloud.getomni.co/");
        assert_eq!(config.base_domain, "cloud.getomni.co");
    }

    #[test]
    fn builds_the_authorize_url() {
        let url = authorize_url(
            &Url::parse("https://cloud.getomni.co/desktop").unwrap(),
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
            Some(Workspace {
                origin: "https://acme.cloud.getomni.co".into(),
                slug: Some("acme".into())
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
    fn server_addresses() {
        let ok = |raw: &str| parse_server_address(raw).map(|u| u.to_string());
        assert_eq!(ok("omni.example.com").unwrap(), "https://omni.example.com/");
        assert_eq!(
            ok(" https://Omni.Example.com/ ").unwrap(),
            "https://omni.example.com/"
        );
        assert_eq!(
            ok("https://omni.example.com:8443").unwrap(),
            "https://omni.example.com:8443/"
        );
        assert_eq!(
            ok("http://localhost:3000").unwrap(),
            "http://localhost:3000/"
        );
        assert_eq!(
            ok("http://127.0.0.1:3000").unwrap(),
            "http://127.0.0.1:3000/"
        );
        assert_eq!(ok("localhost:3000").unwrap(), "http://localhost:3000/");
        assert_eq!(
            ok("https://localhost:3000").unwrap(),
            "https://localhost:3000/"
        );
        for bad in [
            "",
            "http://omni.example.com",
            "ftp://omni.example.com",
            "https://omni.example.com/chat",
            "https://user:pw@omni.example.com",
            "https://omni.example.com/?x=1",
            "http://localhost.evil.com",
            "http://acme.localhost:3000",
            "not a url at all",
        ] {
            assert!(parse_server_address(bad).is_err(), "{bad}");
        }
    }

    #[test]
    fn a_named_server_must_answer_as_itself() {
        let issuer = ExpectedIssuer::Server {
            origin: "https://omni.example.com".into(),
            base_domain: Some("cloud.getomni.co".into()),
        };
        assert_eq!(
            issuer.accept(Some("https://omni.example.com")),
            Ok(Workspace {
                origin: "https://omni.example.com".into(),
                slug: None
            })
        );
        assert!(issuer.accept(Some("https://omni.example.com/")).is_ok());
        for bad in [
            "http://omni.example.com",
            "https://omni.example.com:8443",
            "https://omni.example.com/path",
            "https://evil.com",
            "https://acme.cloud.getomni.co",
        ] {
            assert!(issuer.accept(Some(bad)).is_err(), "{bad}");
        }
        assert!(issuer.accept(None).is_err());
        assert_eq!(
            issuer.accept(Some("https://other.example.com/x")),
            Err("This server's address is https://other.example.com. Sign in with that address instead.".into())
        );
        let cloud_workspace = ExpectedIssuer::Server {
            origin: "https://acme.cloud.getomni.co".into(),
            base_domain: Some("cloud.getomni.co".into()),
        };
        assert_eq!(
            cloud_workspace
                .accept(Some("https://acme.cloud.getomni.co"))
                .unwrap()
                .slug
                .as_deref(),
            Some("acme")
        );
        // Without Omni Cloud in the build, a Cloud workspace typed by address is a plain server.
        let without_cloud = ExpectedIssuer::Server {
            origin: "https://acme.cloud.getomni.co".into(),
            base_domain: None,
        };
        assert_eq!(
            without_cloud
                .accept(Some("https://acme.cloud.getomni.co"))
                .unwrap()
                .slug,
            None
        );
    }

    #[test]
    fn compares_the_desktop_api() {
        assert_eq!(
            support_from_info(br#"{"desktopApi":1}"#),
            ServerSupport::Supported
        );
        assert_eq!(
            support_from_info(br#"{"desktopApi":0}"#),
            ServerSupport::TooOld
        );
        assert_eq!(
            support_from_info(b"<!doctype html>"),
            ServerSupport::NotOmni
        );
        assert_eq!(support_from_info(br#"{"ok":true}"#), ServerSupport::NotOmni);
    }

    #[test]
    fn recognises_omni_by_its_health_check() {
        assert!(is_omni_health(
            br#"{"status":"healthy","services":{"postgres":{"status":"ok","latency_ms":7}},"timestamp":"2026-12-29T05:40:00Z"}"#
        ));
        assert!(!is_omni_health(br#"{"status":"ok"}"#));
        assert!(!is_omni_health(b"<!doctype html>"));
    }

    #[test]
    fn reads_the_callback() {
        let base = &ExpectedIssuer::Cloud {
            base_domain: "cloud.getomni.co".into(),
        };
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
        let issuer = ExpectedIssuer::Cloud {
            base_domain: "cloud.getomni.co".into(),
        };
        let listener = Loopback::start("good".into(), issuer).await.unwrap();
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
