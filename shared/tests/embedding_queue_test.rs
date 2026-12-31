#[cfg(test)]
mod tests {
    use serde_json::json;
    use shared::embedding_queue::EmbeddingQueue;
    use shared::test_environment::TestEnvironment;
    use shared::test_utils::store_encrypted_embedding_provider_config;
    use sqlx::PgPool;
    use ulid::Ulid;

    const TEST_SOURCE_ID: &str = "01JGF7V3E0Y2R1X8P5Q7W9T4N7";

    async fn insert_active_embedding_provider(pool: &PgPool) {
        let id = Ulid::new().to_string();
        sqlx::query(
            r#"
            INSERT INTO embedding_providers (id, name, provider_type, config, is_current, is_deleted)
            VALUES ($1, 'test-provider', 'local', '{"model":"test-model"}', TRUE, FALSE)
            ON CONFLICT DO NOTHING
            "#,
        )
        .bind(&id)
        .execute(pool)
        .await
        .unwrap();
    }

    async fn create_document(pool: &PgPool) -> String {
        let doc_id = Ulid::new().to_string();
        sqlx::query(
            r#"
            INSERT INTO documents (id, source_id, external_id, title, content, metadata, permissions, attributes, created_at, updated_at)
            VALUES ($1, $2, $3, 'Test Doc', 'content', '{}', '{"users":["u1"]}', '{}', NOW(), NOW())
            "#,
        )
        .bind(&doc_id)
        .bind(TEST_SOURCE_ID)
        .bind(&format!("ext-{}", &doc_id))
        .execute(pool)
        .await
        .unwrap();
        doc_id
    }

    #[tokio::test]
    async fn test_enqueue_and_dequeue_lifecycle() {
        let env = TestEnvironment::new().await.unwrap();
        let pool = env.db_pool.pool().clone();
        let queue = EmbeddingQueue::new(pool.clone());
        insert_active_embedding_provider(&pool).await;

        let doc_id = create_document(&pool).await;

        let queue_id = queue.enqueue(doc_id.clone()).await.unwrap().unwrap();
        assert!(!queue_id.is_empty());
        let task: (String, i32, serde_json::Value, Option<String>) = sqlx::query_as(
            "SELECT task_type, payload_version, payload, deduplication_key FROM tasks WHERE id = $1",
        )
        .bind(&queue_id)
        .fetch_one(&pool)
        .await
        .unwrap();
        assert_eq!(task.0, "document_embedding");
        assert_eq!(task.1, 1);
        assert_eq!(task.2["document_id"], doc_id);
        assert_eq!(task.3.as_deref(), Some(doc_id.as_str()));

        let batch = queue.dequeue_batch(10).await.unwrap();
        assert_eq!(batch.len(), 1);
        assert_eq!(batch[0].document_id, doc_id);
        assert_eq!(batch[0].status.to_string(), "processing");

        // Dequeuing again should return empty
        let batch2 = queue.dequeue_batch(10).await.unwrap();
        assert!(batch2.is_empty());
    }

    #[tokio::test]
    async fn test_enqueue_batch() {
        let env = TestEnvironment::new().await.unwrap();
        let pool = env.db_pool.pool().clone();
        let queue = EmbeddingQueue::new(pool.clone());
        insert_active_embedding_provider(&pool).await;

        let mut doc_ids = Vec::new();
        for _ in 0..3 {
            doc_ids.push(create_document(&pool).await);
        }

        let queue_ids = queue.enqueue_batch(doc_ids.clone()).await.unwrap();
        assert_eq!(queue_ids.len(), 3);

        let batch = queue.dequeue_batch(10).await.unwrap();
        assert_eq!(batch.len(), 3);
    }

