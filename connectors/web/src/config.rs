use anyhow::{Context, Result};
use serde::{Deserialize, Serialize};
use spider::configuration::{SpiderCloudConfig, SpiderCloudMode};
use spider::website::Website;

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct WebSourceConfig {
    pub root_url: String,
    #[serde(default = "default_max_depth")]
    pub max_depth: usize,
    #[serde(default = "default_max_pages")]
    pub max_pages: usize,
    #[serde(default = "default_respect_robots")]
    pub respect_robots_txt: bool,
    #[serde(default)]
    pub user_agent: Option<String>,
    #[serde(default)]
    pub blacklist_patterns: Vec<String>,
    #[serde(default)]
    pub include_subdomains: bool,
    /// Whether the site may have a private address. Only admins can set this.
    #[serde(default)]
    pub private_network: bool,
}

fn default_max_depth() -> usize {
    10
}

fn default_max_pages() -> usize {
    10_000
}

fn default_respect_robots() -> bool {
    true
}

/// Parse a `SPIDER_CLOUD_MODE` value.
///
/// Defaults to [`SpiderCloudMode::Smart`] for anything unrecognized so a typo
/// degrades to the most reliable mode instead of failing a sync. `Smart`
/// proxies every request and automatically escalates to the unblocker API when
/// bot protection is detected.
fn parse_spider_cloud_mode(mode: &str) -> SpiderCloudMode {
    match mode.trim().to_ascii_lowercase().as_str() {
        "proxy" => SpiderCloudMode::Proxy,
        "api" => SpiderCloudMode::Api,
        "unblocker" => SpiderCloudMode::Unblocker,
        "fallback" => SpiderCloudMode::Fallback,
        _ => SpiderCloudMode::Smart,
    }
}

/// Process-wide Spider Cloud config, resolved from the environment exactly once.
///
/// The environment is fixed at startup (`dotenv` runs in `main`), so this is
/// read on the first crawl and reused afterwards — no per-crawl `env::var`
/// lock and allocation.
static SPIDER_CLOUD: std::sync::OnceLock<Option<SpiderCloudConfig>> = std::sync::OnceLock::new();

/// Resolved Spider Cloud config, or `None` when the integration is not enabled.
fn spider_cloud() -> Option<&'static SpiderCloudConfig> {
    SPIDER_CLOUD.get_or_init(spider_cloud_from_env).as_ref()
}

/// Build a [`SpiderCloudConfig`] from the environment.
///
/// Returns `None` unless `SPIDER_CLOUD_API_KEY` is set to a non-empty value,
/// which keeps crawling on the existing direct-fetch path by default.
fn spider_cloud_from_env() -> Option<SpiderCloudConfig> {
    let api_key = std::env::var("SPIDER_CLOUD_API_KEY").ok()?;
    let api_key = api_key.trim();

    if api_key.is_empty() {
        return None;
    }

    let mode = std::env::var("SPIDER_CLOUD_MODE").unwrap_or_default();
    let mut cloud = SpiderCloudConfig::new(api_key).with_mode(parse_spider_cloud_mode(&mode));

    if let Ok(api_url) = std::env::var("SPIDER_CLOUD_API_URL") {
        if !api_url.trim().is_empty() {
            cloud = cloud.with_api_url(api_url.trim());
        }
    }

    Some(cloud)
}

/// Operator-set limits that override a source's own crawl settings, so a
/// hosted plan can bound what users configure.
#[derive(Debug, Clone, Copy, Default, PartialEq, Eq)]
pub struct CrawlCaps {
    pub force_robots_txt: bool,
    pub max_pages: Option<usize>,
    pub max_depth: Option<usize>,
}

static CRAWL_CAPS: std::sync::OnceLock<CrawlCaps> = std::sync::OnceLock::new();

