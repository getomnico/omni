use anyhow::{Context, Result, bail};
use omni_connector_sdk::{OUTBOUND_HEADER, is_private_network_ip, is_public_ip};
use spider::client::Proxy;
use spider::client::dns::{Addrs, Name, Resolve, Resolving};
use spider::utils::connect::init_background_runtime;
use spider::website::Website;
use spider::{
    Client,
    reqwest::header::{HeaderMap, HeaderValue},
    url::Host,
    url::Url,
};
use std::net::{IpAddr, SocketAddr};
use tracing::warn;

use crate::config::WebSourceConfig;

/// Where requests for refused IP addresses are sent. The name never resolves, so they fail
/// before connecting to anything.
const REFUSED_PROXY: &str = "http://refused.invalid";
const REFUSED_HOST: &str = "refused.invalid";

/// Set to `false` by operators whose Omni admins mustn't reach the server's private network.
const ALLOW_PRIVATE_ENV: &str = "ALLOW_PRIVATE_ADDRESSES";

/// Keeps a crawl on the public internet, apart from the source's own site when an admin has
/// marked it as private. The pages choose the links, so without this a crawl could read other
/// machines on the private network.
///
/// Every request also has [`OUTBOUND_HEADER`], which Omni's own services refuse.
#[derive(Debug, Clone, Default)]
pub struct AddressGuard {
    private_site: Option<PrivateSite>,
    refused_by_operator: bool,
    /// The tests' websites only have loopback addresses.
    #[cfg(test)]
    allow_loopback: bool,
}

#[derive(Debug, Clone)]
struct PrivateSite {
    host: String,
    include_subdomains: bool,
}

impl PrivateSite {
    fn covers(&self, host: &str) -> bool {
        let host = normalize(host);
        let host = host.strip_prefix("www.").unwrap_or(&host);
        let site = self.host.strip_prefix("www.").unwrap_or(&self.host);
        host == site
            || (self.include_subdomains
                && site.parse::<IpAddr>().is_err()
                && host
                    .strip_suffix(site)
                    .is_some_and(|prefix| prefix.ends_with('.')))
    }
}

impl AddressGuard {
    pub fn for_source(config: &WebSourceConfig) -> Self {
        // A proxy would look up host names itself, out of reach of the checks here.
        if ["HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY"]
            .iter()
            .any(|name| {
                [name.to_string(), name.to_lowercase()]
                    .iter()
                    .any(|n| std::env::var_os(n).is_some())
            })
        {
            warn!("The web connector ignores HTTP_PROXY, HTTPS_PROXY and ALL_PROXY");
        }
        Self::new(
            config,
            std::env::var(ALLOW_PRIVATE_ENV).is_ok_and(|value| is_off(&value)),
        )
    }

    fn new(config: &WebSourceConfig, refused_by_operator: bool) -> Self {
        let host = Url::parse(&config.root_url)
            .ok()
            .and_then(|url| url.host_str().map(normalize));
        Self {
            private_site: host
                .filter(|_| config.private_network && !refused_by_operator)
                .map(|host| PrivateSite {
                    host,
                    include_subdomains: config.include_subdomains,
                }),
            refused_by_operator,
            #[cfg(test)]
            allow_loopback: false,
        }
    }

    #[cfg(test)]
    pub(crate) fn for_loopback_site(config: &WebSourceConfig) -> Self {
        let config = WebSourceConfig {
            private_network: true,
            ..config.clone()
        };
        Self {
            allow_loopback: true,
            ..Self::new(&config, false)
        }
    }

    /// Whether the crawl may connect to `host` at `ip`.
    fn allows(&self, host: &str, ip: IpAddr) -> bool {
        #[cfg(test)]
        let private = is_private_network_ip(ip) || (self.allow_loopback && ip.is_loopback());
        #[cfg(not(test))]
        let private = is_private_network_ip(ip);
        is_public_ip(ip) || (private && self.private_site.as_ref().is_some_and(|s| s.covers(host)))
    }