    #[tokio::test]
    async fn test_enqueue_batch_missing_current_embeddings_enqueues_multiple_missing_only() {
        let env = TestEnvironment::new().await.unwrap();
        let pool = env.db_pool.pool().clone();
        let queue = EmbeddingQueue::new(pool.clone());
        insert_active_embedding_provider(&pool).await;

        let doc_with_embedding = create_document(&pool).await;
        let doc_with_active_queue = create_document(&pool).await;
        let missing_doc_1 = create_document(&pool).await;
        let missing_doc_2 = create_document(&pool).await;

        sqlx::query(
            r#"
            INSERT INTO embeddings (id, document_id, chunk_index, chunk_start_offset, chunk_end_offset, embedding, model_name, dimensions)
            VALUES ($1, $2, 0, 0, 10, '[0.1,0.2,0.3]'::vector, 'test-model', 3)
            "#,
        )
        .bind(Ulid::new().to_string())
        .bind(&doc_with_embedding)
        .execute(&pool)
        .await
        .unwrap();

        queue
            .enqueue(doc_with_active_queue.clone())
            .await
            .unwrap()
            .unwrap();

        let queue_ids = queue
            .enqueue_batch_missing_current_embeddings(vec![
                doc_with_embedding.clone(),
                doc_with_active_queue.clone(),
                missing_doc_1.clone(),
                missing_doc_2.clone(),
            ])
            .await
            .unwrap();
        assert_eq!(queue_ids.len(), 2);

        let queued_missing_doc_count: (i64,) = sqlx::query_as(
            r#"
            SELECT COUNT(*)
            FROM tasks
            WHERE task_type = 'document_embedding'
              AND deduplication_key = ANY($1)
            "#,
        )
        .bind(vec![missing_doc_1, missing_doc_2])
        .fetch_one(&pool)
        .await
        .unwrap();
        assert_eq!(queued_missing_doc_count.0, 2);

        let skipped_doc_count: (i64,) = sqlx::query_as(
            r#"
            SELECT COUNT(*)
            FROM tasks
            WHERE task_type = 'document_embedding'
              AND deduplication_key = $1
            "#,
        )
        .bind(&doc_with_embedding)
        .fetch_one(&pool)
        .await
        .unwrap();
        assert_eq!(skipped_doc_count.0, 0);

        let existing_active_queue_count: (i64,) = sqlx::query_as(
            r#"
            SELECT COUNT(*)
            FROM tasks
            WHERE task_type = 'document_embedding'
              AND deduplication_key = $1
            "#,
        )
        .bind(&doc_with_active_queue)
        .fetch_one(&pool)
        .await
        .unwrap();
        assert_eq!(existing_active_queue_count.0, 1);
    }

    #[tokio::test]
    async fn test_dequeue_picks_up_failed_with_low_retry_count() {
        let env = TestEnvironment::new().await.unwrap();
        let pool = env.db_pool.pool().clone();
        let queue = EmbeddingQueue::new(pool.clone());
        insert_active_embedding_provider(&pool).await;

        let doc_id = create_document(&pool).await;
        let queue_id = queue.enqueue(doc_id.clone()).await.unwrap().unwrap();

        // Dequeue then mark failed (retry_count becomes 1)
        let batch = queue.dequeue_batch(10).await.unwrap();
        assert_eq!(batch.len(), 1);
        queue
            .mark_failed(&queue_id, "transient error")
            .await
            .unwrap();

        // Dequeue should pick it up again (status=failed, retry_count=1 < 3)
        let batch = queue.dequeue_batch(10).await.unwrap();
        assert_eq!(batch.len(), 1);
        assert_eq!(batch[0].id, queue_id);
    }

    #[tokio::test]
    async fn test_dequeue_skips_failed_with_max_retries() {
        let env = TestEnvironment::new().await.unwrap();
        let pool = env.db_pool.pool().clone();
        let queue = EmbeddingQueue::new(pool.clone());
        insert_active_embedding_provider(&pool).await;

        let doc_id = create_document(&pool).await;
        let queue_id = queue.enqueue(doc_id.clone()).await.unwrap().unwrap();

        // Fail five times to exhaust the embedding task retry budget.
        for i in 0..5 {
            let batch = queue.dequeue_batch(10).await.unwrap();
            assert_eq!(batch.len(), 1, "Should dequeue on attempt {}", i);
            queue
                .mark_failed(&queue_id, &format!("error {}", i))
                .await
                .unwrap();
        }

        // retry_count is now 5 and the task is dead-lettered.
        let batch = queue.dequeue_batch(10).await.unwrap();
        assert!(batch.is_empty());
    }

    #[tokio::test]
    async fn test_mark_completed_batch() {
        let env = TestEnvironment::new().await.unwrap();
        let pool = env.db_pool.pool().clone();
        let queue = EmbeddingQueue::new(pool.clone());
        insert_active_embedding_provider(&pool).await;

        let doc_id = create_document(&pool).await;
        let queue_id = queue.enqueue(doc_id).await.unwrap().unwrap();

        let batch = queue.dequeue_batch(10).await.unwrap();
        assert_eq!(batch.len(), 1);

        queue.mark_completed(&[queue_id.clone()]).await.unwrap();

        let stats = queue.get_queue_stats().await.unwrap();
        assert_eq!(stats.completed, 1);
        assert_eq!(stats.processing, 0);
    }

