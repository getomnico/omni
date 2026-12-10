#[cfg(test)]
mod tests {
    use shared::DocumentRepository;
    use shared::test_environment::TestEnvironment;
    use shared::test_utils::create_test_documents;

    #[tokio::test]
    async fn test_fetch_random_documents_exclusions() {
        let env = TestEnvironment::new().await.unwrap();
        let ids = create_test_documents(env.db_pool.pool()).await.unwrap();
        let repo = DocumentRepository::new(env.db_pool.pool());

        let all = repo
            .fetch_random_documents("user1", &[], ids.len(), &[], &[])
            .await
            .unwrap();
        assert!(
            !all.is_empty(),
            "an empty exclude list must exclude nothing"
        );

        let excluded = vec![all[0].id.clone()];
        let rest = repo
            .fetch_random_documents("user1", &[], ids.len(), &[], &excluded)
            .await
            .unwrap();
        assert_eq!(rest.len(), all.len() - 1);
        assert!(rest.iter().all(|d| d.id != excluded[0]));
    }
}
