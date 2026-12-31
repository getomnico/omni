//! Checks which connector is calling the `/sdk` routes, and what it may touch.
//!
//! A connector's secret is computed from one key and the connector's id, so the connector
//! manager needs no list of secrets. Compose, Helm and Terraform compute the same values,
//! and an admin gets the secret of a connector they add with `connector-secret <id>`.

use std::sync::Arc;

use anyhow::{Result, bail};
use axum::{
    extract::{Request, State},
    middleware::Next,
    response::{IntoResponse, Response},
};
use sha2::{Digest, Sha256};
use shared::callers::{CALLER_SECRET_HEADER, Callers, Service, digest, read_secret};
use shared::db::repositories::{ConnectorRegistryRepository, DeliveryMode, SyncRunRepository};
use shared::models::{SyncRun, SyncStatus};
use tracing::warn;

use crate::AppState;
use crate::handlers::ApiError;

const KEY_NAME: &str = "CONNECTOR_SECRETS_KEY";

#[derive(Clone)]
pub struct ConnectorSecrets {
    key: Arc<str>,
}

impl ConnectorSecrets {
    pub fn new(key: &str) -> Self {
        Self { key: key.into() }
    }

    pub fn from_env() -> Result<Self> {
        Ok(Self::new(&read_secret(KEY_NAME)?))
    }

    /// `<connector id>.<hash>`. Hashing twice stops anyone from extending a known hash.
    /// docker-compose.yml, the Helm chart and both Terraform modules repeat this.
    pub fn secret_for(&self, connector_id: &str) -> Result<String> {
        let valid = |c: char| c.is_ascii_alphanumeric() || c == '_' || c == '-';
        if connector_id.is_empty() || !connector_id.chars().all(valid) {
            bail!("A connector id can only have letters, digits, '_' and '-'");
        }
        let inner = format!(
            "{:x}",
            Sha256::digest(format!("{}:{connector_id}", self.key))
        );
        let outer = Sha256::digest(format!("{}:{inner}", self.key));
        Ok(format!("{connector_id}.{outer:x}"))
    }

    /// The id of the connector that `secret` belongs to.
    pub fn identify(&self, secret: &str) -> Option<String> {
        let (connector_id, _) = secret.split_once('.')?;
        let expected = self.secret_for(connector_id).ok()?;
        (digest(expected.as_bytes()) == digest(secret.as_bytes())).then(|| connector_id.to_string())
    }
}

/// Who is calling an `/sdk` route.
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum SdkCaller {
    Connector(String),
    /// The web app sends data for sources that have no connector.
    Web,
}

#[derive(Clone)]
pub struct SdkCallers {
    pub connectors: ConnectorSecrets,
    pub services: Callers,
    pub allow_web: bool,
}

/// Refuses unknown callers, and passes the caller on as an `Extension<SdkCaller>`.
pub async fn require_sdk_caller(
    State(callers): State<SdkCallers>,
    mut request: Request,
    next: Next,
) -> Response {
    let headers = request.headers();
    let connector = headers
        .get(CALLER_SECRET_HEADER)
        .and_then(|value| value.to_str().ok())
        .and_then(|secret| callers.connectors.identify(secret));
    let caller = match connector {
        Some(connector_id) => SdkCaller::Connector(connector_id),
        None => match callers.services.identify(headers) {
            Some(Service::Web) if callers.allow_web => SdkCaller::Web,
            Some(_) => {
                return ApiError::Forbidden("This service can't use this route".to_string())
                    .into_response();
            }
            None => {
                return ApiError::Unauthorized(
                    "Unknown caller. A connector sends its CONNECTOR_SECRET".to_string(),
                )
                .into_response();
            }
        },
    };
    request.extensions_mut().insert(caller);
    next.run(request).await
}

impl SdkCaller {
    /// Refuses a source that another connector owns, as if it didn't exist.
    pub async fn require_source(&self, state: &AppState, source_id: &str) -> Result<(), ApiError> {
        let owner = registry(state)
            .find_owner_of_source(source_id)
            .await
            .map_err(|e| ApiError::Internal(format!("Failed to find source owner: {e}")))?;
        let allowed = match (&owner, self) {
            (Some((owner, _)), Self::Connector(id)) => owner == id,
            (Some((_, delivery_mode)), Self::Web) => *delivery_mode == DeliveryMode::Push,
            (None, _) => false,
        };
        if allowed {
            return Ok(());
        }
        if let Some((owner, _)) = owner {
            warn!(caller = ?self, source_id, owner, "Refused a source that the caller doesn't own");
        }
        Err(ApiError::NotFound(format!("Source not found: {source_id}")))
    }

