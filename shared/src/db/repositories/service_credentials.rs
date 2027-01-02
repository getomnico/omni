use anyhow::Result;
use serde_json::Value as JsonValue;
use sqlx::PgPool;

use crate::encryption::{EncryptedData, EncryptionService};
use crate::models::{ServiceCredential, Source, SourceScope};

/// Service credentials repository with encryption support.
///
/// This is a pure CRUD layer. OAuth token lifecycle management lives in
/// `CredentialService` (omni-connector-manager).
pub struct ServiceCredentialsRepo {
    pool: PgPool,
    encryption_service: EncryptionService,
}

impl ServiceCredentialsRepo {
    pub fn new(pool: PgPool) -> Result<Self> {
        let encryption_service = EncryptionService::new()?;
        Ok(Self {
            pool,
            encryption_service,
        })
    }

    /// Fetch a credential row by id.
    pub async fn find_by_id(&self, id: &str) -> Result<Option<ServiceCredential>> {
        let mut creds = sqlx::query_as::<_, ServiceCredential>(
            "SELECT * FROM service_credentials WHERE id = $1",
        )
        .bind(id)
        .fetch_optional(&self.pool)
        .await?;

        if let Some(ref mut creds) = creds {
            self.decrypt_credentials_in_place(creds)?;
        }

        Ok(creds)
    }

    /// Fetch the org-wide credential row for a source (`user_id IS NULL`).
    pub async fn find_org_credential(&self, source_id: &str) -> Result<Option<ServiceCredential>> {
        let mut creds = sqlx::query_as::<_, ServiceCredential>(
            "SELECT * FROM service_credentials WHERE source_id = $1 AND user_id IS NULL",
        )
        .bind(source_id)
        .fetch_optional(&self.pool)
        .await?;

        if let Some(ref mut creds) = creds {
            self.decrypt_credentials_in_place(creds)?;
        }

        Ok(creds)
    }

    /// Fetch the credential row that "owns" a source — the one used for sync
    /// and any non-user-attributed action. Org sources own a `user_id IS NULL`
    /// row; personal (`scope='user'`) sources own a row keyed on the source
    /// creator's `user_id`. Migration 086 enforces this invariant.
    pub async fn find_owner_credential(
        &self,
        source: &Source,
    ) -> Result<Option<ServiceCredential>> {
        match source.scope {
            SourceScope::Org => self.find_org_credential(&source.id).await,
            SourceScope::User => {
                self.find_user_credential(&source.id, &source.created_by)
                    .await
            }
        }
    }

    /// Fetch the per-user credential row for an org-wide source.
    pub async fn find_user_credential(
        &self,
        source_id: &str,
        user_id: &str,
    ) -> Result<Option<ServiceCredential>> {
        let mut creds = sqlx::query_as::<_, ServiceCredential>(
            "SELECT * FROM service_credentials WHERE source_id = $1 AND user_id = $2",
        )
        .bind(source_id)
        .bind(user_id)
        .fetch_optional(&self.pool)
        .await?;

        if let Some(ref mut creds) = creds {
            self.decrypt_credentials_in_place(creds)?;
        }

        Ok(creds)
    }

    fn decrypt_credentials_in_place(&self, creds: &mut ServiceCredential) -> Result<()> {
        if let Some(encrypted_data) = creds.credentials.get("encrypted_data") {
            let encrypted_data: EncryptedData = serde_json::from_value(encrypted_data.clone())?;
            let decrypted_credentials: JsonValue =
                self.encryption_service.decrypt_json(&encrypted_data)?;
            creds.credentials = decrypted_credentials;
        }
        Ok(())
    }

    fn encrypt_credentials(&self, creds: &ServiceCredential) -> Result<JsonValue> {
        let encrypted_data = self.encryption_service.encrypt_json(&creds.credentials)?;
        Ok(serde_json::json!({
            "encrypted_data": encrypted_data,
            "version": 1
        }))
    }

    pub async fn create(&self, creds: ServiceCredential) -> Result<ServiceCredential> {
        let encrypted_credentials = self.encrypt_credentials(&creds)?;

        let mut created_creds = sqlx::query_as::<_, ServiceCredential>(
            r#"
            INSERT INTO service_credentials
            (id, source_id, user_id, provider, auth_type, principal_email, credentials, config, expires_at, last_validated_at)
            VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10)
            RETURNING *
            "#,
        )
        .bind(&creds.id)
        .bind(&creds.source_id)
        .bind(&creds.user_id)
        .bind(creds.provider)
        .bind(creds.auth_type)
        .bind(&creds.principal_email)
        .bind(&encrypted_credentials)
        .bind(&creds.config)
        .bind(creds.expires_at)
        .bind(creds.last_validated_at)
        .fetch_one(&self.pool)
        .await?;

