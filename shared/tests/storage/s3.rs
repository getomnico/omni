use shared::ObjectStorage;
use shared::storage::StorageError;
use shared::storage::s3::S3Storage;
use shared::test_environment::{TestEnvironment, TestS3};

async fn create_test_storage() -> (S3Storage, TestEnvironment, TestS3) {
    let env = TestEnvironment::new().await.unwrap();
    let bucket = "test-omni-content";
    let s3 = TestS3::start(bucket).await.unwrap();
    let region = "us-east-1";
    let storage = S3Storage::new(
        bucket.to_string(),
        Some(region.to_string()),
        Some(s3.endpoint.clone()),
        env.db_pool.pool().clone(),
    )
    .await
    .unwrap();
    (storage, env, s3)
}

#[tokio::test]
async fn test_s3_storage_basic_operations() {
    let (storage, _env, _s3) = create_test_storage().await;

    // Test storing and retrieving content without prefix
    let test_content = b"Hello, S3! This is a test content.";
    let content_id = storage.store_content(test_content, None).await.unwrap();

    let retrieved_content = storage.get_content(&content_id).await.unwrap();
    assert_eq!(test_content, retrieved_content.as_slice());

    // Test content size
    let size = storage.get_content_size(&content_id).await.unwrap();
    assert_eq!(size, test_content.len() as i64);

    // Test deletion
    storage.delete_content(&content_id).await.unwrap();

    // Verify content is deleted
    let result = storage.get_content(&content_id).await;
    assert!(matches!(result, Err(StorageError::NotFound(_))));
}

#[tokio::test]
async fn test_s3_storage_with_content_type() {
    let (storage, _env, _s3) = create_test_storage().await;

    let text_content = "This is a text content";
    let content_id = storage.store_text(text_content, None).await.unwrap();

    let retrieved_text = storage.get_text(&content_id).await.unwrap();
    assert_eq!(text_content, retrieved_text);

    let metadata = storage.get_content_metadata(&content_id).await.unwrap();
    assert_eq!(metadata.content_type, Some("text/plain".to_string()));
    assert_eq!(metadata.size_bytes, text_content.len() as i64);

    // Cleanup
    storage.delete_content(&content_id).await.unwrap();
}

#[tokio::test]
async fn test_s3_batch_get_text() {
    let (storage, _env, _s3) = create_test_storage().await;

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

    // Cleanup
    storage.delete_content(&content_id1).await.unwrap();
    storage.delete_content(&content_id2).await.unwrap();
    storage.delete_content(&content_id3).await.unwrap();
}

#[tokio::test]
async fn test_s3_storage_with_prefix() {
    let (storage, _env, _s3) = create_test_storage().await;

    // Test with hierarchical prefix like {date}/{sync_run_id}
    let prefix = "2025-10/01ABC123DEF456";
    let test_content = b"Content with prefix";
    let content_id = storage
        .store_content(test_content, Some(prefix))
        .await
        .unwrap();

    // Verify content can be retrieved
    let retrieved_content = storage.get_content(&content_id).await.unwrap();
    assert_eq!(test_content, retrieved_content.as_slice());

    // Test with text content and prefix
    let text_content = "Text content with prefix";
    let text_prefix = "2025-10/01XYZ789ABC012";
    let text_content_id = storage
        .store_text(text_content, Some(text_prefix))
        .await
        .unwrap();

    let retrieved_text = storage.get_text(&text_content_id).await.unwrap();
    assert_eq!(text_content, retrieved_text);

    // Test with empty prefix (should behave like None)
    let empty_prefix = "";
    let content_id_empty = storage
        .store_text("No prefix", Some(empty_prefix))
        .await
        .unwrap();
    let retrieved_empty = storage.get_text(&content_id_empty).await.unwrap();
    assert_eq!("No prefix", retrieved_empty);

    // Test with prefix containing leading/trailing slashes
    let messy_prefix = "/2025-10/sync-run-123/";
    let content_id_messy = storage
        .store_text("Messy prefix", Some(messy_prefix))
        .await
        .unwrap();
    let retrieved_messy = storage.get_text(&content_id_messy).await.unwrap();
    assert_eq!("Messy prefix", retrieved_messy);

    // Cleanup
    storage.delete_content(&content_id).await.unwrap();
    storage.delete_content(&text_content_id).await.unwrap();
    storage.delete_content(&content_id_empty).await.unwrap();
    storage.delete_content(&content_id_messy).await.unwrap();
}
