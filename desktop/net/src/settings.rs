//! Reads the user's proxy settings: environment variables first, then the OS settings.

use url::Url;

use crate::{ProxyCredentials, ProxyServer};

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum ProxyConfig {
    Direct,
    Manual(ManualProxies),
    Pac(Url),
    /// Find a PAC script on the network (WPAD).
    AutoDetect,
}

#[derive(Debug, Clone, PartialEq, Eq, Default)]
pub struct ManualProxies {
    pub http: Option<ProxyServer>,
    pub https: Option<ProxyServer>,
    pub socks: Option<ProxyServer>,
    /// Host patterns that go direct, such as `*.corp.example`, `.corp.example` or `10.0.0.0/8`.
    pub bypass: Vec<String>,
    /// Credentials written into a proxy URL, such as `http://user:pass@proxy:3128`.
    pub credentials: Option<ProxyCredentials>,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct SystemProxy {
    pub config: ProxyConfig,
    /// Where the settings came from, for the app's network diagnostics.
    pub source: &'static str,
}

pub fn read() -> SystemProxy {
    if let Some(manual) = from_env(&|name| std::env::var(name).ok()) {
        return SystemProxy {
            config: ProxyConfig::Manual(manual),
            source: "environment",
        };
    }
    os::read()
}

type Lookup<'a> = &'a dyn Fn(&str) -> Option<String>;

fn env_value(lookup: Lookup, names: &[&str]) -> Option<String> {
    names
        .iter()
        .find_map(|name| lookup(name))
        .filter(|value| !value.trim().is_empty())
}

pub(crate) fn from_env(lookup: Lookup) -> Option<ManualProxies> {
    let https = env_value(lookup, &["HTTPS_PROXY", "https_proxy"]);
    let http = env_value(lookup, &["HTTP_PROXY", "http_proxy"]);
    let all = env_value(lookup, &["ALL_PROXY", "all_proxy"]);
    if https.is_none() && http.is_none() && all.is_none() {
        return None;
    }
    let mut manual = ManualProxies::default();
    let mut take = |value: &str| -> Option<(ProxyServer, bool)> {
        let url = if value.contains("://") {
            Url::parse(value).ok()?
        } else {
            Url::parse(&format!("http://{value}")).ok()?
        };
        if !url.username().is_empty() && manual.credentials.is_none() {
            manual.credentials = Some(ProxyCredentials {
                username: percent_decode(url.username()),
                password: percent_decode(url.password().unwrap_or("")),
            });
        }
        let socks = url.scheme().starts_with("socks");
        let port = url.port().unwrap_or(if socks { 1080 } else { 80 });
        Some((
            ProxyServer {
                host: url.host_str()?.to_owned(),
                port,
            },
            socks,
        ))
    };
    if let Some((server, socks)) = https.as_deref().and_then(&mut take) {
        if socks {
            manual.socks = Some(server)
        } else {
            manual.https = Some(server)
        }
    }
    if let Some((server, socks)) = http.as_deref().and_then(&mut take) {
        if socks {
            manual.socks = Some(server)
        } else {
            manual.http = Some(server)
        }
    }
    if let Some((server, socks)) = all.as_deref().and_then(&mut take) {
        if socks {
            manual.socks.get_or_insert(server);
        } else {
            manual.https.get_or_insert(server.clone());
            manual.http.get_or_insert(server);
        }
    }
    if let Some(no_proxy) = env_value(lookup, &["NO_PROXY", "no_proxy"]) {
        manual.bypass = no_proxy
            .split(',')
            .map(|s| s.trim().to_owned())
            .filter(|s| !s.is_empty())
            .collect();
    }
    Some(manual)
}

fn percent_decode(value: &str) -> String {
    let bytes = value.as_bytes();
    let mut out = Vec::with_capacity(bytes.len());
    let mut i = 0;
    while i < bytes.len() {
        if bytes[i] == b'%'
            && i + 2 < bytes.len()
            && let Ok(byte) = u8::from_str_radix(&value[i + 1..i + 3], 16)
        {
            out.push(byte);
            i += 3;
            continue;
        }
        out.push(bytes[i]);
        i += 1;
    }
    String::from_utf8_lossy(&out).into_owned()
}

/// Whether `host` matches a bypass list entry. Handles `*` wildcards, leading-dot suffixes,
/// `<local>` (plain host names), `host:port` (port ignored) and IPv4 CIDR ranges.
pub fn bypassed(host: &str, bypass: &[String]) -> bool {
    let host = host
        .trim_start_matches('[')
        .trim_end_matches(']')
        .to_ascii_lowercase();
    if host == "localhost" || host.ends_with(".localhost") || host == "127.0.0.1" || host == "::1" {
        return true;
    }
    bypass.iter().any(|entry| {
        let entry = entry.trim().to_ascii_lowercase();
        if entry == "*" {
            return true;
        }
        if entry == "<local>" {
            return !host.contains('.');
        }
        if let Some((network, bits)) = entry.split_once('/') {
            return in_cidr(&host, network, bits);
        }
        let entry = match entry.rsplit_once(':') {
            Some((name, port))
                if port.chars().all(|c| c.is_ascii_digit()) && !name.contains(':') =>
            {
                name.to_owned()
            }
            _ => entry,
        };
        if let Some(suffix) = entry.strip_prefix("*.") {
            return host == suffix || host.ends_with(&format!(".{suffix}"));
        }
        if let Some(suffix) = entry.strip_prefix('.') {
            return host == suffix || host.ends_with(&format!(".{suffix}"));
        }
        if entry.contains('*') {
            return wildcard(&entry, &host);
        }
        host == entry || host.ends_with(&format!(".{entry}"))
    })
}

fn in_cidr(host: &str, network: &str, bits: &str) -> bool {
    let (Ok(host), Ok(network), Ok(bits)) = (
        host.parse::<std::net::Ipv4Addr>(),
        network.parse::<std::net::Ipv4Addr>(),
        bits.parse::<u32>(),
    ) else {
        return false;
    };
    if bits > 32 {
        return false;
    }
    let mask = if bits == 0 {
        0
    } else {
        u32::MAX << (32 - bits)
    };
    u32::from(host) & mask == u32::from(network) & mask
}

fn wildcard(pattern: &str, text: &str) -> bool {
    let parts: Vec<&str> = pattern.split('*').collect();
    let mut rest = text;
    for (i, part) in parts.iter().enumerate() {
        if i == 0 {
            let Some(stripped) = rest.strip_prefix(part) else {
                return false;
            };
            rest = stripped;
        } else if i == parts.len() - 1 {
            return rest.ends_with(part);
        } else {
            let Some(at) = rest.find(part) else {
                return false;
            };
            rest = &rest[at + part.len()..];
        }
    }
    rest.is_empty()
}

#[cfg(target_os = "linux")]
mod os {
    use std::process::Command;

