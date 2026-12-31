use std::env;
use std::fs;
use std::path::Path;
use std::process;
use url::Url;

#[derive(Debug, Clone)]
pub struct DatabaseConfig {
    pub database_url: String,
    pub max_connections: u32,
    pub acquire_timeout_seconds: u64,
    pub require_ssl: bool,
}

#[derive(Debug, Clone)]
pub struct RedisConfig {
    pub redis_url: String,
}

#[derive(Debug, Clone)]
pub struct SearcherConfig {
    pub database: DatabaseConfig,
    pub redis: RedisConfig,
    pub port: u16,
    pub ai_service_url: String,
    pub rrf_k: f32,
    pub semantic_search_timeout_ms: u64,
    pub rag_context_window: i32,
    pub recency_boost_weight: f32,
    pub recency_half_life_days: f32,
}

#[derive(Debug, Clone)]
pub struct IndexerConfig {
    pub database: DatabaseConfig,
    pub redis: RedisConfig,
    pub port: u16,
    pub ai_service_url: String,
}

fn get_required_env(key: &str) -> String {
    env::var(key).unwrap_or_else(|_| {
        eprintln!("ERROR: Required environment variable '{}' is not set", key);
        eprintln!("Please set this variable in your .env file or environment");
        process::exit(1);
    })
}

fn get_optional_env(key: &str, default: &str) -> String {
    env::var(key).unwrap_or_else(|_| default.to_string())
}

fn parse_port(port_str: &str, var_name: &str) -> u16 {
    port_str.parse::<u16>().unwrap_or_else(|_| {
        eprintln!(
            "ERROR: Invalid port number in '{}': '{}'",
            var_name, port_str
        );
        eprintln!("Port must be a number between 1 and 65535");
        process::exit(1);
    })
}

fn validate_url(url: &str, var_name: &str) -> String {
    if url.is_empty() {
        eprintln!("ERROR: Environment variable '{}' cannot be empty", var_name);
        process::exit(1);
    }

    if !url.starts_with("http://")
        && !url.starts_with("https://")
        && !url.starts_with("redis://")
        && !url.starts_with("postgresql://")
    {
        eprintln!("ERROR: Invalid URL format in '{}': '{}'", var_name, url);
        eprintln!("URL must start with http://, https://, redis://, or postgresql://");
        process::exit(1);
    }

    url.to_string()
}

/// Reads a part of the database login from its environment variable, or else from the file with
/// the same name in `DATABASE_LOGIN_DIR`, where the migrator saves the login for the services.
fn get_database_login(name: &str) -> String {
    let dir = match env::var("DATABASE_LOGIN_DIR") {
        Ok(dir) if env::var(name).map_or(true, |value| value.trim().is_empty()) => dir,
        _ => return get_required_env(name),
    };
    let path = Path::new(&dir).join(name);
    match fs::read_to_string(&path) {
        Ok(value) if !value.trim().is_empty() => value.trim().to_string(),
        Ok(_) => {
            eprintln!("ERROR: '{}' is empty", path.display());
            process::exit(1);
        }
        Err(e) => {
            eprintln!("ERROR: Failed to read '{}': {}", path.display(), e);
            process::exit(1);
        }
    }
}

