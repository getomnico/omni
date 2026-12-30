use shared::ObjectStorage;
use shared::storage::StorageError;
use shared::storage::postgres::PostgresStorage;
use shared::test_environment::TestEnvironment;

#[tokio::test]
async fn test_postgres_storage() {
    let env = TestEnvironment::new().await.unwrap();
    let storage = PostgresStorage::new(env.db_pool.pool().clone());

    // Test storing and retrieving content
    let test_content = b"Hello, World! This is a test content.";
    let content_id = storage.store_content(test_content, None).await.unwrap();

    let retrieved_content = storage.get_content(&content_id).await.unwrap();
    assert_eq!(test_content, retrieved_content.as_slice());

    // Test content size
    let size = storage.get_content_size(&content_id).await.unwrap();
    assert_eq!(size, test_content.len() as i64);

    // Test text convenience methods
    let text_content = "This is a text content";
    let text_content_id = storage.store_text(text_content, None).await.unwrap();

    let retrieved_text = storage.get_text(&text_content_id).await.unwrap();
    assert_eq!(text_content, retrieved_text);

    // Test content metadata
    let metadata = storage
        .get_content_metadata(&text_content_id)
        .await
        .unwrap();
    assert_eq!(metadata.content_type, Some("text/plain".to_string()));
    assert_eq!(metadata.size_bytes, text_content.len() as i64);

    // Test deletion
    storage.delete_content(&content_id).await.unwrap();

    // Verify content is deleted
    let result = storage.get_content(&content_id).await;
    assert!(matches!(result, Err(StorageError::NotFound(_))));
}

#[tokio::test]
async fn test_batch_get_text() {
    let env = TestEnvironment::new().await.unwrap();
    let storage = PostgresStorage::new(env.db_pool.pool().clone());

    // Store multiple pieces of content
    let content1 = "First document content";
    let content2 = "Second document content";
    let content3 = "Third document content";

    let content_id1 = storage.store_text(content1, None).await.unwrap();
    let content_id2 = storage.store_text(content2, None).await.unwrap();
    let content_id3 = storage.store_text(content3, None).await.unwrap();

    // Batch fetch all content
    let content_ids = vec![
        content_id1.clone(),
        content_id2.clone(),
        content_id3.clone(),
    ];
    let results = storage.batch_get_text(content_ids).await.unwrap();

    // Verify all content is retrieved correctly
    assert_eq!(results.len(), 3);
    assert_eq!(results.get(&content_id1).unwrap(), content1);
    assert_eq!(results.get(&content_id2).unwrap(), content2);
    assert_eq!(results.get(&content_id3).unwrap(), content3);

    // Test with empty content IDs list
    let empty_results = storage.batch_get_text(vec![]).await.unwrap();
    assert!(empty_results.is_empty());

    // Test with non-existent content ID mixed in
    let fake_id = "01234567890123456789012345".to_string();
    let mixed_ids = vec![content_id1.clone(), fake_id.clone(), content_id2.clone()];
    let mixed_results = storage.batch_get_text(mixed_ids).await.unwrap();
    assert_eq!(mixed_results.len(), 2);
    assert_eq!(mixed_results.get(&content_id1).unwrap(), content1);
    assert_eq!(mixed_results.get(&content_id2).unwrap(), content2);
    assert!(!mixed_results.contains_key(&fake_id));
}

#[tokio::test]
async fn test_content_deduplication() {
    let env = TestEnvironment::new().await.unwrap();
    let storage = PostgresStorage::new(env.db_pool.pool().clone());

    let content = "This is duplicate content";
    let content_id1 = storage.store_text(content, None).await.unwrap();
    let content_id2 = storage.store_text(content, None).await.unwrap();

    // Content-addressed storage: same content must produce the same id.
    assert_eq!(content_id1, content_id2);

    let metadata = storage.get_content_metadata(&content_id1).await.unwrap();
    let found_id = storage.find_by_hash(&metadata.sha256_hash).await.unwrap();
    assert_eq!(found_id.as_deref(), Some(content_id1.as_str()));
}
