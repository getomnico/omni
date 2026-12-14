//! A CONNECT proxy on loopback that only the app can use. It picks the route for each host
//! (direct or through which proxy) and signs in to the upstream proxy, so the HTTP client and
//! the updater need nothing more than a fixed proxy address.

use std::collections::HashMap;
use std::net::SocketAddr;
use std::sync::{Arc, Mutex, RwLock};
use std::time::Duration;

use base64::Engine;
use base64::engine::general_purpose::STANDARD as BASE64;
use rand::RngCore;
use tokio::io::{AsyncReadExt, AsyncWriteExt};
use tokio::net::{TcpListener, TcpStream};
use tokio::task::JoinHandle;
use tokio::time::timeout;
use url::Url;

use crate::auth::{AuthError, AuthSession, parse_challenges};
use crate::{ProxyChoice, ProxyCredentials, ProxyServer, Resolver};

const CONNECT_TIMEOUT: Duration = Duration::from_secs(15);
const HEAD_TIMEOUT: Duration = Duration::from_secs(30);
const MAX_HEAD: usize = 64 * 1024;
const MAX_AUTH_ROUNDS: usize = 6;
const BRIDGE_USER: &str = "omni";

/// Why the last connection through the bridge failed, so the app can say so or ask for a
/// proxy password.
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum RouteError {
    /// The proxy wants a user name and password the app doesn't have, or refused the ones it has.
    NeedsCredentials {
        proxy: ProxyServer,
    },
    /// The proxy wants a sign-in the app can't do.
    AuthFailed {
        proxy: ProxyServer,
        message: String,
    },
    /// The proxy refused the connection, for example because the host is blocked.
    Refused {
        proxy: ProxyServer,
        status: u16,
    },
    Unreachable {
        route: String,
        message: String,
    },
}

impl std::fmt::Display for RouteError {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        match self {
            RouteError::NeedsCredentials { proxy } => {
                write!(f, "proxy {proxy} needs a user name and password")
            }
            RouteError::AuthFailed { proxy, message } => {
                write!(f, "sign-in to proxy {proxy} failed: {message}")
            }
            RouteError::Refused { proxy, status } => {
                write!(f, "proxy {proxy} refused the connection ({status})")
            }
            RouteError::Unreachable { route, message } => {
                write!(f, "{route} unreachable: {message}")
            }
        }
    }
}

struct Shared {
    resolver: Arc<Resolver>,
    credentials: RwLock<Option<ProxyCredentials>>,
    expected_auth: String,
    last_error: Mutex<Option<RouteError>>,
    last_route: Mutex<Option<String>>,
    /// Sign-in schemes that failed on each proxy, so later connections skip them.
    failed_schemes: Mutex<HashMap<ProxyServer, Vec<&'static str>>>,
}

pub struct Bridge {
    address: SocketAddr,
    secret: String,
    shared: Arc<Shared>,
    task: JoinHandle<()>,
}

impl Bridge {
    pub async fn start(resolver: Arc<Resolver>) -> std::io::Result<Bridge> {
        let listener = TcpListener::bind(("127.0.0.1", 0)).await?;
        let address = listener.local_addr()?;
        let mut bytes = [0u8; 24];
        rand::rng().fill_bytes(&mut bytes);
        let secret = bytes.iter().map(|b| format!("{b:02x}")).collect::<String>();
        let credentials = resolver.configured_credentials();
        let shared = Arc::new(Shared {
            resolver,
            credentials: RwLock::new(credentials),
            expected_auth: format!("Basic {}", BASE64.encode(format!("{BRIDGE_USER}:{secret}"))),
            last_error: Mutex::new(None),
            last_route: Mutex::new(None),
            failed_schemes: Mutex::new(HashMap::new()),
        });
        let accept_shared = shared.clone();
        let task = tokio::spawn(async move {
            loop {
                let Ok((client, _)) = listener.accept().await else {
                    continue;
                };
                let shared = accept_shared.clone();
                tokio::spawn(async move {
                    if let Err(err) = serve(client, &shared).await {
                        tracing::debug!("bridge connection ended: {err}");
                    }
                });
            }
        });
        Ok(Bridge {
            address,
            secret,
            shared,
            task,
        })
    }

