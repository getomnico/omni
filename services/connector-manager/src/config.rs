use shared::{DatabaseConfig, RedisConfig};
use std::env;
use std::process;
use tracing::warn;

const DEFAULT_SCHEDULER_INTERVAL_SECONDS: u64 = 30;

/// Every deployment passes `SCHEDULER_POLL_INTERVAL_SECONDS`, which used to be ignored in favour of
/// `SCHEDULER_INTERVAL_SECONDS`. The old name still wins, for installs that set it by hand.
fn scheduler_interval_seconds(get: impl Fn(&str) -> Option<String>) -> u64 {
    for name in [
        "SCHEDULER_INTERVAL_SECONDS",
        "SCHEDULER_POLL_INTERVAL_SECONDS",
    ] {
        let Some(value) = get(name) else { continue };
        match value.trim().parse::<u64>() {
            Ok(seconds) if seconds > 0 => return seconds,
            _ => warn!("Ignoring {name}={value:?}: it must be a whole number of seconds above 0"),
        }
    }
    DEFAULT_SCHEDULER_INTERVAL_SECONDS
}

#[derive(Debug, Clone)]
pub struct ConnectorManagerConfig {
    pub database: DatabaseConfig,
    pub redis: RedisConfig,
    pub port: u16,
    pub ai_service_url: String,
    pub max_concurrent_syncs: usize,
    pub max_concurrent_syncs_per_type: usize,
    pub scheduler_interval_seconds: u64,
    pub stale_sync_timeout_minutes: u64,
    pub extraction_concurrency: usize,
    pub extraction_retry_after_seconds: u64,
    pub sync_backoff_base_seconds: i64,
    pub sync_backoff_max_seconds: i64,
    pub sync_max_consecutive_failures: i32,
    pub connector_demand_url: Option<String>,
}

impl ConnectorManagerConfig {
    pub fn from_env() -> Self {
        let database = DatabaseConfig::from_env();
        let redis = RedisConfig::from_env();

        let port_str = env::var("PORT").unwrap_or_else(|_| "8090".to_string());
        let port = port_str.parse::<u16>().unwrap_or_else(|_| {
            eprintln!("ERROR: Invalid port number in 'PORT': '{}'", port_str);
            process::exit(1);
        });

        // Content extraction runs in the AI service.
        let ai_service_url = env::var("AI_SERVICE_URL")
            .ok()
            .map(|url| url.trim().to_string())
            .filter(|url| !url.is_empty())
            .unwrap_or_else(|| {
                eprintln!("ERROR: Required environment variable 'AI_SERVICE_URL' is not set");
                process::exit(1);
            });

        let max_concurrent_syncs = env::var("MAX_CONCURRENT_SYNCS")
            .unwrap_or_else(|_| "10".to_string())
            .parse::<usize>()
            .unwrap_or(10);

        let max_concurrent_syncs_per_type = env::var("MAX_CONCURRENT_SYNCS_PER_TYPE")
            .unwrap_or_else(|_| "3".to_string())
            .parse::<usize>()
            .unwrap_or(3);

        let scheduler_interval_seconds = scheduler_interval_seconds(|name| env::var(name).ok());

        let stale_sync_timeout_minutes = env::var("STALE_SYNC_TIMEOUT_MINUTES")
            .unwrap_or_else(|_| "60".to_string())
            .parse::<u64>()
            .unwrap_or(10);

        let extraction_concurrency = env::var("EXTRACTION_CONCURRENCY")
            .unwrap_or_else(|_| "2".to_string())
            .parse::<usize>()
            .unwrap_or(2)
            .max(1);

        let extraction_retry_after_seconds = env::var("EXTRACTION_RETRY_AFTER_SECONDS")
            .unwrap_or_else(|_| "30".to_string())
            .parse::<u64>()
            .unwrap_or(30);

        let sync_backoff_base_seconds = env::var("SYNC_BACKOFF_BASE_SECONDS")
            .unwrap_or_else(|_| "30".to_string())
            .parse::<i64>()
            .unwrap_or(30);

        let sync_backoff_max_seconds = env::var("SYNC_BACKOFF_MAX_SECONDS")
            .unwrap_or_else(|_| "3600".to_string())
            .parse::<i64>()
            .unwrap_or(3600);

        let sync_max_consecutive_failures = env::var("SYNC_MAX_CONSECUTIVE_FAILURES")
            .unwrap_or_else(|_| "10".to_string())
            .parse::<i32>()
            .unwrap_or(10);

        let connector_demand_url = env::var("CONNECTOR_DEMAND_URL")
            .ok()
            .map(|url| url.trim().to_string())
            .filter(|url| !url.is_empty());

        Self {
            database,
            redis,
            port,
            ai_service_url,
            max_concurrent_syncs,
            max_concurrent_syncs_per_type,
            scheduler_interval_seconds,
            stale_sync_timeout_minutes,
            extraction_concurrency,
            extraction_retry_after_seconds,
            sync_backoff_base_seconds,
            sync_backoff_max_seconds,
            sync_max_consecutive_failures,
            connector_demand_url,
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn interval(vars: &[(&str, &str)]) -> u64 {
        scheduler_interval_seconds(|name| {
            vars.iter()
                .find(|(key, _)| *key == name)
                .map(|(_, value)| value.to_string())
        })
    }

    #[test]
    fn scheduler_interval_comes_from_the_setting_deployments_pass() {
        assert_eq!(interval(&[("SCHEDULER_POLL_INTERVAL_SECONDS", "90")]), 90);
        assert_eq!(interval(&[]), 30);
    }

    #[test]
    fn old_scheduler_interval_name_wins() {
        let vars = [
            ("SCHEDULER_POLL_INTERVAL_SECONDS", "60"),
            ("SCHEDULER_INTERVAL_SECONDS", "3600"),
        ];
        assert_eq!(interval(&vars), 3600);
    }

    #[test]
    fn unusable_scheduler_intervals_are_ignored() {
        for value in ["0", "", "-5", "1m"] {
            assert_eq!(interval(&[("SCHEDULER_POLL_INTERVAL_SECONDS", value)]), 30);
        }
    }
}