impl DatabaseConfig {
    pub fn from_env() -> Self {
        let database_host = get_required_env("DATABASE_HOST");
        let database_username = get_database_login("DATABASE_USERNAME");
        let database_name = get_required_env("DATABASE_NAME");
        let database_password = get_database_login("DATABASE_PASSWORD");
        let database_port = get_optional_env("DATABASE_PORT", "5432");

        let port = parse_port(&database_port, "DATABASE_PORT");

        // Check if SSL should be required
        let require_ssl = get_optional_env("DATABASE_SSL", "false")
            .parse::<bool>()
            .unwrap_or(false);

        // Construct base URL
        let base_url = format!(
            "postgresql://{}:{}@{}:{}/{}",
            database_username, database_password, database_host, port, database_name
        );

        // Parse URL and add SSL parameter if required
        let mut url = Url::parse(&base_url).unwrap_or_else(|e| {
            eprintln!("ERROR: Failed to parse database URL: {}", e);
            eprintln!("URL: {}", base_url);
            process::exit(1);
        });

        if require_ssl {
            url.query_pairs_mut().append_pair("sslmode", "require");
        }

        let database_url = url.to_string();

        let max_connections_str = get_optional_env("DB_MAX_CONNECTIONS", "10");
        let max_connections = max_connections_str.parse::<u32>().unwrap_or_else(|_| {
            eprintln!(
                "ERROR: Invalid max connections in 'DB_MAX_CONNECTIONS': '{}'",
                max_connections_str
            );
            eprintln!("Must be a positive number");
            process::exit(1);
        });

        let acquire_timeout_str = get_optional_env("DB_ACQUIRE_TIMEOUT_SECONDS", "3");
        let acquire_timeout_seconds = acquire_timeout_str.parse::<u64>().unwrap_or_else(|_| {
            eprintln!(
                "ERROR: Invalid timeout in 'DB_ACQUIRE_TIMEOUT_SECONDS': '{}'",
                acquire_timeout_str
            );
            eprintln!("Must be a positive number");
            process::exit(1);
        });

        Self {
            database_url,
            max_connections,
            acquire_timeout_seconds,
            require_ssl,
        }
    }
}

impl RedisConfig {
    pub fn from_env() -> Self {
        let redis_url = get_required_env("REDIS_URL");
        let redis_url = validate_url(&redis_url, "REDIS_URL");

        Self { redis_url }
    }
}

impl SearcherConfig {
    pub fn from_env() -> Self {
        let database = DatabaseConfig::from_env();
        let redis = RedisConfig::from_env();

        let port_str = get_required_env("PORT");
        let port = parse_port(&port_str, "PORT");

        let ai_service_url = get_required_env("AI_SERVICE_URL");
        let ai_service_url = validate_url(&ai_service_url, "AI_SERVICE_URL");

        let rrf_k = get_optional_env("RRF_K", "60.0")
            .parse::<f32>()
            .unwrap_or_else(|_| {
                eprintln!("ERROR: Invalid value for RRF_K");
                eprintln!("Must be a positive float");
                process::exit(1);
            });

        let semantic_search_timeout_ms = get_optional_env("SEMANTIC_SEARCH_TIMEOUT_MS", "5000")
            .parse::<u64>()
            .unwrap_or_else(|_| {
                eprintln!("ERROR: Invalid value for SEMANTIC_SEARCH_TIMEOUT_MS");
                eprintln!("Must be a positive integer");
                process::exit(1);
            });

        let rag_context_window = get_optional_env("RAG_CONTEXT_WINDOW", "2")
            .parse::<i32>()
            .unwrap_or_else(|_| {
                eprintln!("ERROR: Invalid value for RAG_CONTEXT_WINDOW");
                eprintln!("Must be a positive integer");
                process::exit(1);
            });

        let recency_boost_weight = get_optional_env("RECENCY_BOOST_WEIGHT", "0.2")
            .parse::<f32>()
            .unwrap_or_else(|_| {
                eprintln!("ERROR: Invalid value for RECENCY_BOOST_WEIGHT");
                eprintln!("Must be a non-negative float");
                process::exit(1);
            });

        let recency_half_life_days = get_optional_env("RECENCY_HALF_LIFE_DAYS", "30.0")
            .parse::<f32>()
            .unwrap_or_else(|_| {
                eprintln!("ERROR: Invalid value for RECENCY_HALF_LIFE_DAYS");
                eprintln!("Must be a positive float");
                process::exit(1);
            });

        Self {
            database,
            redis,
            port,
            ai_service_url,
            rrf_k,
            semantic_search_timeout_ms,
            rag_context_window,
            recency_boost_weight,
            recency_half_life_days,
        }
    }
}

impl IndexerConfig {
    pub fn from_env() -> Self {
        let database = DatabaseConfig::from_env();
        let redis = RedisConfig::from_env();

        let port_str = get_required_env("PORT");
        let port = parse_port(&port_str, "PORT");

        let ai_service_url = get_required_env("AI_SERVICE_URL");
        let ai_service_url = validate_url(&ai_service_url, "AI_SERVICE_URL");

        Self {
            database,
            redis,
            port,
            ai_service_url,
        }
    }
}