    /// The proxy every https request of the app should use.
    pub fn proxy(&self) -> reqwest::Proxy {
        reqwest::Proxy::https(format!("http://{}", self.address))
            .expect("loopback proxy address is valid")
            .basic_auth(BRIDGE_USER, &self.secret)
    }

    pub fn proxy_url(&self) -> Url {
        Url::parse(&format!(
            "http://{BRIDGE_USER}:{}@{}",
            self.secret, self.address
        ))
        .expect("valid url")
    }

    /// Sets the user name and password for proxies that ask for one. Kept in memory only; the app
    /// stores them in the OS keychain.
    pub fn set_credentials(&self, credentials: Option<ProxyCredentials>) {
        *self.shared.credentials.write().unwrap() = credentials;
        self.shared.failed_schemes.lock().unwrap().clear();
    }

    pub fn last_error(&self) -> Option<RouteError> {
        self.shared.last_error.lock().unwrap().clone()
    }

    /// The route the last successful connection took, such as `PROXY squid:3128 (NTLM)`.
    pub fn last_route(&self) -> Option<String> {
        self.shared.last_route.lock().unwrap().clone()
    }
}

impl Drop for Bridge {
    fn drop(&mut self) {
        self.task.abort();
    }
}

/// An HTTP client that sends https requests through the bridge and plain http (only used for
/// loopback development workspaces) directly.
pub fn client_builder(bridge: &Bridge) -> reqwest::ClientBuilder {
    reqwest::Client::builder().no_proxy().proxy(bridge.proxy())
}

async fn serve(mut client: TcpStream, shared: &Shared) -> anyhow::Result<()> {
    let (head, leftover) = read_head(&mut client).await?;
    let mut headers = [httparse::EMPTY_HEADER; 32];
    let mut request = httparse::Request::new(&mut headers);
    request.parse(&head)?;
    let authorized = request.headers.iter().any(|h| {
        h.name.eq_ignore_ascii_case("proxy-authorization")
            && h.value == shared.expected_auth.as_bytes()
    });
    if !authorized {
        client.write_all(b"HTTP/1.1 407 Proxy Authentication Required\r\nProxy-Authenticate: Basic realm=\"omni\"\r\nContent-Length: 0\r\nConnection: close\r\n\r\n").await?;
        return Ok(());
    }
    let (Some("CONNECT"), Some(target)) = (request.method, request.path) else {
        client.write_all(b"HTTP/1.1 405 Method Not Allowed\r\nContent-Length: 0\r\nConnection: close\r\n\r\n").await?;
        return Ok(());
    };
    let target = target.to_owned();
    let url = Url::parse(&format!("https://{target}/"))?;
    let Some(host) = url
        .host_str()
        .map(|h| h.trim_start_matches('[').trim_end_matches(']').to_owned())
    else {
        anyhow::bail!("bad CONNECT target {target}");
    };
    let port = url.port_or_known_default().unwrap_or(443);

    let choices = shared.resolver.resolve(&url).await;
    let mut last_error = None;
    let mut upstream = None;
    for choice in choices {
        match open_route(&choice, &host, port, shared).await {
            Ok((stream, route)) => {
                *shared.last_route.lock().unwrap() = Some(route);
                upstream = Some(stream);
                break;
            }
            Err(err) => {
                tracing::info!("route {choice} to {host}:{port} failed: {err}");
                last_error = Some(err);
            }
        }
    }
    let Some(mut upstream) = upstream else {
        let err = last_error.unwrap_or(RouteError::Unreachable {
            route: "no route".into(),
            message: "nothing to try".into(),
        });
        let body = err.to_string();
        let kind = match &err {
            RouteError::NeedsCredentials { .. } => "needs-credentials",
            RouteError::AuthFailed { .. } => "auth-failed",
            RouteError::Refused { .. } => "refused",
            RouteError::Unreachable { .. } => "unreachable",
        };
        *shared.last_error.lock().unwrap() = Some(err);
        let response = format!(
            "HTTP/1.1 502 Bad Gateway\r\nX-Omni-Route-Error: {kind}\r\nContent-Length: {}\r\nConnection: close\r\n\r\n{body}",
            body.len()
        );
        client.write_all(response.as_bytes()).await?;
        return Ok(());
    };
    *shared.last_error.lock().unwrap() = None;
    client
        .write_all(b"HTTP/1.1 200 Connection Established\r\n\r\n")
        .await?;
    if !leftover.is_empty() {
        upstream.write_all(&leftover).await?;
    }
    tokio::io::copy_bidirectional(&mut client, &mut upstream).await?;
    Ok(())
}

