use super::{ContentMetadata, ObjectStorage, StorageError};
use crate::utils::generate_ulid;
use async_trait::async_trait;
use sha2::{Digest, Sha256};
use sqlx::{PgPool, Row};
use std::collections::HashMap;

#[derive(Debug, Clone)]
pub struct PostgresStorage {
    pool: PgPool,
}

impl PostgresStorage {
    pub fn new(pool: PgPool) -> Self {
        Self { pool }
    }
}

#[async_trait]
impl ObjectStorage for PostgresStorage {
    async fn store_content(
        &self,
        content: &[u8],
        _prefix: Option<&str>,
    ) -> Result<String, StorageError> {
        self.store_content_with_type(content, None, _prefix).await
    }

    async fn store_content_with_type(
        &self,
        content: &[u8],
        content_type: Option<&str>,
        _prefix: Option<&str>,
    ) -> Result<String, StorageError> {
        let size_bytes = content.len() as i64;

        let mut hasher = Sha256::new();
        hasher.update(content);
        let hash = format!("{:x}", hasher.finalize());

        // Content-address: reuse existing blob when hash matches. Under concurrent
        // writes the SELECT+INSERT race may produce a small bounded number of
        // duplicates per hash; those are cleaned up by the orphan GC.
        let existing: Option<String> =
            sqlx::query_scalar("SELECT id FROM content_blobs WHERE sha256_hash = $1 LIMIT 1")
                .bind(&hash)
                .fetch_optional(&self.pool)
                .await
                .map_err(|e| {
                    StorageError::Backend(format!("Failed to lookup content by hash: {}", e))
                })?;

        if let Some(id) = existing {
            return Ok(id);
        }

        let content_id = generate_ulid();
        sqlx::query(
            r#"
            INSERT INTO content_blobs (id, content, content_type, size_bytes, sha256_hash, storage_backend)
            VALUES ($1, $2, $3, $4, $5, $6)
            "#,
        )
        .bind(&content_id)
        .bind(content)
        .bind(content_type)
        .bind(size_bytes)
        .bind(&hash)
        .bind("postgres")
        .execute(&self.pool)
        .await
        .map_err(|e| StorageError::Backend(format!("Failed to store content: {}", e)))?;

        Ok(content_id)
    }

    async fn get_content(&self, content_id: &str) -> Result<Vec<u8>, StorageError> {
        let result: Option<Vec<u8>> =
            sqlx::query_scalar("SELECT content FROM content_blobs WHERE id = $1")
                .bind(content_id)
                .fetch_optional(&self.pool)
                .await
                .map_err(|e| StorageError::Backend(format!("Failed to get content: {}", e)))?;

        result.ok_or_else(|| StorageError::NotFound(content_id.to_string()))
    }

    async fn delete_content(&self, content_id: &str) -> Result<(), StorageError> {
        let rows_affected = sqlx::query("DELETE FROM content_blobs WHERE id = $1")
            .bind(content_id)
            .execute(&self.pool)
            .await
            .map_err(|e| StorageError::Backend(format!("Failed to delete content: {}", e)))?
            .rows_affected();

        if rows_affected == 0 {
            return Err(StorageError::NotFound(content_id.to_string()));
        }

        Ok(())
    }

    async fn get_content_size(&self, content_id: &str) -> Result<i64, StorageError> {
        let size: Option<i64> =
            sqlx::query_scalar("SELECT size_bytes FROM content_blobs WHERE id = $1")
                .bind(content_id)
                .fetch_optional(&self.pool)
                .await
                .map_err(|e| StorageError::Backend(format!("Failed to get content size: {}", e)))?;

        size.ok_or_else(|| StorageError::NotFound(content_id.to_string()))
    }

    async fn batch_get_text(
        &self,
        content_ids: Vec<String>,
    ) -> Result<HashMap<String, String>, StorageError> {
        if content_ids.is_empty() {
            return Ok(HashMap::new());
        }

        let mut results = HashMap::new();

        // Process in chunks to avoid overwhelming the database
        const CHUNK_SIZE: usize = 50;
        for chunk in content_ids.chunks(CHUNK_SIZE) {
            let placeholders = (1..=chunk.len())
                .map(|i| format!("${}", i))
                .collect::<Vec<_>>()
                .join(",");

            let query = format!(
                "SELECT id, content FROM content_blobs WHERE id IN ({})",
                placeholders
            );

            let mut query_builder = sqlx::query(&query);
            for content_id in chunk {
                query_builder = query_builder.bind(content_id);
            }

            let rows = query_builder
                .fetch_all(&self.pool)
                .await
                .map_err(|e| StorageError::Backend(format!("Failed to batch get text: {}", e)))?;

            for row in rows {
                let id: String = row.get("id");
                let content: Vec<u8> = row.get("content");
                let content_str = String::from_utf8_lossy(&content).to_string();
                results.insert(id, content_str);
            }
        }

        Ok(results)
    }

    async fn get_content_metadata(
        &self,
        content_id: &str,
    ) -> Result<ContentMetadata, StorageError> {
        let result: Option<(Option<String>, i64, String)> = sqlx::query_as(
            "SELECT content_type, size_bytes, sha256_hash FROM content_blobs WHERE id = $1",
        )
        .bind(content_id)
        .fetch_optional(&self.pool)
        .await
        .map_err(|e| StorageError::Backend(format!("Failed to get content metadata: {}", e)))?;

        match result {
            Some((content_type, size_bytes, sha256_hash)) => Ok(ContentMetadata {
                content_type,
                size_bytes,
                sha256_hash,
            }),
            None => Err(StorageError::NotFound(content_id.to_string())),
        }
    }

    async fn find_by_hash(&self, sha256_hash: &str) -> Result<Option<String>, StorageError> {
        let result: Option<String> =
            sqlx::query_scalar("SELECT id FROM content_blobs WHERE sha256_hash = $1 LIMIT 1")
                .bind(sha256_hash)
                .fetch_optional(&self.pool)
                .await
                .map_err(|e| StorageError::Backend(format!("Failed to find by hash: {}", e)))?;

        Ok(result)
    }
}
