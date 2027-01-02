//! HTTP client for a server that an Omni admin listed and that users connect to with their own
//! login.

use std::net::{IpAddr, SocketAddr};

use anyhow::{Context, Result, bail};
use reqwest::dns::{Addrs, Name, Resolve, Resolving};
use reqwest::header::{HeaderMap, HeaderValue};
use reqwest::{Client, ClientBuilder, Proxy, Url, redirect};
use shared::net::{
    OUTBOUND_HEADER, is_private_network_ip, is_public_ip, private_addresses_refused,
};
use url::{Host, Origin};

/// Where refused requests go. The name never resolves, so they fail before connecting.
const REFUSED_PROXY: &str = "http://refused.invalid";

/// Builds a client that only reaches `server_url`'s own scheme, host and port, on redirects and
/// for links in responses too, so the login never goes to another server.
///
/// The server may have a private address, unless the operator refuses those. It is never this
/// machine or a cloud metadata service. The address is checked as the name is looked up, so the
/// one checked is the one connected to.
pub fn user_server_client(server_url: &str) -> Result<ClientBuilder> {
    build(server_url, private_addresses_refused(), false)
}

fn build(server_url: &str, private_refused: bool, allow_loopback: bool) -> Result<ClientBuilder> {
    let url = Url::parse(server_url).context("The server address is not a valid URL")?;
    if !matches!(url.scheme(), "http" | "https") {
        bail!("The server address must start with http:// or https://");
    }
    let guard = Guard {
        host: url
            .host_str()
            .context("The server address has no host")?
            .to_string(),
        private_refused,
        allow_loopback,
    };
    if let Some(ip) = host_ip(&url) {
        guard.check(ip)?;
    }

    let origin = url.origin();
    let redirect_origin = origin.clone();
    Ok(Client::builder()
        .default_headers(HeaderMap::from_iter([(
            OUTBOUND_HEADER.parse()?,
            HeaderValue::from_static("1"),
        )]))
        .dns_resolver(std::sync::Arc::new(guard))
        // Also the reason that HTTP_PROXY and HTTPS_PROXY aren't used: a proxy would look up the
        // name itself, out of reach of the check.
        .proxy(Proxy::custom(move |url| {
            (!same_server(url, &origin)).then_some(REFUSED_PROXY)
        }))
        .redirect(redirect::Policy::custom(move |attempt| {
            if attempt.previous().len() > 10 {
                attempt.error("too many redirects")
            } else if same_server(attempt.url(), &redirect_origin) {
                attempt.follow()
            } else {
                attempt.error("the server redirects to another server")
            }
        })))
}

fn same_server(url: &Url, origin: &Origin) -> bool {
    url.origin() == *origin
}

fn host_ip(url: &Url) -> Option<IpAddr> {
    match url.host()? {
        Host::Ipv4(ip) => Some(ip.into()),
        Host::Ipv6(ip) => Some(ip.into()),
        Host::Domain(_) => None,
    }
}

struct Guard {
    host: String,
    private_refused: bool,
    allow_loopback: bool,
}

impl Guard {
    fn check(&self, ip: IpAddr) -> Result<()> {
        if is_public_ip(ip) || (self.allow_loopback && ip.is_loopback()) {
            return Ok(());
        }
        if !is_private_network_ip(ip) {
            bail!("{} has an address that Omni never connects to", self.host);
        }
        if self.private_refused {
            bail!(
                "{} has a private address, which this Omni server doesn't allow",
                self.host
            );
        }
        Ok(())
    }
}

impl Resolve for Guard {
    fn resolve(&self, name: Name) -> Resolving {
        let host = self.host.clone();
        let guard = Guard {
            host: host.clone(),
            ..*self
        };
        Box::pin(async move {
            if !name.as_str().eq_ignore_ascii_case(&host) {
                return Err(format!("{} is not the connected server", name.as_str()).into());
            }
            let addrs: Vec<SocketAddr> =
                tokio::net::lookup_host((host.as_str(), 0)).await?.collect();
            for addr in &addrs {
                guard.check(addr.ip())?;
            }
            Ok(Box::new(addrs.into_iter()) as Addrs)
        })
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use axum::http::{HeaderMap as RequestHeaders, StatusCode, Uri, header};
    use axum::response::{IntoResponse, Response};
    use axum::{Router, extract::State};
    use std::sync::{Arc, Mutex};

    type Hits = Arc<Mutex<Vec<String>>>;

    /// Redirects `/moved/<url>` to the URL after it.
    async fn serve() -> (u16, Hits) {
        async fn handle(State(hits): State<Hits>, uri: Uri, headers: RequestHeaders) -> Response {
            assert!(headers.contains_key(OUTBOUND_HEADER));
            hits.lock().unwrap().push(uri.path().to_string());
            match uri.path().strip_prefix("/moved/") {
                Some(target) => {
                    (StatusCode::FOUND, [(header::LOCATION, target.to_string())]).into_response()
                }
                None => StatusCode::OK.into_response(),
            }
        }
        let hits = Hits::default();
        let app = Router::new().fallback(handle).with_state(hits.clone());
        let listener = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
        let port = listener.local_addr().unwrap().port();
        tokio::spawn(async move { axum::serve(listener, app).await.unwrap() });
        (port, hits)
    }

    #[tokio::test]
    async fn only_reaches_the_connected_server() {
        let (port, hits) = serve().await;
        let (other_port, other_hits) = serve().await;
        let server = format!("http://localhost:{port}");
        let client = build(&server, false, true).unwrap().build().unwrap();

        let ok = client.get(format!("{server}/file")).send().await.unwrap();
        assert_eq!(ok.status(), StatusCode::OK.as_u16());
        let same = format!("{server}/moved/{server}/inside");
        assert!(client.get(same).send().await.is_ok());

        for url in [
            format!("http://localhost:{other_port}/file"),
            format!("http://127.0.0.1:{other_port}/file"),
            format!("http://127.0.0.1:{port}/other-name"),
            format!("{server}/moved/http://localhost:{other_port}/redirect"),
            format!("{server}/moved/http://127.0.0.1:{other_port}/redirect"),
        ] {
            assert!(client.get(&url).send().await.is_err(), "{url}");
        }
        assert!(other_hits.lock().unwrap().is_empty());
        assert!(!hits.lock().unwrap().contains(&"/other-name".to_string()));
    }

    #[tokio::test]
    async fn never_connects_to_this_machine() {
        let (port, hits) = serve().await;
        for host in ["127.0.0.1", "[::1]", "2130706433", "169.254.169.254"] {
            assert!(user_server_client(&format!("http://{host}:{port}")).is_err());
        }
        let server = format!("http://localhost:{port}");
        let client = user_server_client(&server).unwrap().build().unwrap();
        assert!(client.get(server).send().await.is_err());
        assert!(hits.lock().unwrap().is_empty());
    }

    #[test]
    fn private_servers_depend_on_the_operator() {
        for (server, refused, allowed) in [
            ("http://10.0.0.5", false, true),
            ("http://10.0.0.5", true, false),
            ("https://8.8.8.8", true, true),
        ] {
            assert_eq!(build(server, refused, false).is_ok(), allowed, "{server}");
        }
        assert!(build("ftp://files.example.com", false, false).is_err());
    }
}
