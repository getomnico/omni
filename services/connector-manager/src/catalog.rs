//! The built-in connectors that ship with this release.
//!
//! `catalog.json` is compiled into the binary, so every install can list and
//! set up every built-in connector, whether or not its container runs. At
//! startup the catalog is written into the `connectors` and `source_types`
//! tables. A running connector's own manifest always wins over its entry
//! here; a mismatch is logged so the catalog can be refreshed with
//! `scripts/update-connector-catalog.py`.

use std::collections::HashSet;
use std::sync::{Mutex, OnceLock};

use serde::{Deserialize, Serialize};
use serde_json::Value as JsonValue;
use shared::DatabasePool;
use shared::db::repositories::{
    ConnectorOrigin, ConnectorRegistration, ConnectorRegistryRepository, DeliveryMode,
    RegisteredConnector, SourceTypeRegistration,
};
use shared::models::{AccessMode, IntegrationType, SourceTypeAliases, UserLogin};
use tracing::{info, warn};

use crate::models::ConnectorManifest;

const CATALOG_JSON: &str = include_str!("../catalog.json");
const BASE_URL_PLACEHOLDER: &str = "{base_url}";

#[derive(Debug, Clone, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct CatalogConnector {
    pub connector_id: String,
    pub display_name: String,
    pub description: String,
    pub source_types: Vec<CatalogSourceType>,
    #[serde(default)]
    pub access_modes: Vec<AccessMode>,
    /// The connector's OAuth block, as its manifest declares it. Opaque here
    /// for the same reason it is in `ConnectorManifest`: only the web app
    /// reads its fields.
    #[serde(default)]
    pub oauth: Option<JsonValue>,
    #[serde(default)]
    pub user_login: Option<UserLogin>,
}

#[derive(Debug, Clone, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct CatalogSourceType {
    pub slug: String,
    #[serde(default)]
    pub aliases: Vec<String>,
    pub default_sync_interval_seconds: i32,
}

pub fn catalog() -> &'static [CatalogConnector] {
    static CATALOG: OnceLock<Vec<CatalogConnector>> = OnceLock::new();
    CATALOG.get_or_init(|| {
        serde_json::from_str(CATALOG_JSON).expect("catalog.json is a list of connectors")
    })
}

/// What the web app needs to list a connector and start its setup.
#[derive(Debug, Clone, PartialEq, Serialize)]
pub struct ConnectorSetupManifest {
    pub connector_id: String,
    pub display_name: String,
    pub description: Option<String>,
    pub integration_type: IntegrationType,
    pub source_types: Vec<String>,
    pub source_type_aliases: Vec<SourceTypeAliases>,
    pub access_modes: Vec<AccessMode>,
    pub oauth: Option<JsonValue>,
    pub user_login: Option<UserLogin>,
}

/// The `/connectors/catalog` response.
#[derive(Debug, Clone, Serialize)]
pub struct ConnectorCatalog {
    /// Whether this deployment starts a stopped connector when a source needs
    /// it (`CONNECTOR_DEMAND_URL` is set). Otherwise an admin enables it.
    pub starts_on_demand: bool,
    pub connectors: Vec<CatalogEntry>,
}

/// One source type of a connector, in the same per-type shape as `/connectors`.
#[derive(Debug, Clone, Serialize)]
pub struct CatalogEntry {
    pub source_type: String,
    pub running: bool,
    pub manifest: ConnectorSetupManifest,
}

impl From<&ConnectorManifest> for ConnectorSetupManifest {
    fn from(manifest: &ConnectorManifest) -> Self {
        Self {
            connector_id: manifest.connector_id.clone(),
            display_name: manifest.display_name.clone(),
            description: manifest.description.clone(),
            integration_type: manifest.integration_type,
            source_types: manifest.source_types.clone(),
            source_type_aliases: manifest.source_type_aliases.clone(),
            access_modes: manifest.access_modes.clone(),
            oauth: manifest.oauth.clone(),
            user_login: manifest.user_login.clone(),
        }
    }
}

