//! Networking for the desktop app's own requests (the device channel and updates), with the same
//! proxy support a browser has: OS proxy settings, PAC scripts, and proxy sign-in with Basic,
//! NTLM and Negotiate (Kerberos).
//!
//! Requests go through [`Bridge`], a small CONNECT proxy on loopback that only the app can use.
//! It finds the right upstream proxy for each host and signs in to it, and the app's HTTP client
//! only ever talks to the bridge. TLS runs end to end through the tunnel and is checked against
//! the OS certificate store, so TLS-inspecting proxies work when their CA is installed.

pub mod auth;
pub mod bridge;
#[cfg(unix)]
mod gssapi;
pub mod pac;
pub mod resolver;
pub mod settings;
pub mod sse;
#[cfg(windows)]
mod winsspi;

pub use bridge::Bridge;
pub use resolver::Resolver;

#[derive(Debug, Clone, PartialEq, Eq, Hash)]
pub struct ProxyServer {
    pub host: String,
    pub port: u16,
}

impl ProxyServer {
    /// Parses `host`, `host:port` or `[v6]:port`, with an optional `http://` prefix.
    pub fn parse(text: &str, default_port: u16) -> Option<ProxyServer> {
        let text = text.trim();
        let text = text.split_once("://").map(|(_, rest)| rest).unwrap_or(text);
        let text = text.trim_end_matches('/');
        if text.is_empty() {
            return None;
        }
        if let Some(rest) = text.strip_prefix('[') {
            let (host, after) = rest.split_once(']')?;
            let port = match after.strip_prefix(':') {
                Some(port) => port.parse().ok()?,
                None => default_port,
            };
            return Some(ProxyServer {
                host: host.to_owned(),
                port,
            });
        }
        match text.rsplit_once(':') {
            Some((host, port)) => Some(ProxyServer {
                host: host.to_owned(),
                port: port.parse().ok()?,
            }),
            None => Some(ProxyServer {
                host: text.to_owned(),
                port: default_port,
            }),
        }
    }

    pub fn authority(&self) -> String {
        if self.host.contains(':') {
            format!("[{}]:{}", self.host, self.port)
        } else {
            format!("{}:{}", self.host, self.port)
        }
    }
}

impl std::fmt::Display for ProxyServer {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.write_str(&self.authority())
    }
}

/// One way to reach a host, in the order a PAC script or the settings list them.
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum ProxyChoice {
    Direct,
    Http(ProxyServer),
    /// A proxy reached over TLS. Rare; not supported yet, so it's skipped.
    Https(ProxyServer),
    /// A SOCKS proxy. Not supported yet, so it's skipped.
    Socks(ProxyServer),
}

impl std::fmt::Display for ProxyChoice {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        match self {
            ProxyChoice::Direct => f.write_str("DIRECT"),
            ProxyChoice::Http(server) => write!(f, "PROXY {server}"),
            ProxyChoice::Https(server) => write!(f, "HTTPS {server}"),
            ProxyChoice::Socks(server) => write!(f, "SOCKS {server}"),
        }
    }
}

/// A user name and password for proxy sign-in, for Basic and for NTLM outside Windows. On
/// Windows, NTLM and Negotiate use the signed-in user and need none.
#[derive(Clone, PartialEq, Eq)]
pub struct ProxyCredentials {
    /// `user`, `DOMAIN\user` or `user@domain`.
    pub username: String,
    pub password: String,
}

impl std::fmt::Debug for ProxyCredentials {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.debug_struct("ProxyCredentials")
            .field("username", &self.username)
            .finish_non_exhaustive()
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn parses_proxy_servers() {
        assert_eq!(
            ProxyServer::parse("proxy:3128", 80),
            Some(ProxyServer {
                host: "proxy".into(),
                port: 3128
            })
        );
        assert_eq!(
            ProxyServer::parse("http://proxy/", 80),
            Some(ProxyServer {
                host: "proxy".into(),
                port: 80
            })
        );
        assert_eq!(
            ProxyServer::parse("[::1]:8080", 80),
            Some(ProxyServer {
                host: "::1".into(),
                port: 8080
            })
        );
        assert_eq!(ProxyServer::parse("", 80), None);
        assert_eq!(ProxyServer::parse("proxy:notaport", 80), None);
    }
}
