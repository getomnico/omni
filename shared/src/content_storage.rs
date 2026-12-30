use crate::utils::generate_ulid;
use sha2::{Digest, Sha256};
use sqlx::{PgPool, Row};
use std::collections::HashMap;

#[derive(Debug, Clone)]
pub struct ContentStorage {
    pool: PgPool,
}

#[derive(Debug, thiserror::Error)]
pub enum ContentStorageError {
    #[error("Database error: {0}")]
    Database(#[from] sqlx::Error),
    #[error("IO error: {0}")]
    Io(#[from] std::io::Error),
    #[error("Content not found")]
    NotFound,
}

#[derive(Debug, Clone)]
pub struct ContentMetadata {
    pub content_type: Option<String>,
    pub size_bytes: i64,
    pub sha256_hash: String,
}

impl ContentStorage {
    pub fn new(pool: PgPool) -> Self {
        Self { pool }
    }

    /// Store content in content_blobs table using BYTEA (TOAST-backed) and return the content ID
    pub async fn store_content(&self, content: &[u8]) -> Result<String, ContentStorageError> {
        self.store_content_with_type(content, None).await
    }

    /// Store content with optional content type
    pub async fn store_content_with_type(
        &self,
        content: &[u8],
        content_type: Option<&str>,
    ) -> Result<String, ContentStorageError> {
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
                .await?;

        if let Some(id) = existing {
            return Ok(id);
        }

        let content_id = generate_ulid();
        sqlx::query(
            r#"
            INSERT INTO content_blobs (id, content, content_type, size_bytes, sha256_hash)
            VALUES ($1, $2, $3, $4, $5)
            "#,
        )
        .bind(&content_id)
        .bind(content)
        .bind(content_type)
        .bind(size_bytes)
        .bind(&hash)
        .execute(&self.pool)
        .await?;

        Ok(content_id)
    }

    /// Retrieve content from content_blobs table by content ID
    pub async fn get_content(&self, content_id: &str) -> Result<Vec<u8>, ContentStorageError> {
        let result: Option<Vec<u8>> =
            sqlx::query_scalar("SELECT content FROM content_blobs WHERE id = $1")
                .bind(content_id)
                .fetch_optional(&self.pool)
                .await?;

        result.ok_or(ContentStorageError::NotFound)
    }

    /// Delete content from content_blobs table by content ID
    pub async fn delete_content(&self, content_id: &str) -> Result<(), ContentStorageError> {
        let rows_affected = sqlx::query("DELETE FROM content_blobs WHERE id = $1")
            .bind(content_id)
            .execute(&self.pool)
            .await?
            .rows_affected();

        if rows_affected == 0 {
            return Err(ContentStorageError::NotFound);
        }

        Ok(())
    }

    /// Store content as string (convenience method)
    pub async fn store_text(&self, content: String) -> Result<String, ContentStorageError> {
        self.store_content_with_type(content.as_bytes(), Some("text/plain"))
            .await
    }

    /// Retrieve content as string (convenience method)
    pub async fn get_text(&self, content_id: &str) -> Result<String, ContentStorageError> {
        let bytes = self.get_content(content_id).await?;
        Ok(String::from_utf8_lossy(&bytes).to_string())
    }

    /// Get content size without loading the full content
    pub async fn get_content_size(&self, content_id: &str) -> Result<i64, ContentStorageError> {
        let size: Option<i64> =
            sqlx::query_scalar("SELECT size_bytes FROM content_blobs WHERE id = $1")
                .bind(content_id)
                .fetch_optional(&self.pool)
                .await?;

        size.ok_or(ContentStorageError::NotFound)
    }

    /// Batch fetch content for multiple content IDs efficiently
    pub async fn batch_get_text(
        &self,
        content_ids: Vec<String>,
    ) -> Result<HashMap<String, String>, ContentStorageError> {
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

            let rows = query_builder.fetch_all(&self.pool).await?;

            for row in rows {
                let id: String = row.get("id");
                let content: Vec<u8> = row.get("content");
                let content_str = String::from_utf8_lossy(&content).to_string();
                results.insert(id, content_str);
            }
        }

        Ok(results)
    }

    /// Get content metadata without loading the content itself
    pub async fn get_content_metadata(
        &self,
        content_id: &str,
    ) -> Result<ContentMetadata, ContentStorageError> {
        let result: Option<(Option<String>, i64, String)> = sqlx::query_as(
            "SELECT content_type, size_bytes, sha256_hash FROM content_blobs WHERE id = $1",
        )
        .bind(content_id)
        .fetch_optional(&self.pool)
        .await?;

        match result {
            Some((content_type, size_bytes, sha256_hash)) => Ok(ContentMetadata {
                content_type,
                size_bytes,
                sha256_hash,
            }),
            None => Err(ContentStorageError::NotFound),
        }
    }

    /// Find content by SHA256 hash (for deduplication)
    pub async fn find_by_hash(
        &self,
        sha256_hash: &str,
    ) -> Result<Option<String>, ContentStorageError> {
        let result: Option<String> =
            sqlx::query_scalar("SELECT id FROM content_blobs WHERE sha256_hash = $1 LIMIT 1")
                .bind(sha256_hash)
                .fetch_optional(&self.pool)
                .await?;

        Ok(result)
    }
}