async fn open_route(
    choice: &ProxyChoice,
    host: &str,
    port: u16,
    shared: &Shared,
) -> Result<(TcpStream, String), RouteError> {
    match choice {
        ProxyChoice::Direct => {
            let stream = connect(host, port)
                .await
                .map_err(|message| RouteError::Unreachable {
                    route: "DIRECT".into(),
                    message,
                })?;
            Ok((stream, "DIRECT".into()))
        }
        ProxyChoice::Http(proxy) => {
            let credentials = shared.credentials.read().unwrap().clone();
            let skip = shared
                .failed_schemes
                .lock()
                .unwrap()
                .get(proxy)
                .cloned()
                .unwrap_or_default();
            let (stream, scheme, failed) =
                connect_through(proxy, host, port, credentials.as_ref(), skip).await?;
            if !failed.is_empty() {
                shared
                    .failed_schemes
                    .lock()
                    .unwrap()
                    .insert(proxy.clone(), failed);
            }
            let route = match scheme {
                Some(scheme) => format!("PROXY {proxy} ({scheme})"),
                None => format!("PROXY {proxy}"),
            };
            Ok((stream, route))
        }
        ProxyChoice::Https(proxy) | ProxyChoice::Socks(proxy) => Err(RouteError::Unreachable {
            route: choice.to_string(),
            message: format!("{proxy}: this kind of proxy isn't supported yet"),
        }),
    }
}

async fn connect(host: &str, port: u16) -> Result<TcpStream, String> {
    match timeout(CONNECT_TIMEOUT, TcpStream::connect((host, port))).await {
        Ok(Ok(stream)) => {
            let _ = stream.set_nodelay(true);
            Ok(stream)
        }
        Ok(Err(err)) => Err(err.to_string()),
        Err(_) => Err("timed out".into()),
    }
}

/// Opens a tunnel through an HTTP proxy, signing in when it asks. When a sign-in scheme fails,
/// tries the next one the proxy offers on a new connection, as browsers do.
async fn connect_through(
    proxy: &ProxyServer,
    host: &str,
    port: u16,
    credentials: Option<&ProxyCredentials>,
    mut skip: Vec<&'static str>,
) -> Result<(TcpStream, Option<&'static str>, Vec<&'static str>), RouteError> {
    let mut earlier: Option<RouteError> = None;
    loop {
        let mut failed_scheme = None;
        match tunnel(proxy, host, port, credentials, &skip, &mut failed_scheme).await {
            Ok((stream, scheme)) => return Ok((stream, scheme, skip)),
            Err(err) => match failed_scheme {
                Some(failed) if !skip.contains(&failed) && failed != "basic" => {
                    tracing::info!(
                        "{failed} sign-in to {proxy} failed, trying the next scheme: {err}"
                    );
                    skip.push(failed);
                    earlier.get_or_insert(err);
                }
                // Nothing left to try: the first failure says more than "no scheme left".
                _ => return Err(earlier.unwrap_or(err)),
            },
        }
    }
}