    fn refusal(&self, host: &str, ip: IpAddr) -> String {
        if !is_private_network_ip(ip) {
            format!("{host} has an address that Omni never crawls, such as the server's own")
        } else if self.refused_by_operator {
            format!("{host} has a private address, which this Omni server doesn't allow")
        } else {
            format!(
                "{host} has a private address. If it's your own internal site, an admin can turn \
                 on \"This site is on a private network\" in the source's settings"
            )
        }
    }

    async fn resolve_host(&self, host: &str) -> Result<Vec<SocketAddr>> {
        if host == REFUSED_HOST {
            bail!("The address is private");
        }
        let addrs: Vec<SocketAddr> = tokio::net::lookup_host((host, 0))
            .await
            .with_context(|| format!("Could not find the address of {host}"))?
            .collect();
        if addrs.is_empty() {
            bail!("Could not find the address of {host}");
        }
        if let Some(addr) = addrs.iter().find(|addr| !self.allows(host, addr.ip())) {
            bail!(self.refusal(host, addr.ip()));
        }
        Ok(addrs)
    }

    fn refuses_ip(&self, ip: IpAddr) -> bool {
        !self.allows(&ip.to_string(), ip)
    }

    /// Fails early with a message the user can act on. The client checks every request again.
    pub async fn check_url(&self, url: &str) -> Result<()> {
        let url = Url::parse(url).with_context(|| format!("{url} is not a valid URL"))?;
        if !matches!(url.scheme(), "http" | "https") {
            bail!("The website URL must start with http:// or https://");
        }
        match url.host() {
            Some(Host::Domain(host)) => self.resolve_host(host).await.map(|_| ()),
            Some(host) => match host_ip(&host) {
                Some(ip) if self.refuses_ip(ip) => bail!(self.refusal(&ip.to_string(), ip)),
                _ => Ok(()),
            },
            None => bail!("The website URL has no host"),
        }
    }

    /// Builds the client for a crawl. Host names are checked as they're looked up, so the address
    /// checked is the one connected to, on redirects too. URLs with an IP address skip the
    /// lookup, so those go through a proxy rule instead.
    pub fn build_client(&self, website: &mut Website) -> Result<Client> {
        // The client's connections run on this. A crawl starts it, but later than this.
        init_background_runtime();
        website.configure_headers();
        let guard = self.clone();
        website
            .configure_http_client_builder()
            .default_headers(HeaderMap::from_iter([(
                OUTBOUND_HEADER.parse()?,
                HeaderValue::from_static("1"),
            )]))
            .dns_resolver(self.clone())
            .proxy(Proxy::custom(move |url| {
                let ip = host_ip(&url.host()?)?;
                guard.refuses_ip(ip).then_some(REFUSED_PROXY)
            }))
            .build()
            .context("Failed to build the crawl client")
    }
}

impl Resolve for AddressGuard {
    fn resolve(&self, name: Name) -> Resolving {
        let guard = self.clone();
        Box::pin(async move {
            let addrs = guard.resolve_host(name.as_str()).await?;
            Ok(Box::new(addrs.into_iter()) as Addrs)
        })
    }
}

fn is_off(value: &str) -> bool {
    ["false", "0", "no", "off"].contains(&value.trim().to_ascii_lowercase().as_str())
}

fn host_ip<S>(host: &Host<S>) -> Option<IpAddr> {
    match host {
        Host::Ipv4(ip) => Some(IpAddr::V4(*ip)),
        Host::Ipv6(ip) => Some(IpAddr::V6(*ip)),
        Host::Domain(_) => None,
    }
}

