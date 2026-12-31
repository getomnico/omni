use shared::storage::StorageError;
use shared::storage::factory::{StorageBackend, StorageFactory};
use shared::test_environment::TestEnvironment;
use tokio::sync::Mutex;

// These tests set the same process-wide variables, so they take turns.
static STORAGE_ENV: Mutex<()> = Mutex::const_new(());

#[tokio::test]
async fn test_factory_postgres() {
    let _storage_env = STORAGE_ENV.lock().await;

    // Set environment to use Postgres
    // TODO: Audit that the environment access only happens in single-threaded code.
    unsafe { std::env::set_var("STORAGE_BACKEND", "postgres") };

    let env = TestEnvironment::new().await.unwrap();
    let storage = StorageFactory::from_env(env.db_pool.pool().clone())
        .await
        .unwrap();

    // Test basic operations
    let content = b"test content";
    let content_id = storage.store_content(content, None).await.unwrap();
    let retrieved = storage.get_content(&content_id).await.unwrap();
    assert_eq!(content, retrieved.as_slice());

    // Cleanup
    storage.delete_content(&content_id).await.unwrap();
}

#[tokio::test]
async fn test_factory_s3_without_config() {
    let _storage_env = STORAGE_ENV.lock().await;

    // Set environment to use S3 without required config
    // TODO: Audit that the environment access only happens in single-threaded code.
    unsafe { std::env::set_var("STORAGE_BACKEND", "s3") };
    // TODO: Audit that the environment access only happens in single-threaded code.
    unsafe { std::env::remove_var("S3_BUCKET") };

    let env = TestEnvironment::new().await.unwrap();
    let result = StorageFactory::from_env(env.db_pool.pool().clone()).await;

    // Should fail because S3_BUCKET is not set
    assert!(matches!(result, Err(StorageError::Config(_))));

    // Cleanup
    // TODO: Audit that the environment access only happens in single-threaded code.
    unsafe { std::env::set_var("STORAGE_BACKEND", "postgres") };
}

#[tokio::test]
async fn test_factory_explicit_creation() {
    let env = TestEnvironment::new().await.unwrap();

    // Create PostgreSQL storage explicitly
    let storage = StorageFactory::create(
        StorageBackend::Postgres,
        Some(env.db_pool.pool().clone()),
        None,
        None,
        None,
    )
    .await
    .unwrap();

    // Test basic operations
    let content = b"test content";
    let content_id = storage.store_content(content, None).await.unwrap();
    let retrieved = storage.get_content(&content_id).await.unwrap();
    assert_eq!(content, retrieved.as_slice());

    // Cleanup
    storage.delete_content(&content_id).await.unwrap();
}