async fn tunnel(
    proxy: &ProxyServer,
    host: &str,
    port: u16,
    credentials: Option<&ProxyCredentials>,
    skip: &[&'static str],
    failed_scheme: &mut Option<&'static str>,
) -> Result<(TcpStream, Option<&'static str>), RouteError> {
    let unreachable = |message: String| RouteError::Unreachable {
        route: format!("PROXY {proxy}"),
        message,
    };
    let target = if host.contains(':') {
        format!("[{host}]:{port}")
    } else {
        format!("{host}:{port}")
    };
    let mut stream = connect(&proxy.host, proxy.port)
        .await
        .map_err(unreachable)?;
    let mut session: Option<AuthSession> = None;
    let mut authorization: Option<String> = None;
    for _ in 0..MAX_AUTH_ROUNDS {
        let mut request = format!(
            "CONNECT {target} HTTP/1.1\r\nHost: {target}\r\nProxy-Connection: Keep-Alive\r\n"
        );
        if let Some(value) = &authorization {
            request.push_str(&format!("Proxy-Authorization: {value}\r\n"));
        }
        request.push_str("\r\n");
        stream
            .write_all(request.as_bytes())
            .await
            .map_err(|e| unreachable(e.to_string()))?;
        let (head, leftover) = read_head(&mut stream)
            .await
            .map_err(|e| unreachable(e.to_string()))?;
        let mut headers = [httparse::EMPTY_HEADER; 64];
        let mut response = httparse::Response::new(&mut headers);
        response
            .parse(&head)
            .map_err(|e| unreachable(e.to_string()))?;
        let status = response.code.unwrap_or(0);
        if (200..300).contains(&status) {
            return Ok((stream, session.as_ref().map(AuthSession::scheme)));
        }
        if status != 407 {
            return Err(RouteError::Refused {
                proxy: proxy.clone(),
                status,
            });
        }
        let header = |name: &str| -> Vec<String> {
            response
                .headers
                .iter()
                .filter(|h| h.name.eq_ignore_ascii_case(name))
                .map(|h| String::from_utf8_lossy(h.value).into_owned())
                .collect()
        };
        let challenges = parse_challenges(header("proxy-authenticate").iter().map(String::as_str));
        let closing = header("connection")
            .iter()
            .chain(header("proxy-connection").iter())
            .any(|v| v.eq_ignore_ascii_case("close"));
        let content_length = header("content-length")
            .first()
            .and_then(|v| v.trim().parse::<usize>().ok());
        let reusable = !closing && content_length.is_some();
        if let (true, Some(length)) = (reusable, content_length) {
            drain(&mut stream, length.saturating_sub(leftover.len()))
                .await
                .map_err(|e| unreachable(e.to_string()))?;
        }
        let next = match &mut session {
            None => match AuthSession::start(&proxy.host, &challenges, credentials, skip) {
                Ok((started, value)) => {
                    session = Some(started);
                    value
                }
                Err(err) => return Err(auth_error(proxy, err)),
            },
            Some(active) => {
                *failed_scheme = Some(active.key());
                active
                    .next(&challenges)
                    .map_err(|err| auth_error(proxy, err))?
            }
        };
        if !reusable {
            if matches!(
                session,
                Some(AuthSession::Ntlm(_)) | Some(AuthSession::Negotiate(_))
            ) && authorization.is_some()
            {
                // Connection-based sign-in can't survive a closed connection mid-handshake.
                return Err(RouteError::AuthFailed {
                    proxy: proxy.clone(),
                    message: "the proxy closed the connection during sign-in".into(),
                });
            }
            stream = connect(&proxy.host, proxy.port)
                .await
                .map_err(unreachable)?;
        }
        authorization = Some(next);
    }
    Err(RouteError::AuthFailed {
        proxy: proxy.clone(),
        message: "too many sign-in rounds".into(),
    })
}

fn auth_error(proxy: &ProxyServer, err: AuthError) -> RouteError {
    match err {
        AuthError::NeedsCredentials
        | AuthError::Rejected("Basic")
        | AuthError::Rejected("NTLM") => RouteError::NeedsCredentials {
            proxy: proxy.clone(),
        },
        other => RouteError::AuthFailed {
            proxy: proxy.clone(),
            message: other.to_string(),
        },
    }
}

async fn drain(stream: &mut TcpStream, mut remaining: usize) -> std::io::Result<()> {
    let mut buffer = [0u8; 4096];
    while remaining > 0 {
        let n = stream.read(&mut buffer[..remaining.min(4096)]).await?;
        if n == 0 {
            return Ok(());
        }
        remaining -= n;
    }
    Ok(())
}

/// Reads an HTTP head. Returns it and any bytes read past it.
async fn read_head(stream: &mut TcpStream) -> anyhow::Result<(Vec<u8>, Vec<u8>)> {
    let mut buffer = Vec::with_capacity(1024);
    let mut chunk = [0u8; 2048];
    loop {
        let n = timeout(HEAD_TIMEOUT, stream.read(&mut chunk)).await??;
        if n == 0 {
            anyhow::bail!("connection closed before the headers ended");
        }
        buffer.extend_from_slice(&chunk[..n]);
        if let Some(end) = buffer.windows(4).position(|w| w == b"\r\n\r\n") {
            let leftover = buffer.split_off(end + 4);
            return Ok((buffer, leftover));
        }
        if buffer.len() > MAX_HEAD {
            anyhow::bail!("headers too large");
        }
    }
}