/// Without the brackets of an IPv6 address, so it can be compared with a parsed one.
fn normalize(host: &str) -> String {
    host.trim_matches(['[', ']'])
        .trim_end_matches('.')
        .to_ascii_lowercase()
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::crawl::SpiderPageSource;
    use crate::sync::PageSource;
    use axum::http::{StatusCode, Uri, header};
    use axum::response::IntoResponse;
    use axum::{Router, extract::State};
    use std::sync::{Arc, Mutex};
    use tokio::sync::mpsc;

    type Hits = Arc<Mutex<Vec<String>>>;

    /// A website whose pages, redirect and sitemap all point at `internal`.
    async fn serve(internal: String) -> (u16, Hits) {
        async fn handle(
            State((internal, hits)): State<(String, Hits)>,
            uri: Uri,
        ) -> axum::response::Response {
            hits.lock().unwrap().push(uri.path().to_string());
            match uri.path() {
                "/" => (
                    [(header::CONTENT_TYPE, "text/html")],
                    format!(
                        "<html><body><a href=\"/page\">p</a><a href=\"/moved\">m</a>\
                         <a href=\"{internal}/link\">i</a></body></html>"
                    ),
                )
                    .into_response(),
                "/page" => (
                    [(header::CONTENT_TYPE, "text/html")],
                    "<html><body>page</body></html>",
                )
                    .into_response(),
                "/moved" => (
                    StatusCode::FOUND,
                    [(header::LOCATION, format!("{internal}/redirect"))],
                )
                    .into_response(),
                "/sitemap.xml" => (
                    [(header::CONTENT_TYPE, "application/xml")],
                    format!(
                        "<?xml version=\"1.0\" encoding=\"UTF-8\"?>\
                         <urlset xmlns=\"http://www.sitemaps.org/schemas/sitemap/0.9\">\
                         <url><loc>{internal}/sitemap</loc></url></urlset>"
                    ),
                )
                    .into_response(),
                _ => StatusCode::NOT_FOUND.into_response(),
            }
        }

        let hits = Hits::default();
        let app = Router::new()
            .fallback(handle)
            .with_state((internal, hits.clone()));
        let listener = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
        let port = listener.local_addr().unwrap().port();
        tokio::spawn(async move { axum::serve(listener, app).await.unwrap() });
        (port, hits)
    }

    fn source(root_url: &str, private_network: bool) -> WebSourceConfig {
        WebSourceConfig::from_json(&serde_json::json!({
            "root_url": root_url,
            "respect_robots_txt": false,
            "include_subdomains": true,
            "private_network": private_network,
        }))
        .unwrap()
    }

    fn private_guard(root_url: &str) -> AddressGuard {
        AddressGuard::for_loopback_site(&source(root_url, true))
    }

    async fn crawl(guard: Option<AddressGuard>, root_url: String) -> Result<usize> {
        let config = source(&root_url, false);
        let (tx, mut rx) = mpsc::channel(32);
        let drain = tokio::spawn(async move { while rx.recv().await.is_some() {} });
        let result = SpiderPageSource { guard }.crawl(&config, &[], tx).await;
        drain.await.unwrap();
        result.map(|r| r.pages_crawled)
    }

    #[test]
    fn operator_values_that_refuse_private_addresses() {
        assert!(
            ["false", " False ", "0", "no", "off"]
                .into_iter()
                .all(is_off)
        );
        assert!(!["", "true", "1"].into_iter().any(is_off));
    }

    #[tokio::test]
    async fn refuses_a_private_root_url() {
        let (port, hits) = serve(String::new()).await;
        for host in ["127.0.0.1", "localhost", "[::1]", "2130706433", "0x7f.1"] {
            let error = crawl(None, format!("http://{host}:{port}/"))
                .await
                .unwrap_err();
            assert!(error.to_string().contains("never crawls"), "{error}");
        }
        assert!(hits.lock().unwrap().is_empty());
    }

    #[tokio::test]
    async fn crawls_a_private_site_but_not_the_other_private_addresses_it_points_to() {
        let (internal_port, internal_hits) = serve(String::new()).await;
        let (port, hits) = serve(format!("http://127.0.0.1:{internal_port}")).await;

        let root_url = format!("http://localhost:{port}/");
        crawl(Some(private_guard(&root_url)), root_url)
            .await
            .unwrap();

        let hits = hits.lock().unwrap();
        assert!(hits.contains(&"/page".to_string()), "{hits:?}");
        assert!(hits.contains(&"/moved".to_string()), "{hits:?}");
        assert!(internal_hits.lock().unwrap().is_empty());
    }

    #[tokio::test]
    async fn the_client_refuses_private_addresses_itself() {
        let (port, hits) = serve(String::new()).await;
        let mut website = Website::new("https://example.com");
        let client = AddressGuard::default().build_client(&mut website).unwrap();
        for host in ["127.0.0.1", "localhost"] {
            let sent = client.get(format!("http://{host}:{port}/")).send().await;
            assert!(sent.is_err(), "{host} was reached");
        }
        assert!(hits.lock().unwrap().is_empty());

        for host in ["127.0.0.1", "localhost"] {
            let url = format!("http://{host}:{port}/");
            let client = private_guard(&url).build_client(&mut website).unwrap();
            let sent = client.get(url).send().await;
            assert!(sent.is_ok(), "{host} was refused");
        }
    }

    #[tokio::test]
    async fn omni_services_refuse_a_crawl() {
        let hits = Hits::default();
        let seen = hits.clone();
        let app = Router::new()
            .fallback(move || async move {
                seen.lock().unwrap().push("reached".to_string());
                "stored credential"
            })
            .layer(axum::middleware::from_fn(shared::net::refuse_outbound));
        let listener = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
        let service = format!("http://localhost:{}", listener.local_addr().unwrap().port());
        tokio::spawn(async move { axum::serve(listener, app).await.unwrap() });

        let url = format!("{service}/sdk/credentials/x");
        let client = private_guard(&url)
            .build_client(&mut Website::new(&url))
            .unwrap();
        let response = client.get(&url).send().await.unwrap();
        assert_eq!(response.status().as_u16(), 403);
        assert!(hits.lock().unwrap().is_empty());
    }

    #[test]
    fn a_private_site_covers_only_its_own_host() {
        let lan: IpAddr = "10.0.0.5".parse().unwrap();
        let allows = |root: &str, subdomains: bool, host: &str| {
            let mut config = source(root, true);
            config.include_subdomains = subdomains;
            AddressGuard::new(&config, false).allows(host, lan)
        };
        assert!(allows(
            "http://wiki.corp.example/a",
            false,
            "WIKI.corp.example."
        ));
        assert!(allows("http://corp.example/", false, "www.corp.example"));
        assert!(allows("http://www.corp.example/", false, "corp.example"));
        assert!(!allows("http://corp.example/", false, "hr.corp.example"));
        assert!(allows("http://corp.example/", true, "hr.corp.example"));
        assert!(!allows("http://corp.example/", true, "evilcorp.example"));
        assert!(allows("http://10.0.0.5:8080/", true, "10.0.0.5"));
        assert!(!allows("http://10.0.0.6/", true, "10.0.0.5"));
        assert!(allows("http://[fd12::1]/", false, "fd12::1"));
    }

    #[test]
    fn private_sites_need_the_setting_and_the_operator() {
        let lan: IpAddr = "10.0.0.5".parse().unwrap();
        let url = "http://wiki.corp.example/";
        for (marked, refused, allowed, message) in [
            (true, false, true, ""),
            (false, false, false, "an admin can turn on"),
            (true, true, false, "this Omni server doesn't allow"),
        ] {
            let guard = AddressGuard::new(&source(url, marked), refused);
            assert_eq!(guard.allows("wiki.corp.example", lan), allowed);
            assert!(guard.refusal("wiki.corp.example", lan).contains(message));
        }
        let guard = AddressGuard::new(&source(url, true), false);
        for ip in ["127.0.0.1", "169.254.169.254", "fd00:ec2::254"] {
            assert!(
                !guard.allows("wiki.corp.example", ip.parse().unwrap()),
                "{ip}"
            );
        }
    }
}
