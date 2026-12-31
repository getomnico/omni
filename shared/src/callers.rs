//! Secrets that Omni's services use to prove who they are when they call each other.
//! `services/ai/callers.py` and `web/src/lib/server/service-secret.ts` read the same ones.

use anyhow::{Context, Result, bail};
use axum::{
    extract::{Request, State},
    http::{HeaderMap, StatusCode},
    middleware::Next,
    response::{IntoResponse, Response},
};
use sha2::{Digest, Sha256};
use std::{env, fs, path::Path, sync::Arc};

pub const CALLER_SECRET_HEADER: &str = "omni-caller-secret";
const SECRETS_DIR_ENV: &str = "SERVICE_SECRETS_DIR";
const MIN_SECRET_LENGTH: usize = 32;

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Service {
    Web,
    Ai,
    Searcher,
    ConnectorManager,
}

impl Service {
    fn env_name(self) -> &'static str {
        match self {
            Service::Web => "WEB_SERVICE_SECRET",
            Service::Ai => "AI_SERVICE_SECRET",
            Service::Searcher => "SEARCHER_SERVICE_SECRET",
            Service::ConnectorManager => "CONNECTOR_MANAGER_SERVICE_SECRET",
        }
    }

    /// Reads this service's secret.
    pub fn secret_from_env(self) -> Result<String> {
        read_secret(self.env_name())
    }
}

/// Reads a secret from its environment variable, or else from the file with the same name in
/// `SERVICE_SECRETS_DIR`.
pub fn read_secret(name: &str) -> Result<String> {
    let value = match env::var(name).ok().filter(|v| !v.trim().is_empty()) {
        Some(value) => value,
        None => {
            let dir = env::var(SECRETS_DIR_ENV)
                .with_context(|| format!("{name} or {SECRETS_DIR_ENV} must be set"))?;
            let path = Path::new(&dir).join(name);
            fs::read_to_string(&path)
                .with_context(|| format!("Failed to read {}", path.display()))?
        }
    };
    let value = value.trim();
    if value.len() < MIN_SECRET_LENGTH {
        bail!("{name} must have at least {MIN_SECRET_LENGTH} characters");
    }
    Ok(value.to_string())
}

/// The services that may call this one.
#[derive(Clone)]
pub struct Callers(Arc<Vec<(Service, [u8; 32])>>);

impl Callers {
    pub fn new<'a>(secrets: impl IntoIterator<Item = (Service, &'a str)>) -> Self {
        Self(Arc::new(
            secrets
                .into_iter()
                .map(|(service, secret)| (service, digest(secret.as_bytes())))
                .collect(),
        ))
    }

    pub fn from_env(services: &[Service]) -> Result<Self> {
        let mut secrets = Vec::with_capacity(services.len());
        for service in services {
            secrets.push((*service, service.secret_from_env()?));
        }
        Ok(Self::new(
            secrets.iter().map(|(service, s)| (*service, s.as_str())),
        ))
    }

    pub fn identify(&self, headers: &HeaderMap) -> Option<Service> {
        // Comparing digests keeps the time taken from revealing how much of a secret matched.
        let presented = digest(headers.get(CALLER_SECRET_HEADER)?.as_bytes());
        self.0
            .iter()
            .find(|(_, expected)| *expected == presented)
            .map(|(service, _)| *service)
    }
}

pub fn digest(value: &[u8]) -> [u8; 32] {
    Sha256::digest(value).into()
}

#[derive(Clone)]
pub struct AllowedCallers {
    pub callers: Callers,
    pub allowed: &'static [Service],
}

/// Refuses callers that aren't allowed, and passes the caller on as an `Extension<Service>`.
pub async fn require_caller(
    State(state): State<AllowedCallers>,
    mut request: Request,
    next: Next,
) -> Response {
    let Some(service) = state.callers.identify(request.headers()) else {
        return StatusCode::UNAUTHORIZED.into_response();
    };
    if !state.allowed.contains(&service) {
        return StatusCode::FORBIDDEN.into_response();
    }
    request.extensions_mut().insert(service);
    next.run(request).await
}

#[cfg(test)]
mod tests {
    use super::*;

    const WEB: &str = "web-secret-web-secret-web-secret-1";
    const AI: &str = "ai-secret-ai-secret-ai-secret-ai-1";

    #[test]
    fn identifies_only_known_secrets() {
        let callers = Callers::new([(Service::Web, WEB), (Service::Ai, AI)]);
        let with = |value: &str| {
            let mut headers = HeaderMap::new();
            headers.insert(CALLER_SECRET_HEADER, value.parse().unwrap());
            callers.identify(&headers)
        };
        assert_eq!(with(WEB), Some(Service::Web));
        assert_eq!(with(AI), Some(Service::Ai));
        assert_eq!(with(""), None);
        assert_eq!(with(&WEB[..WEB.len() - 1]), None);
        assert_eq!(callers.identify(&HeaderMap::new()), None);
    }
}
