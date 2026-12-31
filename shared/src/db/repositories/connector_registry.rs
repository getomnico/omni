//! Durable registry of connectors and the source types they own.
//!
//! One `connectors` row exists per connector, whatever its origin (built-in,
//! external, enterprise, remote MCP). Each source type slug belongs to exactly
//! one connector, so ownership never depends on a connector being online.
//! Redis only records which pull connectors are alive right now.
//!
//! `sources.source_type` is a foreign key to `source_types.slug`; a source's
//! connector is one join away and `Source` carries no connector id.
//!
//! Slugs are permanent. Aliases are the friendlier names users type in search
//! (`in:drive`). An alias may be shared by several types (`email` covers
//! gmail, outlook and imap) but can never equal any slug.

use std::collections::HashMap;

use serde::{Deserialize, Serialize};
use sqlx::PgPool;

use crate::db::error::DatabaseError;
use crate::models::SourceTypeAliases;
use crate::source_type::is_valid_slug;

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize, sqlx::Type)]
#[sqlx(type_name = "text", rename_all = "snake_case")]
#[serde(rename_all = "snake_case")]
pub enum ConnectorOrigin {
    BuiltIn,
    External,
    Enterprise,
    RemoteMcp,
}

/// How a connector's data reaches Omni.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize, sqlx::Type)]
#[sqlx(type_name = "text", rename_all = "snake_case")]
#[serde(rename_all = "snake_case")]
pub enum DeliveryMode {
    /// A connector container the connector manager syncs on a schedule.
    Pull,
    /// Something outside Omni sends the data in (SCIM, webhooks). Never scheduled.
    Push,
    /// Actions only; there is no data to sync (remote MCP servers).
    #[sqlx(rename = "none")]
    #[serde(rename = "none")]
    ActionsOnly,
}

#[derive(Debug, Clone)]
pub struct SourceTypeRegistration {
    pub slug: String,
    pub aliases: Vec<String>,
    pub default_sync_interval_seconds: Option<i32>,
}

#[derive(Debug, Clone)]
pub struct ConnectorRegistration {
    pub id: String,
    pub display_name: String,
    pub description: Option<String>,
    /// `None` keeps the origin of an already registered connector and
    /// defaults to `External` for a new one.
    pub origin: Option<ConnectorOrigin>,
    pub delivery_mode: DeliveryMode,
    pub source_types: Vec<SourceTypeRegistration>,
}

/// A connector as the database records it, whether or not it is running.
#[derive(Debug, Clone)]
pub struct RegisteredConnector {
    pub id: String,
    pub display_name: String,
    pub description: Option<String>,
    pub origin: ConnectorOrigin,
    pub source_types: Vec<String>,
}

pub struct ConnectorRegistryRepository {
    pool: PgPool,
}

impl ConnectorRegistryRepository {
    pub fn new(pool: PgPool) -> Self {
        Self { pool }
    }

    /// Creates or updates a connector and its source types in one transaction.
    ///
    /// Fails with `ConstraintViolation` when a slug is owned by another
    /// connector, or when a slug or alias collides with another type's name.
    pub async fn register(
        &self,
        registration: &ConnectorRegistration,
    ) -> Result<(), DatabaseError> {
        validate(registration)?;

        let mut tx = self.pool.begin().await?;

        let existing: Option<(ConnectorOrigin, DeliveryMode)> =
            sqlx::query_as("SELECT origin, delivery_mode FROM connectors WHERE id = $1 FOR UPDATE")
                .bind(&registration.id)
                .fetch_optional(&mut *tx)
                .await?;
        match existing {
            Some((origin, delivery_mode)) => {
                if delivery_mode != registration.delivery_mode
                    || registration.origin.is_some_and(|wanted| wanted != origin)
                {
                    return Err(DatabaseError::ConstraintViolation(format!(
                        "connector '{}' is already registered as a {origin:?} connector with {delivery_mode:?} delivery",
                        registration.id
                    )));
                }
                sqlx::query(
                    "UPDATE connectors SET display_name = $2, description = $3, updated_at = NOW()
                     WHERE id = $1",
                )
                .bind(&registration.id)
                .bind(&registration.display_name)
                .bind(&registration.description)
                .execute(&mut *tx)
                .await?;
            }
            None => {
                sqlx::query(
                    "INSERT INTO connectors (id, display_name, description, origin, delivery_mode)
                     VALUES ($1, $2, $3, $4, $5)",
                )
                .bind(&registration.id)
                .bind(&registration.display_name)
                .bind(&registration.description)
                .bind(registration.origin.unwrap_or(ConnectorOrigin::External))
                .bind(registration.delivery_mode)
                .execute(&mut *tx)
                .await?;
            }
        }

        for source_type in &registration.source_types {
            let owner: Option<String> = sqlx::query_scalar(
                "SELECT connector_id FROM source_types WHERE slug = $1 FOR UPDATE",
            )
            .bind(&source_type.slug)
            .fetch_optional(&mut *tx)
            .await?;
            if let Some(owner) = owner.filter(|owner| owner != &registration.id) {
                return Err(DatabaseError::ConstraintViolation(format!(
                    "source type '{}' is owned by connector '{owner}'",
                    source_type.slug
                )));
            }
            // The WHERE clause matters under concurrency: two registrations can both see
            // no owner, and the loser must not silently update the winner's row.
            let written = sqlx::query(
                "INSERT INTO source_types (slug, connector_id, aliases, default_sync_interval_seconds)
                 VALUES ($1, $2, $3, $4)
                 ON CONFLICT (slug) DO UPDATE SET
                     aliases = EXCLUDED.aliases,
                     default_sync_interval_seconds = COALESCE(
                         EXCLUDED.default_sync_interval_seconds,
                         source_types.default_sync_interval_seconds
                     )
                 WHERE source_types.connector_id = EXCLUDED.connector_id",
            )
            .bind(&source_type.slug)
            .bind(&registration.id)
            .bind(&source_type.aliases)
            .bind(source_type.default_sync_interval_seconds)
            .execute(&mut *tx)
            .await
            .map_err(name_collision_or_database_error)?;
            if written.rows_affected() == 0 {
                return Err(DatabaseError::ConstraintViolation(format!(
                    "source type '{}' is owned by another connector",
                    source_type.slug
                )));
            }
        }

        tx.commit().await?;
        Ok(())
    }