fn crawl_caps() -> CrawlCaps {
    *CRAWL_CAPS.get_or_init(|| CrawlCaps {
        force_robots_txt: env_flag("WEB_CONNECTOR_FORCE_ROBOTS_TXT"),
        max_pages: env_cap("WEB_CONNECTOR_MAX_PAGES_CAP"),
        max_depth: env_cap("WEB_CONNECTOR_MAX_DEPTH_CAP"),
    })
}

fn env_flag(name: &str) -> bool {
    std::env::var(name)
        .map(|v| matches!(v.trim().to_ascii_lowercase().as_str(), "1" | "true" | "yes"))
        .unwrap_or(false)
}

/// A cap that is unset, empty or not a positive integer is ignored.
fn env_cap(name: &str) -> Option<usize> {
    std::env::var(name)
        .ok()?
        .trim()
        .parse::<usize>()
        .ok()
        .filter(|n| *n > 0)
}

impl WebSourceConfig {
    /// The robots.txt, page and depth settings a crawl will use, after caps.
    /// A `max_pages` of 0 means unlimited, so a page cap replaces it.
    pub fn effective_limits(&self, caps: CrawlCaps) -> (bool, usize, usize) {
        let respect_robots = self.respect_robots_txt || caps.force_robots_txt;
        let max_pages = match caps.max_pages {
            Some(cap) if self.max_pages == 0 => cap,
            Some(cap) => self.max_pages.min(cap),
            None => self.max_pages,
        };
        // Spider also treats a depth of 0 as unlimited.
        let max_depth = match caps.max_depth {
            Some(cap) if self.max_depth == 0 => cap,
            Some(cap) => self.max_depth.min(cap),
            None => self.max_depth,
        };
        (respect_robots, max_pages, max_depth)
    }

    /// The most pages a crawl may fetch.
    pub fn page_limit(&self) -> usize {
        match self.effective_limits(crawl_caps()) {
            (_, 0, _) => usize::MAX,
            (_, max_pages, _) => max_pages,
        }
    }

    pub fn from_json(config: &serde_json::Value) -> Result<Self> {
        serde_json::from_value(config.clone()).context("Failed to parse web source configuration")
    }

