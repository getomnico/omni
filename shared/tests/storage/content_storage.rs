use shared::content_storage::{ContentStorage, ContentStorageError};
use shared::test_environment::TestEnvironment;

#[tokio::test]
async fn test_content_storage() {
    let env = TestEnvironment::new().await.unwrap();
    let content_storage = ContentStorage::new(env.db_pool.pool().clone());

    // Test storing and retrieving content
    let test_content = b"Hello, World! This is a test content.";
    let content_id = content_storage.store_content(test_content).await.unwrap();

    let retrieved_content = content_storage.get_content(&content_id).await.unwrap();
    assert_eq!(test_content, retrieved_content.as_slice());

    // Test content size
    let size = content_storage.get_content_size(&content_id).await.unwrap();
    assert_eq!(size, test_content.len() as i64);

    // Test text convenience methods
    let text_content = "This is a text content";
    let text_content_id = content_storage
        .store_text(text_content.to_string())
        .await
        .unwrap();

    let retrieved_text = content_storage.get_text(&text_content_id).await.unwrap();
    assert_eq!(text_content, retrieved_text);

    // Test content metadata
    let metadata = content_storage
        .get_content_metadata(&text_content_id)
        .await
        .unwrap();
    assert_eq!(metadata.content_type, Some("text/plain".to_string()));
    assert_eq!(metadata.size_bytes, text_content.len() as i64);

    // Test deletion
    content_storage.delete_content(&content_id).await.unwrap();

    // Verify content is deleted
    let result = content_storage.get_content(&content_id).await;
    assert!(matches!(result, Err(ContentStorageError::NotFound)));
}

#[tokio::test]
async fn test_batch_get_text() {
    let env = TestEnvironment::new().await.unwrap();
    let content_storage = ContentStorage::new(env.db_pool.pool().clone());

    // Store multiple pieces of content
    let content1 = "First document content";
    let content2 = "Second document content";
    let content3 = "Third document content";

    let content_id1 = content_storage
        .store_text(content1.to_string())
        .await
        .unwrap();
    let content_id2 = content_storage
        .store_text(content2.to_string())
        .await
        .unwrap();
    let content_id3 = content_storage
        .store_text(content3.to_string())
        .await
        .unwrap();

    // Batch fetch all content
    let content_ids = vec![
        content_id1.clone(),
        content_id2.clone(),
        content_id3.clone(),
    ];
    let results = content_storage.batch_get_text(content_ids).await.unwrap();

    // Verify all content is retrieved correctly
    assert_eq!(results.len(), 3);
    assert_eq!(results.get(&content_id1).unwrap(), content1);
    assert_eq!(results.get(&content_id2).unwrap(), content2);
    assert_eq!(results.get(&content_id3).unwrap(), content3);

    // Test with empty content IDs list
    let empty_results = content_storage.batch_get_text(vec![]).await.unwrap();
    assert!(empty_results.is_empty());

    // Test with non-existent content ID mixed in
    let fake_id = "01234567890123456789012345".to_string();
    let mixed_ids = vec![content_id1.clone(), fake_id.clone(), content_id2.clone()];
    let mixed_results = content_storage.batch_get_text(mixed_ids).await.unwrap();
    assert_eq!(mixed_results.len(), 2);
    assert_eq!(mixed_results.get(&content_id1).unwrap(), content1);
    assert_eq!(mixed_results.get(&content_id2).unwrap(), content2);
    assert!(!mixed_results.contains_key(&fake_id));
}

#[tokio::test]
async fn test_content_deduplication() {
    let env = TestEnvironment::new().await.unwrap();
    let content_storage = ContentStorage::new(env.db_pool.pool().clone());

    // Store the same content twice
    let content = "This is duplicate content";
    let content_id1 = content_storage
        .store_text(content.to_string())
        .await
        .unwrap();
    let content_id2 = content_storage
        .store_text(content.to_string())
        .await
        .unwrap();

    // Identical content should reuse the existing content-addressed blob.
    assert_eq!(content_id1, content_id2);

    let metadata1 = content_storage
        .get_content_metadata(&content_id1)
        .await
        .unwrap();
    let metadata2 = content_storage
        .get_content_metadata(&content_id2)
        .await
        .unwrap();
    assert_eq!(metadata1.sha256_hash, metadata2.sha256_hash);

    // Test finding by hash
    let found_id = content_storage
        .find_by_hash(&metadata1.sha256_hash)
        .await
        .unwrap();
    assert!(found_id.is_some());
}
