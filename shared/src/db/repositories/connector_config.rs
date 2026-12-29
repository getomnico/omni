use anyhow::{Context, Result};
use serde::Deserialize;
use sqlx::PgPool;
use tracing::debug;

use crate::encryption::{EncryptedData, EncryptionService};
use crate::models::ConnectorConfigRow;

/// The web app stores the client secret encrypted, as `{"value": ...}` in an envelope.
const CLIENT_SECRET_KEY: &str = "oauth_client_secret";

#[derive(Deserialize)]
struct EncryptedValue {
    encrypted_data: EncryptedData,
}

#[derive(Deserialize)]
struct PlainValue {
    value: String,
}

fn decrypt_client_secret(config: &mut serde_json::Value) -> Result<()> {
    // Secrets saved before encryption at rest are still plain strings.
    let Some(secret) = config
        .get_mut(CLIENT_SECRET_KEY)
        .filter(|secret| secret.is_object())
    else {
        return Ok(());
    };
    let envelope: EncryptedValue =
        serde_json::from_value(secret.take()).context("Malformed encrypted OAuth client secret")?;
    let plain: PlainValue = EncryptionService::new()?
        .decrypt_json(&envelope.encrypted_data)
        .context("Failed to decrypt the OAuth client secret")?;
    *secret = plain.value.into();
    Ok(())
}

pub struct ConnectorConfigRepository {
    pool: PgPool,
}

impl ConnectorConfigRepository {
    pub fn new(pool: PgPool) -> Self {
        Self { pool }
    }

    pub async fn get_by_provider(&self, provider: &str) -> Result<Option<ConnectorConfigRow>> {
        debug!("Getting connector config for provider: {}", provider);

        let mut config = sqlx::query_as::<_, ConnectorConfigRow>(
            "SELECT provider, config, updated_at, updated_by FROM connector_configs WHERE provider = $1",
        )
        .bind(provider)
        .fetch_optional(&self.pool)
        .await?;

        if let Some(row) = &mut config {
            decrypt_client_secret(&mut row.config)?;
        }

        Ok(config)
    }

    pub async fn upsert(
        &self,
        provider: &str,
        config: serde_json::Value,
        updated_by: Option<&str>,
    ) -> Result<ConnectorConfigRow> {
        debug!("Upserting connector config for provider: {}", provider);

        let row = sqlx::query_as::<_, ConnectorConfigRow>(
            r#"
            INSERT INTO connector_configs (provider, config, updated_by, updated_at)
            VALUES ($1, $2, $3, NOW())
            ON CONFLICT (provider) DO UPDATE SET
                config = $2,
                updated_by = $3,
                updated_at = NOW()
            RETURNING provider, config, updated_at, updated_by
            "#,
        )
        .bind(provider)
        .bind(config)
        .bind(updated_by)
        .fetch_one(&self.pool)
        .await?;

        Ok(row)
    }
}