impl From<&CatalogConnector> for ConnectorSetupManifest {
    fn from(connector: &CatalogConnector) -> Self {
        Self {
            connector_id: connector.connector_id.clone(),
            display_name: connector.display_name.clone(),
            description: Some(connector.description.clone()),
            integration_type: IntegrationType::Connector,
            source_types: connector
                .source_types
                .iter()
                .map(|source_type| source_type.slug.clone())
                .collect(),
            source_type_aliases: connector
                .source_types
                .iter()
                .filter(|source_type| !source_type.aliases.is_empty())
                .map(|source_type| SourceTypeAliases {
                    source_type: source_type.slug.clone(),
                    aliases: source_type.aliases.clone(),
                })
                .collect(),
            access_modes: connector.access_modes.clone(),
            oauth: connector.oauth.clone(),
            user_login: connector.user_login.clone(),
        }
    }
}

impl From<&RegisteredConnector> for ConnectorSetupManifest {
    fn from(connector: &RegisteredConnector) -> Self {
        Self {
            connector_id: connector.id.clone(),
            display_name: connector.display_name.clone(),
            description: connector.description.clone(),
            integration_type: IntegrationType::Connector,
            source_types: connector.source_types.clone(),
            source_type_aliases: Vec::new(),
            access_modes: Vec::new(),
            oauth: None,
            user_login: None,
        }
    }
}

fn registration(connector: &CatalogConnector) -> ConnectorRegistration {
    ConnectorRegistration {
        id: connector.connector_id.clone(),
        display_name: connector.display_name.clone(),
        description: Some(connector.description.clone()),
        origin: Some(ConnectorOrigin::BuiltIn),
        delivery_mode: DeliveryMode::Pull,
        source_types: connector
            .source_types
            .iter()
            .map(|source_type| SourceTypeRegistration {
                slug: source_type.slug.clone(),
                aliases: source_type.aliases.clone(),
                default_sync_interval_seconds: Some(source_type.default_sync_interval_seconds),
            })
            .collect(),
    }
}

/// Writes every catalog connector into the registry. A connector that
/// conflicts with an existing row is skipped with a warning, so one bad row
/// never stops the connector manager from starting.
pub async fn register_catalog(db_pool: &DatabasePool) {
    let repository = ConnectorRegistryRepository::new(db_pool.pool().clone());
    let mut registered = 0;
    for connector in catalog() {
        match repository.register(&registration(connector)).await {
            Ok(()) => registered += 1,
            Err(error) => warn!(
                "Could not register built-in connector '{}' from the catalog: {}",
                connector.connector_id, error
            ),
        }
    }
    info!("Registered {registered} built-in connectors from the catalog");
}

/// Logs, once per connector, when a running built-in connector describes
/// itself differently from its catalog entry, which means the catalog needs
/// refreshing. Connectors re-register every 30 seconds, hence the once.
pub fn warn_on_catalog_drift(manifest: &ConnectorManifest) {
    static WARNED: OnceLock<Mutex<HashSet<String>>> = OnceLock::new();
    let Some(entry) = catalog()
        .iter()
        .find(|connector| connector.connector_id == manifest.connector_id)
    else {
        return;
    };
    let from_catalog = ConnectorSetupManifest::from(entry);
    let mut live = ConnectorSetupManifest::from(manifest);
    // Descriptions are free text; only the fields setup depends on must match.
    live.description = from_catalog.description.clone();
    // Access modes follow deployment settings such as GOOGLE_DWD_ENABLED.
    live.access_modes = from_catalog.access_modes.clone();
    // Templated endpoints are filled from the address the admin saved, so the
    // live manifest's concrete URLs never match them.
    if from_catalog
        .oauth
        .as_ref()
        .is_some_and(|oauth| oauth.to_string().contains(BASE_URL_PLACEHOLDER))
    {
        live.oauth = from_catalog.oauth.clone();
    }
    if live != from_catalog
        && WARNED
            .get_or_init(Default::default)
            .lock()
            .expect("drift warning set is never poisoned")
            .insert(manifest.connector_id.clone())
    {
        warn!(
            "Connector '{}' registered a manifest that differs from catalog.json; run scripts/update-connector-catalog.py",
            manifest.connector_id
        );
    }
}

