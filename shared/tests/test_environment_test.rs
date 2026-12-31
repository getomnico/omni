use shared::test_environment::TestEnvironment;

#[tokio::test]
async fn test_environment_setup() {
    let env = TestEnvironment::new().await.unwrap();

    // Test database connection
    let result = sqlx::query("SELECT 1 as test")
        .fetch_one(env.db_pool.pool())
        .await;
    assert!(result.is_ok());

    // Test Redis connection
    let mut conn = env
        .redis_client
        .get_multiplexed_async_connection()
        .await
        .unwrap();
    let result: String = redis::cmd("PING").query_async(&mut conn).await.unwrap();
    assert_eq!(result, "PONG");

    // Test mock AI server
    let client = reqwest::Client::new();
    let response = client
        .get(&format!("{}/health", env.mock_ai_server.base_url))
        .send()
        .await
        .unwrap();
    assert!(response.status().is_success());
}