    #[tokio::test]
    async fn test_mark_failed_batch() {
        let env = TestEnvironment::new().await.unwrap();
        let pool = env.db_pool.pool().clone();
        let queue = EmbeddingQueue::new(pool.clone());
        insert_active_embedding_provider(&pool).await;

        let mut ids = Vec::new();
        for _ in 0..2 {
            let doc_id = create_document(&pool).await;
            let qid = queue.enqueue(doc_id).await.unwrap().unwrap();
            ids.push(qid);
        }

        queue.dequeue_batch(10).await.unwrap();

        queue
            .mark_failed_batch(&ids, "batch processing error")
            .await
            .unwrap();

        let stats = queue.get_queue_stats().await.unwrap();
        assert_eq!(stats.pending, 2);
    }

    #[tokio::test]
    async fn test_recover_stale_processing_items() {
        let env = TestEnvironment::new().await.unwrap();
        let pool = env.db_pool.pool().clone();
        let queue = EmbeddingQueue::new(pool.clone());
        insert_active_embedding_provider(&pool).await;

        let doc_id = create_document(&pool).await;
        queue.enqueue(doc_id.clone()).await.unwrap().unwrap();

        // Claim the task with a 900-second lease, then make its last update
        // older than the requested 300-second stale threshold. Recovery must
        // honor the threshold rather than waiting for lease expiry.
        queue.dequeue_batch(10).await.unwrap();
        sqlx::query(
            "UPDATE tasks SET updated_at = clock_timestamp() - INTERVAL '10 minutes', lease_expires_at = clock_timestamp() + INTERVAL '10 minutes' WHERE deduplication_key = $1",
        )
        .bind(&doc_id)
        .execute(&pool)
        .await
        .unwrap();

        let recovered = queue.recover_stale_processing_items(300).await.unwrap();
        assert_eq!(recovered, 1);

        // Should be pending again and dequeue-able
        let batch = queue.dequeue_batch(10).await.unwrap();
        assert_eq!(batch.len(), 1);
    }

    #[tokio::test]
    async fn test_queue_stats() {
        let env = TestEnvironment::new().await.unwrap();
        let pool = env.db_pool.pool().clone();
        let queue = EmbeddingQueue::new(pool.clone());
        insert_active_embedding_provider(&pool).await;

        let stats = queue.get_queue_stats().await.unwrap();
        assert_eq!(stats.pending, 0);
        assert_eq!(stats.processing, 0);
        assert_eq!(stats.completed, 0);
        assert_eq!(stats.failed, 0);

        // Add 3 items
        for _ in 0..3 {
            let doc_id = create_document(&pool).await;
            queue.enqueue(doc_id).await.unwrap().unwrap();
        }

        let stats = queue.get_queue_stats().await.unwrap();
        assert_eq!(stats.pending, 3);

        // Dequeue 2
        queue.dequeue_batch(2).await.unwrap();
        let stats = queue.get_queue_stats().await.unwrap();
        assert_eq!(stats.pending, 1);
        assert_eq!(stats.processing, 2);
    }

    #[tokio::test]
    async fn test_enqueue_skipped_without_active_provider() {
        let env = TestEnvironment::new().await.unwrap();
        let pool = env.db_pool.pool().clone();
        let queue = EmbeddingQueue::new(pool.clone());
        sqlx::query("UPDATE embedding_providers SET is_current = FALSE")
            .execute(&pool)
            .await
            .unwrap();

        let doc_id = create_document(&pool).await;

        let result = queue.enqueue(doc_id).await.unwrap();
        assert!(result.is_none());

        let mut doc_ids = Vec::new();
        for _ in 0..3 {
            doc_ids.push(create_document(&pool).await);
        }

        let ids = queue.enqueue_batch(doc_ids).await.unwrap();
        assert!(ids.is_empty());

        let stats = queue.get_queue_stats().await.unwrap();
        assert_eq!(stats.pending, 0);
    }

    fn ensure_encryption_env() {
        // TODO: Audit that the environment access only happens in single-threaded code.
        unsafe {
            std::env::set_var(
                "ENCRYPTION_KEY",
                "test_master_key_that_is_long_enough_32_chars",
            )
        };
        // TODO: Audit that the environment access only happens in single-threaded code.
        unsafe { std::env::set_var("ENCRYPTION_SALT", "test_salt_16_chars") };
    }

    async fn insert_embedding(pool: &PgPool, doc_id: &str, model_name: &str) {
        sqlx::query(
            r#"
            INSERT INTO embeddings (id, document_id, chunk_index, chunk_start_offset, chunk_end_offset, embedding, model_name, dimensions)
            VALUES ($1, $2, 0, 0, 10, '[0.1,0.2,0.3]'::vector, $3, 3)
            "#,
        )
        .bind(Ulid::new().to_string())
        .bind(doc_id)
        .bind(model_name)
        .execute(pool)
        .await
        .unwrap();
    }