    use super::{ManualProxies, ProxyConfig, SystemProxy};
    use crate::ProxyServer;
    use url::Url;

    pub fn read() -> SystemProxy {
        let desktop = std::env::var("XDG_CURRENT_DESKTOP")
            .unwrap_or_default()
            .to_ascii_uppercase();
        if desktop.contains("KDE")
            && let Some(config) = kde()
        {
            return SystemProxy {
                config,
                source: "KDE settings",
            };
        }
        if let Some(config) = gnome() {
            return SystemProxy {
                config,
                source: "GNOME settings",
            };
        }
        SystemProxy {
            config: ProxyConfig::Direct,
            source: "none",
        }
    }

    fn gsettings(schema: &str, key: &str) -> Option<String> {
        let output = Command::new("gsettings")
            .args(["get", schema, key])
            .output()
            .ok()?;
        if !output.status.success() {
            return None;
        }
        Some(String::from_utf8_lossy(&output.stdout).trim().to_owned())
    }

    fn unquote(value: &str) -> String {
        value.trim().trim_matches('\'').to_owned()
    }

    fn gnome() -> Option<ProxyConfig> {
        let mode = unquote(&gsettings("org.gnome.system.proxy", "mode")?);
        match mode.as_str() {
            "manual" => {
                let server = |schema: &str| -> Option<ProxyServer> {
                    let host = unquote(&gsettings(schema, "host")?);
                    let port: u16 = gsettings(schema, "port")?.parse().ok()?;
                    (!host.is_empty() && port != 0).then_some(ProxyServer { host, port })
                };
                let bypass = gsettings("org.gnome.system.proxy", "ignore-hosts")
                    .map(|list| parse_gvariant_strings(&list))
                    .unwrap_or_default();
                Some(ProxyConfig::Manual(ManualProxies {
                    http: server("org.gnome.system.proxy.http"),
                    https: server("org.gnome.system.proxy.https"),
                    socks: server("org.gnome.system.proxy.socks"),
                    bypass,
                    credentials: None,
                }))
            }
            "auto" => {
                let url = unquote(&gsettings("org.gnome.system.proxy", "autoconfig-url")?);
                match Url::parse(&url) {
                    Ok(url) => Some(ProxyConfig::Pac(url)),
                    Err(_) => Some(ProxyConfig::AutoDetect),
                }
            }
            "none" => Some(ProxyConfig::Direct),
            _ => None,
        }
    }

