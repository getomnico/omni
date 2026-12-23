use crate::db::error::DatabaseError;
use crate::encryption::{EncryptedData, EncryptionService};
use anyhow::{Context, anyhow};
use serde::Deserialize;
use serde_json::Value as JsonValue;
use sqlx::PgPool;

#[derive(Clone)]
pub struct EmbeddingProviderRepository {
    pool: PgPool,
}

/// A provider config as omni-web stores it: the whole settings object
/// encrypted, so none of its fields can be read in SQL.
#[derive(Deserialize)]
struct EncryptedProviderConfig {
    encrypted_data: EncryptedData,
}

#[derive(Deserialize)]
struct ProviderModelSetting {
    model: String,
}

impl EmbeddingProviderRepository {
    pub fn new(pool: &PgPool) -> Self {
        Self { pool: pool.clone() }
    }

    pub async fn has_active_provider(&self) -> Result<bool, DatabaseError> {
        let row: (bool,) = sqlx::query_as(
            "SELECT EXISTS(SELECT 1 FROM embedding_providers WHERE is_current = TRUE AND is_deleted = FALSE)",
        )
        .fetch_one(&self.pool)
        .await?;

        Ok(row.0)
    }

    /// The model name omni-ai writes to `embeddings.model_name` for the current
    /// provider, or `None` when no provider is configured.
    pub async fn current_model_name(&self) -> anyhow::Result<Option<String>> {
        let config: Option<JsonValue> = sqlx::query_scalar(
            "SELECT config FROM embedding_providers WHERE is_current = TRUE AND is_deleted = FALSE LIMIT 1",
        )
        .fetch_optional(&self.pool)
        .await?;
        let Some(config) = config else {
            return Ok(None);
        };

        // Configs written before encryption at rest are still plain JSON.
        let setting: ProviderModelSetting = if config.get("encrypted_data").is_some() {
            let encrypted: EncryptedProviderConfig = serde_json::from_value(config)
                .context("Malformed encrypted embedding provider config")?;
            EncryptionService::new()?
                .decrypt_json(&encrypted.encrypted_data)
                .context("Failed to decrypt the embedding provider config")?
        } else {
            serde_json::from_value(config).context("Embedding provider config has no model")?
        };

        // omni-ai trims the configured model before using it as the model name.
        let model = setting.model.trim();
        if model.is_empty() {
            return Err(anyhow!("Embedding provider config has an empty model"));
        }
        Ok(Some(model.to_string()))
    }
}