    pub fn build_spider_website(&self) -> Result<Website> {
        let mut website = Website::new(&self.root_url);
        let (respect_robots, max_pages, max_depth) = self.effective_limits(crawl_caps());

        website
            .with_respect_robots_txt(respect_robots)
            .with_subdomains(self.include_subdomains)
            .with_depth(max_depth)
            // Spider treats a limit of 0 as unlimited, matching `max_pages: 0`.
            .with_limit(max_pages.min(u32::MAX as usize) as u32)
            .with_delay(300);

        if let Some(user_agent) = &self.user_agent {
            website.with_user_agent(Some(user_agent.as_str()));
        }

        if !self.blacklist_patterns.is_empty() {
            for pattern in &self.blacklist_patterns {
                website.with_blacklist_url(Some(vec![pattern.as_str().into()]));
            }
        }

        // Opt-in only: without SPIDER_CLOUD_API_KEY this is a no-op and the
        // crawl uses the same direct-fetch path as before.
        // A private site isn't reachable from there, and its URLs shouldn't leave the network.
        if let Some(cloud) = spider_cloud().filter(|_| !self.private_network) {
            tracing::info!(
                "Spider Cloud enabled ({:?}) for {}",
                cloud.mode,
                self.root_url
            );
            website.with_spider_cloud_config(cloud.clone());
        }

        Ok(website)
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;
    use spider::CaseInsensitiveString;

    #[test]
    fn test_parse_minimal_config() {
        let config = json!({
            "root_url": "https://example.com"
        });

        let web_config = WebSourceConfig::from_json(&config).unwrap();
        assert_eq!(web_config.root_url, "https://example.com");
        assert_eq!(web_config.max_depth, 10);
        assert_eq!(web_config.max_pages, 10_000);
        assert!(web_config.respect_robots_txt);
        assert!(!web_config.include_subdomains);
    }

    #[test]
    fn test_parse_full_config() {
        let config = json!({
            "root_url": "https://docs.example.com",
            "max_depth": 5,
            "max_pages": 1000,
            "respect_robots_txt": false,
            "user_agent": "MyBot/1.0",
            "blacklist_patterns": ["/admin", "/api"],
            "include_subdomains": true
        });

        let web_config = WebSourceConfig::from_json(&config).unwrap();
        assert_eq!(web_config.root_url, "https://docs.example.com");
        assert_eq!(web_config.max_depth, 5);
        assert_eq!(web_config.max_pages, 1000);
        assert!(!web_config.respect_robots_txt);
        assert_eq!(web_config.user_agent, Some("MyBot/1.0".to_string()));
        assert_eq!(web_config.blacklist_patterns.len(), 2);
        assert!(web_config.include_subdomains);
    }

    #[test]
    fn test_build_spider_website() {
        let config = WebSourceConfig {
            root_url: "https://example.com".to_string(),
            max_depth: 5,
            max_pages: 1000,
            respect_robots_txt: true,
            user_agent: Some("TestBot/1.0".to_string()),
            blacklist_patterns: vec!["/admin".to_string()],
            include_subdomains: false,
            private_network: false,
        };

        let website = config.build_spider_website();
        assert!(website.is_ok());
    }

    #[test]
    fn test_caps_override_source_settings() {
        let config = WebSourceConfig {
            root_url: "https://example.com".to_string(),
            max_depth: 8,
            max_pages: 0,
            respect_robots_txt: false,
            user_agent: None,
            blacklist_patterns: vec![],
            include_subdomains: false,
            private_network: false,
        };
        let caps = CrawlCaps {
            force_robots_txt: true,
            max_pages: Some(100),
            max_depth: Some(3),
        };
        assert_eq!(config.effective_limits(caps), (true, 100, 3));
        let unlimited_depth = WebSourceConfig {
            max_depth: 0,
            ..config.clone()
        };
        assert_eq!(unlimited_depth.effective_limits(caps), (true, 100, 3));
        assert_eq!(config.effective_limits(CrawlCaps::default()), (false, 0, 8));

        let small = WebSourceConfig {
            max_pages: 20,
            max_depth: 2,
            ..config
        };
        assert_eq!(small.effective_limits(caps), (true, 20, 2));
    }

    #[test]
    fn test_max_pages_is_applied_as_crawl_limit() {
        let config = WebSourceConfig {
            root_url: "https://example.com".to_string(),
            max_depth: 5,
            max_pages: 42,
            respect_robots_txt: true,
            user_agent: None,
            blacklist_patterns: vec![],
            include_subdomains: false,
            private_network: false,
        };

        let website = config.build_spider_website().unwrap();
        let budget = website
            .configuration
            .budget
            .as_ref()
            .expect("max_pages should configure a crawl budget");

        assert_eq!(budget.get(&CaseInsensitiveString::from("*")), Some(&42));
    }

    #[test]
    fn test_parse_spider_cloud_mode() {
        assert_eq!(parse_spider_cloud_mode("proxy"), SpiderCloudMode::Proxy);
        assert_eq!(parse_spider_cloud_mode("api"), SpiderCloudMode::Api);
        assert_eq!(
            parse_spider_cloud_mode("unblocker"),
            SpiderCloudMode::Unblocker
        );
        assert_eq!(
            parse_spider_cloud_mode("fallback"),
            SpiderCloudMode::Fallback
        );
        assert_eq!(parse_spider_cloud_mode("smart"), SpiderCloudMode::Smart);
        assert_eq!(parse_spider_cloud_mode(" SMART "), SpiderCloudMode::Smart);

        // Unrecognized values degrade to the most reliable mode.
        assert_eq!(parse_spider_cloud_mode(""), SpiderCloudMode::Smart);
        assert_eq!(parse_spider_cloud_mode("nonsense"), SpiderCloudMode::Smart);
    }
}