    /// Parses a GVariant string array as printed by gsettings: `['a', 'b']`.
    fn parse_gvariant_strings(value: &str) -> Vec<String> {
        value
            .trim()
            .trim_start_matches("@as")
            .trim()
            .trim_start_matches('[')
            .trim_end_matches(']')
            .split(',')
            .map(|item| item.trim().trim_matches('\'').to_owned())
            .filter(|item| !item.is_empty())
            .collect()
    }

    fn kde() -> Option<ProxyConfig> {
        let home = std::env::var("XDG_CONFIG_HOME")
            .map(std::path::PathBuf::from)
            .or_else(|_| {
                std::env::var("HOME").map(|home| std::path::Path::new(&home).join(".config"))
            })
            .ok()?;
        let text = std::fs::read_to_string(home.join("kioslaverc")).ok()?;
        let mut in_section = false;
        let mut values = std::collections::HashMap::new();
        for line in text.lines() {
            let line = line.trim();
            if line.starts_with('[') {
                in_section = line == "[Proxy Settings]";
                continue;
            }
            if in_section && let Some((key, value)) = line.split_once('=') {
                values.insert(key.trim().to_owned(), value.trim().to_owned());
            }
        }
        let server = |key: &str| -> Option<ProxyServer> {
            let value = values.get(key)?;
            // KDE writes "http://host port" or "http://host:port".
            let (address, port) = match value.rsplit_once(' ') {
                Some((address, port)) => (address.to_owned(), port.parse().ok()),
                None => (value.clone(), None),
            };
            let url = Url::parse(&address).ok()?;
            Some(ProxyServer {
                host: url.host_str()?.to_owned(),
                port: port.or(url.port()).unwrap_or(8080),
            })
        };
        match values.get("ProxyType").map(String::as_str) {
            Some("1") => Some(ProxyConfig::Manual(ManualProxies {
                http: server("httpProxy"),
                https: server("httpsProxy"),
                socks: server("socksProxy"),
                bypass: values
                    .get("NoProxyFor")
                    .map(|list| {
                        list.split(',')
                            .map(|s| s.trim().to_owned())
                            .filter(|s| !s.is_empty())
                            .collect()
                    })
                    .unwrap_or_default(),
                credentials: None,
            })),
            Some("2") => values
                .get("Proxy Config Script")
                .and_then(|url| Url::parse(url).ok())
                .map(ProxyConfig::Pac),
            Some("3") => Some(ProxyConfig::AutoDetect),
            Some("0") => Some(ProxyConfig::Direct),
            _ => None,
        }
    }

    #[cfg(test)]
    mod tests {
        use super::parse_gvariant_strings;

        #[test]
        fn parses_gsettings_lists() {
            assert_eq!(
                parse_gvariant_strings("['localhost', '127.0.0.0/8', '::1']"),
                vec!["localhost", "127.0.0.0/8", "::1"]
            );
            assert!(parse_gvariant_strings("@as []").is_empty());
        }
    }
}

#[cfg(windows)]
mod os {
    use std::ptr;

    use url::Url;
    use windows_sys::Win32::Foundation::GlobalFree;
    use windows_sys::Win32::Networking::WinHttp::{
        WINHTTP_AUTO_DETECT_TYPE_DHCP, WINHTTP_AUTO_DETECT_TYPE_DNS_A,
        WINHTTP_CURRENT_USER_IE_PROXY_CONFIG, WinHttpDetectAutoProxyConfigUrl,
        WinHttpGetIEProxyConfigForCurrentUser,
    };