    pub async fn require_sync_run(
        &self,
        state: &AppState,
        sync_run_id: &str,
    ) -> Result<SyncRun, ApiError> {
        let not_found = || ApiError::NotFound(format!("Sync run not found: {sync_run_id}"));
        let sync_run = SyncRunRepository::new(state.db_pool.pool())
            .find_by_id(sync_run_id)
            .await
            .map_err(|e| ApiError::Internal(format!("Failed to find sync run: {e}")))?
            .ok_or_else(not_found)?;
        self.require_source(state, &sync_run.source_id)
            .await
            .map_err(|error| match error {
                ApiError::NotFound(_) => not_found(),
                other => other,
            })?;
        Ok(sync_run)
    }

    pub async fn require_running_sync_run(
        &self,
        state: &AppState,
        sync_run_id: &str,
    ) -> Result<(), ApiError> {
        let sync_run = self.require_sync_run(state, sync_run_id).await?;
        if sync_run.status != SyncStatus::Running {
            return Err(ApiError::Conflict(format!(
                "Sync run is not running: {sync_run_id}"
            )));
        }
        Ok(())
    }

    /// A connector may only read a source's login while a sync runs for that source.
    pub async fn require_syncing_source(
        &self,
        state: &AppState,
        source_id: &str,
    ) -> Result<(), ApiError> {
        self.require_source(state, source_id).await?;
        if !state.sync_manager.is_sync_running(source_id).await? {
            return Err(ApiError::Conflict(format!(
                "No sync is running for source: {source_id}"
            )));
        }
        Ok(())
    }

    pub async fn require_source_type(
        &self,
        state: &AppState,
        source_type: &str,
    ) -> Result<(), ApiError> {
        let owner = registry(state)
            .find_connector_for_source_type(source_type)
            .await
            .map_err(|e| ApiError::Internal(format!("Failed to find source type owner: {e}")))?;
        self.require_connector(owner.as_deref())
    }

    /// Refuses a caller that isn't the connector with this id.
    pub fn require_connector(&self, connector_id: Option<&str>) -> Result<(), ApiError> {
        match self {
            Self::Connector(id) if Some(id.as_str()) == connector_id => Ok(()),
            _ => Err(ApiError::Forbidden(
                "This belongs to another connector".to_string(),
            )),
        }
    }
}

fn registry(state: &AppState) -> ConnectorRegistryRepository {
    ConnectorRegistryRepository::new(state.db_pool.pool().clone())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_secret_identifies_only_its_own_connector() {
        let secrets = ConnectorSecrets::new("test-key");
        let slack = secrets.secret_for("slack").unwrap();
        assert_eq!(secrets.identify(&slack).as_deref(), Some("slack"));

        let hash = slack.strip_prefix("slack.").unwrap();
        for wrong in [
            format!("google.{hash}"),
            slack[..slack.len() - 1].to_string(),
            format!("{slack}0"),
            "slack.".to_string(),
            "slack".to_string(),
            String::new(),
        ] {
            assert_eq!(secrets.identify(&wrong), None, "{wrong}");
        }
        assert_eq!(ConnectorSecrets::new("other").identify(&slack), None);
    }

    /// Compose, Helm and Terraform compute these too, so the value can't change.
    #[test]
    fn the_secret_format_is_fixed() {
        assert_eq!(
            ConnectorSecrets::new("test-key")
                .secret_for("slack")
                .unwrap(),
            "slack.ac076bc03c2a7922a5ebfaabb474216de668176cc62785271a2e1405e7422da4"
        );
    }

    #[test]
    fn rejects_ids_that_a_secret_cannot_carry() {
        let secrets = ConnectorSecrets::new("test-key");
        for id in ["", "a.b", "remote_mcp:acme", "a b"] {
            assert!(secrets.secret_for(id).is_err(), "{id}");
        }
    }
}