/// Lists every pull connector: running ones from their live manifests,
/// stopped built-ins from the catalog, and stopped external connectors from
/// what the registry remembers about them.
pub fn catalog_entries(
    live: &[ConnectorManifest],
    registered: &[RegisteredConnector],
) -> Vec<CatalogEntry> {
    let mut seen = HashSet::new();
    let mut connectors: Vec<(bool, ConnectorSetupManifest)> = Vec::new();

    for manifest in live
        .iter()
        .filter(|manifest| manifest.integration_type == IntegrationType::Connector)
    {
        if seen.insert(manifest.connector_id.clone()) {
            connectors.push((true, ConnectorSetupManifest::from(manifest)));
        }
    }
    for connector in catalog() {
        if seen.insert(connector.connector_id.clone()) {
            connectors.push((false, ConnectorSetupManifest::from(connector)));
        }
    }
    for connector in registered {
        if seen.insert(connector.id.clone()) {
            connectors.push((false, ConnectorSetupManifest::from(connector)));
        }
    }

    connectors.sort_by(|(_, a), (_, b)| a.connector_id.cmp(&b.connector_id));
    connectors
        .into_iter()
        .flat_map(|(running, manifest)| {
            manifest
                .source_types
                .clone()
                .into_iter()
                .map(move |source_type| CatalogEntry {
                    source_type,
                    running,
                    manifest: manifest.clone(),
                })
        })
        .collect()
}

#[cfg(test)]
mod tests {
    use super::*;

    fn registered(id: &str, source_types: &[&str]) -> RegisteredConnector {
        RegisteredConnector {
            id: id.to_string(),
            display_name: id.to_string(),
            description: None,
            origin: ConnectorOrigin::External,
            source_types: source_types.iter().map(|slug| slug.to_string()).collect(),
        }
    }

    #[test]
    fn catalog_has_unique_connectors_and_source_types() {
        let mut ids = HashSet::new();
        let mut slugs = HashSet::new();
        for connector in catalog() {
            assert!(
                ids.insert(&connector.connector_id),
                "{} repeats",
                connector.connector_id
            );
            assert!(!connector.source_types.is_empty());
            for source_type in &connector.source_types {
                assert!(
                    slugs.insert(&source_type.slug),
                    "{} repeats",
                    source_type.slug
                );
                assert!(source_type.default_sync_interval_seconds > 0);
            }
        }
    }

    #[test]
    fn stopped_connectors_come_from_the_catalog_and_registry() {
        let entries = catalog_entries(&[], &[registered("acme", &["acme_docs"])]);

        let slack = entries
            .iter()
            .find(|entry| entry.source_type == "slack")
            .expect("slack is in the catalog");
        assert!(!slack.running);
        assert_eq!(slack.manifest.connector_id, "slack");

        let acme = entries
            .iter()
            .find(|entry| entry.source_type == "acme_docs")
            .expect("registered external connector is listed");
        assert!(!acme.running);

        let google_types: Vec<_> = entries
            .iter()
            .filter(|entry| entry.manifest.connector_id == "google")
            .map(|entry| entry.source_type.as_str())
            .collect();
        assert_eq!(google_types, ["google_drive", "gmail", "google_chat"]);
    }

    #[test]
    fn registry_rows_never_shadow_catalog_entries() {
        let entries = catalog_entries(&[], &[registered("slack", &["slack"])]);
        let slack: Vec<_> = entries
            .iter()
            .filter(|entry| entry.source_type == "slack")
            .collect();
        assert_eq!(slack.len(), 1);
        assert!(slack[0].manifest.description.is_some());
    }
}