    use super::{ManualProxies, ProxyConfig, SystemProxy};
    use crate::ProxyServer;

    unsafe fn take_wide(ptr: *mut u16) -> Option<String> {
        if ptr.is_null() {
            return None;
        }
        let mut len = 0;
        while unsafe { *ptr.add(len) } != 0 {
            len += 1;
        }
        let value = String::from_utf16_lossy(unsafe { std::slice::from_raw_parts(ptr, len) });
        unsafe { GlobalFree(ptr as _) };
        Some(value)
    }

    pub fn read() -> SystemProxy {
        let mut config: WINHTTP_CURRENT_USER_IE_PROXY_CONFIG = unsafe { std::mem::zeroed() };
        if unsafe { WinHttpGetIEProxyConfigForCurrentUser(&mut config) } == 0 {
            return SystemProxy {
                config: ProxyConfig::Direct,
                source: "none",
            };
        }
        let auto_config = unsafe { take_wide(config.lpszAutoConfigUrl) };
        let proxy = unsafe { take_wide(config.lpszProxy) };
        let bypass = unsafe { take_wide(config.lpszProxyBypass) };
        let source = "Windows settings";
        if let Some(url) = auto_config.and_then(|url| Url::parse(&url).ok()) {
            return SystemProxy {
                config: ProxyConfig::Pac(url),
                source,
            };
        }
        if let Some(proxy) = proxy {
            return SystemProxy {
                config: ProxyConfig::Manual(parse_proxy_list(&proxy, bypass.as_deref())),
                source,
            };
        }
        if config.fAutoDetect != 0 {
            return SystemProxy {
                config: ProxyConfig::AutoDetect,
                source,
            };
        }
        SystemProxy {
            config: ProxyConfig::Direct,
            source,
        }
    }

    /// Finds the WPAD script address the way Windows does, over DHCP and DNS.
    pub fn detect_pac_url() -> Option<Url> {
        let mut url: *mut u16 = ptr::null_mut();
        let ok = unsafe {
            WinHttpDetectAutoProxyConfigUrl(
                WINHTTP_AUTO_DETECT_TYPE_DHCP | WINHTTP_AUTO_DETECT_TYPE_DNS_A,
                &mut url,
            )
        };
        if ok == 0 {
            return None;
        }
        unsafe { take_wide(url) }.and_then(|url| Url::parse(&url).ok())
    }

    /// Parses `host:port` or `http=h:p;https=h:p;socks=h:p`.
    fn parse_proxy_list(proxy: &str, bypass: Option<&str>) -> ManualProxies {
        let mut manual = ManualProxies::default();
        for entry in proxy.split([';', ' ']).filter(|e| !e.is_empty()) {
            match entry.split_once('=') {
                Some(("http", server)) => manual.http = ProxyServer::parse(server, 80),
                Some(("https", server)) => manual.https = ProxyServer::parse(server, 80),
                Some(("socks", server)) => manual.socks = ProxyServer::parse(server, 1080),
                Some(_) => {}
                None => {
                    let server = ProxyServer::parse(entry, 80);
                    manual.http = server.clone();
                    manual.https = server;
                }
            }
        }
        manual.bypass = bypass
            .map(|list| {
                list.split([';', ' '])
                    .map(str::to_owned)
                    .filter(|s| !s.is_empty())
                    .collect()
            })
            .unwrap_or_default();
        manual
    }
}

#[cfg(target_os = "macos")]
mod os {
    use core_foundation::array::CFArray;
    use core_foundation::base::TCFType;
    use core_foundation::number::CFNumber;
    use core_foundation::string::CFString;
    use system_configuration::dynamic_store::SCDynamicStoreBuilder;
    use url::Url;

    use super::{ManualProxies, ProxyConfig, SystemProxy};
    use crate::ProxyServer;