        self.decrypt_credentials_in_place(&mut created_creds)?;
        Ok(created_creds)
    }

    pub async fn update_last_validated(&self, id: &str) -> Result<()> {
        sqlx::query(
            "UPDATE service_credentials SET last_validated_at = CURRENT_TIMESTAMP WHERE id = $1",
        )
        .bind(id)
        .execute(&self.pool)
        .await?;

        Ok(())
    }

    /// Delete all credential rows for a source — used when the source itself is
    /// being removed. Cascades through both org-wide and per-user rows.
    pub async fn delete_by_source_id(&self, source_id: &str) -> Result<()> {
        sqlx::query("DELETE FROM service_credentials WHERE source_id = $1")
            .bind(source_id)
            .execute(&self.pool)
            .await?;

        Ok(())
    }

    /// Delete a per-user credential row. Used by the "disconnect" action in
    /// the user settings UI.
    pub async fn delete_for_user(&self, source_id: &str, user_id: &str) -> Result<()> {
        sqlx::query("DELETE FROM service_credentials WHERE source_id = $1 AND user_id = $2")
            .bind(source_id)
            .bind(user_id)
            .execute(&self.pool)
            .await?;

        Ok(())
    }

    /// Update credentials and refresh-related fields on a credential row.
    /// Persists the refreshed `credentials`, `config`, `expires_at`, and
    /// `last_validated_at`.
    pub async fn update_credentials(&self, creds: &ServiceCredential) -> Result<()> {
        let encrypted_credentials = self.encrypt_credentials(creds)?;

        sqlx::query(
            r#"
            UPDATE service_credentials
            SET credentials = $2, config = $3, expires_at = $4,
                last_validated_at = $5, updated_at = CURRENT_TIMESTAMP
            WHERE id = $1
            "#,
        )
        .bind(&creds.id)
        .bind(&encrypted_credentials)
        .bind(&creds.config)
        .bind(creds.expires_at)
        .bind(creds.last_validated_at)
        .execute(&self.pool)
        .await?;

        Ok(())
    }

    /// Find one per-user OAuth credential for this exact source and provider.
    pub async fn find_any_user_oauth_for_source(
        &self,
        source_id: &str,
        provider: &str,
    ) -> Result<Option<String>> {
        let result: Option<String> = sqlx::query_scalar(
            r#"
            SELECT sc.user_id
            FROM service_credentials sc
            JOIN users u ON u.id = sc.user_id AND u.is_active
            WHERE sc.source_id = $1
              AND sc.auth_type = 'oauth'
              AND sc.provider = $2
            ORDER BY sc.updated_at DESC
            LIMIT 1
            "#,
        )
        .bind(source_id)
        .bind(provider)
        .fetch_optional(&self.pool)
        .await?;
        Ok(result)
    }

    /// Find any per-user OAuth credential for sources matching the given
    /// source types and provider. Used by older connector recovery paths.
    /// when a connector registers with `mcp_catalog_loaded: false`.
    pub async fn find_any_user_oauth_for_provider(
        &self,
        source_types: &[String],
        provider: &str,
    ) -> Result<Option<(String, String)>> {
        let result: Option<(String, String)> = sqlx::query_as(
            r#"
            SELECT sc.source_id, sc.user_id
            FROM service_credentials sc
            JOIN sources s ON s.id = sc.source_id AND NOT s.is_deleted
            JOIN users u ON u.id = sc.user_id AND u.is_active
            WHERE sc.auth_type = 'oauth'
              AND sc.provider = $1
              AND s.source_type = ANY($2::text[])
            ORDER BY sc.updated_at DESC
            LIMIT 1
            "#,
        )
        .bind(provider)
        .bind(source_types)
        .fetch_optional(&self.pool)
        .await?;

        Ok(result)
    }

    pub async fn encrypt_existing_credentials(&self) -> Result<usize> {
        let mut count = 0;

        let unencrypted_creds = sqlx::query_as::<_, ServiceCredential>(
            "SELECT * FROM service_credentials WHERE NOT (credentials ? 'encrypted_data')",
        )
        .fetch_all(&self.pool)
        .await?;

        for creds in unencrypted_creds {
            self.update_credentials(&creds).await?;
            count += 1;
        }

        Ok(count)
    }
}