    /// Every pull connector with the source types it owns, ordered by id.
    pub async fn list_pull_connectors(&self) -> Result<Vec<RegisteredConnector>, DatabaseError> {
        let rows: Vec<(String, String, Option<String>, ConnectorOrigin, Vec<String>)> =
            sqlx::query_as(
                "SELECT c.id, c.display_name, c.description, c.origin,
                        COALESCE(array_agg(st.slug ORDER BY st.slug)
                                 FILTER (WHERE st.slug IS NOT NULL), '{}')
                 FROM connectors c
                 LEFT JOIN source_types st ON st.connector_id = c.id
                 WHERE c.delivery_mode = 'pull'
                 GROUP BY c.id
                 ORDER BY c.id",
            )
            .fetch_all(&self.pool)
            .await?;
        Ok(rows
            .into_iter()
            .map(
                |(id, display_name, description, origin, source_types)| RegisteredConnector {
                    id,
                    display_name,
                    description,
                    origin,
                    source_types,
                },
            )
            .collect())
    }

    pub async fn find_delivery_mode(
        &self,
        source_type: &str,
    ) -> Result<Option<DeliveryMode>, DatabaseError> {
        Ok(sqlx::query_scalar(
            "SELECT c.delivery_mode FROM source_types st
             JOIN connectors c ON c.id = st.connector_id
             WHERE st.slug = $1",
        )
        .bind(source_type)
        .fetch_optional(&self.pool)
        .await?)
    }

    pub async fn find_connector_for_source_type(
        &self,
        source_type: &str,
    ) -> Result<Option<String>, DatabaseError> {
        Ok(
            sqlx::query_scalar("SELECT connector_id FROM source_types WHERE slug = $1")
                .bind(source_type)
                .fetch_optional(&self.pool)
                .await?,
        )
    }

    /// The connector that owns a source, and how its data reaches Omni.
    pub async fn find_owner_of_source(
        &self,
        source_id: &str,
    ) -> Result<Option<(String, DeliveryMode)>, DatabaseError> {
        Ok(sqlx::query_as(
            "SELECT c.id, c.delivery_mode FROM sources s
             JOIN source_types st ON st.slug = s.source_type
             JOIN connectors c ON c.id = st.connector_id
             WHERE s.id = $1 AND s.integration_type = 'connector'",
        )
        .bind(source_id)
        .fetch_optional(&self.pool)
        .await?)
    }

    /// Delivery mode of every registered source type, keyed by slug.
    pub async fn delivery_modes(&self) -> Result<HashMap<String, DeliveryMode>, DatabaseError> {
        let rows: Vec<(String, DeliveryMode)> = sqlx::query_as(
            "SELECT st.slug, c.delivery_mode FROM source_types st
             JOIN connectors c ON c.id = st.connector_id",
        )
        .fetch_all(&self.pool)
        .await?;
        Ok(rows.into_iter().collect())
    }

    pub async fn find_default_sync_interval(
        &self,
        source_type: &str,
    ) -> Result<Option<i32>, DatabaseError> {
        Ok(sqlx::query_scalar(
            "SELECT default_sync_interval_seconds FROM source_types WHERE slug = $1",
        )
        .bind(source_type)
        .fetch_optional(&self.pool)
        .await?
        .flatten())
    }

    /// Every source type with its aliases, for search to resolve `in:` filters.
    pub async fn list_source_type_aliases(&self) -> Result<Vec<SourceTypeAliases>, DatabaseError> {
        let rows: Vec<(String, Vec<String>)> =
            sqlx::query_as("SELECT slug, aliases FROM source_types ORDER BY slug")
                .fetch_all(&self.pool)
                .await?;
        Ok(rows
            .into_iter()
            .map(|(source_type, aliases)| SourceTypeAliases {
                source_type,
                aliases,
            })
            .collect())
    }
}

fn validate(registration: &ConnectorRegistration) -> Result<(), DatabaseError> {
    let invalid = |message: String| Err(DatabaseError::InvalidInput(message));
    let mut slugs = std::collections::HashSet::new();
    for source_type in &registration.source_types {
        if !is_valid_slug(&source_type.slug) || !slugs.insert(source_type.slug.as_str()) {
            return invalid(format!(
                "invalid or duplicate source type slug {:?}",
                source_type.slug
            ));
        }
    }
    for source_type in &registration.source_types {
        let mut seen = std::collections::HashSet::new();
        for alias in &source_type.aliases {
            if !is_valid_slug(alias)
                || !seen.insert(alias.as_str())
                || slugs.contains(alias.as_str())
            {
                return invalid(format!(
                    "invalid, duplicate or conflicting alias {alias:?} for source type '{}'",
                    source_type.slug
                ));
            }
        }
    }
    Ok(())
}

fn name_collision_or_database_error(error: sqlx::Error) -> DatabaseError {
    let message = error
        .as_database_error()
        .filter(|db_error| matches!(db_error.code().as_deref(), Some("23505") | Some("23514")))
        .map(|db_error| db_error.message().to_string());
    match message {
        Some(message) => DatabaseError::ConstraintViolation(message),
        None => DatabaseError::Connection(error),
    }
}