    pub fn read() -> SystemProxy {
        let source = "macOS settings";
        let Some(proxies) = SCDynamicStoreBuilder::new("omni-desktop")
            .build()
            .and_then(|store| store.get_proxies())
        else {
            return SystemProxy {
                config: ProxyConfig::Direct,
                source: "none",
            };
        };
        let number = |key: &str| -> Option<i64> {
            proxies
                .find(CFString::new(key))
                .and_then(|v| v.downcast::<CFNumber>())
                .and_then(|n| n.to_i64())
        };
        let string = |key: &str| -> Option<String> {
            proxies
                .find(CFString::new(key))
                .and_then(|v| v.downcast::<CFString>())
                .map(|s| s.to_string())
        };
        if number("ProxyAutoConfigEnable") == Some(1) {
            if let Some(url) = string("ProxyAutoConfigURLString").and_then(|u| Url::parse(&u).ok())
            {
                return SystemProxy {
                    config: ProxyConfig::Pac(url),
                    source,
                };
            }
        }
        let server = |enable: &str, host: &str, port: &str| -> Option<ProxyServer> {
            if number(enable) != Some(1) {
                return None;
            }
            Some(ProxyServer {
                host: string(host)?,
                port: u16::try_from(number(port)?).ok()?,
            })
        };
        let manual = ManualProxies {
            http: server("HTTPEnable", "HTTPProxy", "HTTPPort"),
            https: server("HTTPSEnable", "HTTPSProxy", "HTTPSPort"),
            socks: server("SOCKSEnable", "SOCKSProxy", "SOCKSPort"),
            bypass: {
                let mut list: Vec<String> = proxies
                    .find(CFString::new("ExceptionsList"))
                    .and_then(|v| v.downcast::<CFArray>())
                    .map(|array| {
                        array
                            .iter()
                            .filter_map(|item| {
                                let item = unsafe { CFString::wrap_under_get_rule(*item as _) };
                                Some(item.to_string())
                            })
                            .collect()
                    })
                    .unwrap_or_default();
                if number("ExcludeSimpleHostnames") == Some(1) {
                    list.push("<local>".into());
                }
                list
            },
            credentials: None,
        };
        if manual.http.is_some() || manual.https.is_some() || manual.socks.is_some() {
            return SystemProxy {
                config: ProxyConfig::Manual(manual),
                source,
            };
        }
        if number("ProxyAutoDiscoveryEnable") == Some(1) {
            return SystemProxy {
                config: ProxyConfig::AutoDetect,
                source,
            };
        }
        SystemProxy {
            config: ProxyConfig::Direct,
            source,
        }
    }
}

#[cfg(not(windows))]
pub fn detect_pac_url() -> Option<Url> {
    // Without the OS's WPAD support, try the conventional DNS name.
    Url::parse("http://wpad/wpad.dat").ok()
}

#[cfg(windows)]
pub use os::detect_pac_url;

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn reads_env_proxies() {
        let env = |name: &str| match name {
            "HTTPS_PROXY" => Some("http://alice:p%40ss@proxy.corp:3128".to_owned()),
            "NO_PROXY" => Some("localhost, .corp.example,10.0.0.0/8".to_owned()),
            _ => None,
        };
        let manual = from_env(&env).unwrap();
        assert_eq!(
            manual.https,
            Some(ProxyServer {
                host: "proxy.corp".into(),
                port: 3128
            })
        );
        assert_eq!(manual.http, None);
        assert_eq!(
            manual.credentials,
            Some(ProxyCredentials {
                username: "alice".into(),
                password: "p@ss".into()
            })
        );
        assert_eq!(
            manual.bypass,
            vec!["localhost", ".corp.example", "10.0.0.0/8"]
        );
        assert!(from_env(&|_| None).is_none());
    }

    #[test]
    fn matches_bypass_entries() {
        let list: Vec<String> = [
            "*.corp.example",
            ".lab",
            "10.0.0.0/8",
            "<local>",
            "exact.host:443",
            "build-*.ci",
        ]
        .map(String::from)
        .to_vec();
        assert!(bypassed("a.corp.example", &list));
        assert!(bypassed("x.y.lab", &list));
        assert!(bypassed("10.4.5.6", &list));
        assert!(bypassed("intranet", &list));
        assert!(bypassed("exact.host", &list));
        assert!(bypassed("build-7.ci", &list));
        assert!(bypassed("localhost", &[]));
        assert!(!bypassed("acme.getomni.co", &list));
        assert!(!bypassed("11.0.0.1", &list));
    }
}