    async fn embedding_task_keys(pool: &PgPool) -> Vec<String> {
        sqlx::query_scalar(
            "SELECT deduplication_key FROM tasks WHERE task_type = 'document_embedding' ORDER BY deduplication_key",
        )
        .fetch_all(pool)
        .await
        .unwrap()
    }

    /// omni-web stores the whole provider config encrypted, so the model can't
    /// be read with `config->>'model'`. Reading it that way compared every
    /// embedding with NULL and requeued every unchanged document on each sync.
    #[tokio::test]
    async fn test_missing_current_embeddings_reads_model_from_encrypted_config() {
        ensure_encryption_env();
        let env = TestEnvironment::new().await.unwrap();
        let pool = env.db_pool.pool().clone();
        let queue = EmbeddingQueue::new(pool.clone());
        store_encrypted_embedding_provider_config(
            &pool,
            &json!({
                "model": "text-embedding-3-small",
                "apiKey": "sk-test",
                "apiUrl": "https://api.openai.com/v1",
                "maxModelLen": 8192,
            }),
        )
        .await
        .unwrap();

        let embedded_with_current_model = create_document(&pool).await;
        insert_embedding(
            &pool,
            &embedded_with_current_model,
            "text-embedding-3-small",
        )
        .await;
        let embedded_with_previous_model = create_document(&pool).await;
        insert_embedding(&pool, &embedded_with_previous_model, "test-model").await;
        let not_embedded = create_document(&pool).await;

        let queued = queue
            .enqueue_batch_missing_current_embeddings(vec![
                embedded_with_current_model.clone(),
                embedded_with_previous_model.clone(),
                not_embedded.clone(),
            ])
            .await
            .unwrap();

        assert_eq!(queued.len(), 2);
        let mut expected = vec![embedded_with_previous_model, not_embedded];
        expected.sort();
        assert_eq!(embedding_task_keys(&pool).await, expected);
    }

    /// omni-ai trims the configured model before writing it to
    /// `embeddings.model_name`, so the comparison has to as well.
    #[tokio::test]
    async fn test_missing_current_embeddings_trims_configured_model() {
        ensure_encryption_env();
        let env = TestEnvironment::new().await.unwrap();
        let pool = env.db_pool.pool().clone();
        let queue = EmbeddingQueue::new(pool.clone());
        store_encrypted_embedding_provider_config(
            &pool,
            &json!({ "model": "  text-embedding-3-small \n", "apiKey": "sk-test" }),
        )
        .await
        .unwrap();

        let doc_id = create_document(&pool).await;
        insert_embedding(&pool, &doc_id, "text-embedding-3-small").await;

        let queued = queue
            .enqueue_batch_missing_current_embeddings(vec![doc_id])
            .await
            .unwrap();

        assert!(queued.is_empty());
    }

    #[tokio::test]
    async fn test_missing_current_embeddings_fails_on_undecryptable_config() {
        ensure_encryption_env();
        let env = TestEnvironment::new().await.unwrap();
        let pool = env.db_pool.pool().clone();
        let queue = EmbeddingQueue::new(pool.clone());
        sqlx::query(
            r#"
            UPDATE embedding_providers
            SET config = '{"version": 1, "encrypted_data": {"data": "AAAAAAAAAAAAAAAAAAAAAA==", "nonce": "AAAAAAAAAAAAAAAA", "salt": "AAAAAAAAAAAAAAAAAAAAAA=="}}'
            WHERE is_current = TRUE
            "#,
        )
        .execute(&pool)
        .await
        .unwrap();

        let doc_id = create_document(&pool).await;
        let result = queue
            .enqueue_batch_missing_current_embeddings(vec![doc_id])
            .await;

        assert!(result.is_err());
        assert!(embedding_task_keys(&pool).await.is_empty());
    }

    #[tokio::test]
    async fn test_missing_current_embeddings_skipped_without_active_provider() {
        let env = TestEnvironment::new().await.unwrap();
        let pool = env.db_pool.pool().clone();
        let queue = EmbeddingQueue::new(pool.clone());
        sqlx::query("UPDATE embedding_providers SET is_current = FALSE")
            .execute(&pool)
            .await
            .unwrap();

        let doc_id = create_document(&pool).await;
        let queued = queue
            .enqueue_batch_missing_current_embeddings(vec![doc_id])
            .await
            .unwrap();

        assert!(queued.is_empty());
        assert!(embedding_task_keys(&pool).await.is_empty());
    }
}
