//! Registration of connector manifests.
//!
//! Ownership of a source type is durable and lives in the `connectors` and
//! `source_types` tables (see `shared::db::repositories::connector_registry`).
//! A manifest registration upserts its connector, so a second connector can
//! never take over a slug, whether or not the owner is currently online.
//! Redis holds only the live manifest, with a TTL: its presence means the
//! connector is alive and where to reach it.

use redis::AsyncCommands;
use shared::DatabasePool;
use shared::db::DatabaseError;
use shared::db::repositories::{
    ConnectorOrigin, ConnectorRegistration, ConnectorRegistryRepository, DeliveryMode,
    SourceTypeRegistration,
};
use shared::models::IntegrationType;
use thiserror::Error;

use crate::catalog::warn_on_catalog_drift;
use crate::models::ConnectorManifest;

#[derive(Debug, Error)]
pub enum ManifestRegistryError {
    #[error("database error: {0}")]
    Database(DatabaseError),
    #[error("redis error: {0}")]
    Redis(#[from] redis::RedisError),
    #[error("manifest serialization error: {0}")]
    Serialization(#[from] serde_json::Error),
    #[error("invalid connector manifest: {0}")]
    Invalid(String),
}

impl From<DatabaseError> for ManifestRegistryError {
    fn from(error: DatabaseError) -> Self {
        match error {
            DatabaseError::InvalidInput(message) | DatabaseError::ConstraintViolation(message) => {
                Self::Invalid(message)
            }
            other => Self::Database(other),
        }
    }
}

fn registration_from_manifest(
    manifest: &ConnectorManifest,
) -> Result<ConnectorRegistration, ManifestRegistryError> {
    let (origin, delivery_mode) = match manifest.integration_type {
        IntegrationType::RemoteMcp => {
            if manifest.source_types.len() != 1
                || manifest.connector_id != format!("remote_mcp:{}", manifest.source_types[0])
            {
                return Err(ManifestRegistryError::Invalid(
                    "remote MCP manifest identity must match its single source type".to_string(),
                ));
            }
            (Some(ConnectorOrigin::RemoteMcp), DeliveryMode::ActionsOnly)
        }
        IntegrationType::Connector => (None, DeliveryMode::Pull),
    };

    if let Some(entry) = manifest
        .source_type_aliases
        .iter()
        .find(|entry| !manifest.source_types.contains(&entry.source_type))
    {
        return Err(ManifestRegistryError::Invalid(format!(
            "aliases declared for undeclared source type '{}'",
            entry.source_type
        )));
    }

    Ok(ConnectorRegistration {
        id: manifest.connector_id.clone(),
        display_name: manifest.display_name.clone(),
        description: manifest.description.clone(),
        origin,
        delivery_mode,
        source_types: manifest
            .source_types
            .iter()
            .map(|slug| SourceTypeRegistration {
                slug: slug.clone(),
                aliases: manifest
                    .source_type_aliases
                    .iter()
                    .filter(|entry| &entry.source_type == slug)
                    .flat_map(|entry| entry.aliases.iter().cloned())
                    .collect(),
                default_sync_interval_seconds: None,
            })
            .collect(),
    })
}

/// Records the connector and its source types durably, then marks it live in Redis.
pub async fn publish_manifest(
    db_pool: &DatabasePool,
    redis_client: &redis::Client,
    manifest: &ConnectorManifest,
    ttl_seconds: u64,
) -> Result<(), ManifestRegistryError> {
    let registration = registration_from_manifest(manifest)?;
    warn_on_catalog_drift(manifest);
    ConnectorRegistryRepository::new(db_pool.pool().clone())
        .register(&registration)
        .await?;

    let mut conn = redis_client.get_multiplexed_async_connection().await?;
    let key = format!("connector:manifest:{}", manifest.connector_id);
    let value = serde_json::to_string(manifest)?;
    let _: () = conn.set_ex(key, value, ttl_seconds).await?;
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;
    use shared::models::SourceTypeAliases;

    fn manifest(connector_id: &str, integration_type: &str, types: &[&str]) -> ConnectorManifest {
        serde_json::from_value(json!({
            "name": connector_id,
            "display_name": connector_id,
            "version": "1.0.0",
            "sync_modes": ["full"],
            "connector_id": connector_id,
            "connector_url": format!("http://{connector_id}"),
            "integration_type": integration_type,
            "source_types": types,
        }))
        .unwrap()
    }

    #[test]
    fn native_manifest_is_a_pull_connector() {
        let mut google = manifest("google", "connector", &["google_drive", "gmail"]);
        google.source_type_aliases = vec![SourceTypeAliases {
            source_type: "gmail".to_string(),
            aliases: vec!["mail".to_string()],
        }];
        let registration = registration_from_manifest(&google).unwrap();
        assert_eq!(registration.delivery_mode, DeliveryMode::Pull);
        assert_eq!(registration.origin, None);
        assert_eq!(registration.source_types[0].aliases, Vec::<String>::new());
        assert_eq!(registration.source_types[1].aliases, vec!["mail"]);
    }

    #[test]
    fn remote_mcp_manifest_is_actions_only() {
        let remote = manifest("remote_mcp:acme", "remote_mcp", &["acme"]);
        let registration = registration_from_manifest(&remote).unwrap();
        assert_eq!(registration.origin, Some(ConnectorOrigin::RemoteMcp));
        assert_eq!(registration.delivery_mode, DeliveryMode::ActionsOnly);
    }

    #[test]
    fn remote_mcp_identity_must_match_its_slug() {
        let remote = manifest("remote_mcp:other", "remote_mcp", &["acme"]);
        assert!(registration_from_manifest(&remote).is_err());
    }

    #[test]
    fn rejects_aliases_for_undeclared_types() {
        let mut google = manifest("google", "connector", &["google_drive"]);
        google.source_type_aliases = vec![SourceTypeAliases {
            source_type: "gmail".to_string(),
            aliases: vec!["mail".to_string()],
        }];
        assert!(registration_from_manifest(&google).is_err());
    }
}
