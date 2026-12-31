#[cfg(test)]
mod tests {
    use shared::db::DatabaseError;
    use shared::db::repositories::{
        ConnectorOrigin, ConnectorRegistration, ConnectorRegistryRepository, DeliveryMode,
        SourceTypeRegistration,
    };
    use shared::test_environment::TestEnvironment;

    const SEED_USER_ID: &str = "01JGF7V3E0Y2R1X8P5Q7W9T4N6";

    fn registration(
        id: &str,
        delivery_mode: DeliveryMode,
        types: &[(&str, &[&str])],
    ) -> ConnectorRegistration {
        ConnectorRegistration {
            id: id.to_string(),
            display_name: id.to_string(),
            description: None,
            origin: Some(ConnectorOrigin::External),
            delivery_mode,
            source_types: types
                .iter()
                .map(|(slug, aliases)| SourceTypeRegistration {
                    slug: slug.to_string(),
                    aliases: aliases.iter().map(|alias| alias.to_string()).collect(),
                    default_sync_interval_seconds: None,
                })
                .collect(),
        }
    }

    async fn repo() -> (TestEnvironment, ConnectorRegistryRepository) {
        let env = TestEnvironment::new().await.unwrap();
        let repo = ConnectorRegistryRepository::new(env.db_pool.pool().clone());
        (env, repo)
    }

    #[tokio::test]
    async fn built_in_types_are_seeded_with_their_aliases() {
        let (_env, repo) = repo().await;
        let types = repo.list_source_type_aliases().await.unwrap();
        let aliases_of = |slug: &str| {
            types
                .iter()
                .find(|entry| entry.source_type == slug)
                .unwrap_or_else(|| panic!("{slug} not seeded"))
                .aliases
                .clone()
        };
        assert_eq!(aliases_of("google_drive"), vec!["drive", "gdrive"]);
        for slug in ["gmail", "imap", "outlook"] {
            assert_eq!(aliases_of(slug), vec!["email", "mail"], "{slug}");
        }
        assert_eq!(
            repo.find_delivery_mode("slack").await.unwrap(),
            Some(DeliveryMode::Pull)
        );
        assert_eq!(
            repo.find_default_sync_interval("snowflake").await.unwrap(),
            Some(21600)
        );
    }

    #[tokio::test]
    async fn registering_is_idempotent_and_updates_aliases() {
        let (_env, repo) = repo().await;
        repo.register(&registration(
            "acme",
            DeliveryMode::Pull,
            &[("acme_wiki", &["wiki2"])],
        ))
        .await
        .unwrap();
        repo.register(&registration(
            "acme",
            DeliveryMode::Pull,
            &[("acme_wiki", &["aw"])],
        ))
        .await
        .unwrap();
        let types = repo.list_source_type_aliases().await.unwrap();
        let entry = types.iter().find(|e| e.source_type == "acme_wiki").unwrap();
        assert_eq!(entry.aliases, vec!["aw"]);
    }

    #[tokio::test]
    async fn another_connector_cannot_take_a_slug() {
        let (_env, repo) = repo().await;
        let error = repo
            .register(&registration(
                "squatter",
                DeliveryMode::Pull,
                &[("gmail", &[])],
            ))
            .await
            .unwrap_err();
        assert!(
            matches!(&error, DatabaseError::ConstraintViolation(m) if m.contains("owned by connector 'google'")),
            "{error:?}"
        );
    }

    #[tokio::test]
    async fn aliases_cannot_equal_any_slug() {
        let (_env, repo) = repo().await;
        let alias_is_slug = repo
            .register(&registration(
                "acme",
                DeliveryMode::Pull,
                &[("acme_wiki", &["slack"])],
            ))
            .await;
        assert!(alias_is_slug.is_err());

        // A new slug that is an existing alias is also refused.
        let slug_is_alias = repo
            .register(&registration("acme", DeliveryMode::Pull, &[("drive", &[])]))
            .await;
        assert!(slug_is_alias.is_err());
    }

    #[tokio::test]
    async fn aliases_may_be_shared_between_types() {
        let (_env, repo) = repo().await;
        repo.register(&registration(
            "acme",
            DeliveryMode::Pull,
            &[("acme_mail", &["mail"])],
        ))
        .await
        .unwrap();
    }

    #[tokio::test]
    async fn push_connectors_are_not_pull() {
        let (_env, repo) = repo().await;
        repo.register(&registration("scim", DeliveryMode::Push, &[("scim", &[])]))
            .await
            .unwrap();
        assert_eq!(
            repo.find_delivery_mode("scim").await.unwrap(),
            Some(DeliveryMode::Push)
        );
        let modes = repo.delivery_modes().await.unwrap();
        assert_eq!(modes.get("scim"), Some(&DeliveryMode::Push));
        assert_eq!(modes.get("slack"), Some(&DeliveryMode::Pull));

        // A container cannot register under a push connector's id.
        let error = repo
            .register(&registration("scim", DeliveryMode::Pull, &[("scim", &[])]))
            .await;
        assert!(error.is_err());
    }

    #[tokio::test]
    async fn pull_connectors_are_listed_with_their_description() {
        let (_env, repo) = repo().await;
        let mut acme = registration(
            "acme",
            DeliveryMode::Pull,
            &[("acme_docs", &[]), ("acme_tickets", &[])],
        );
        acme.description = Some("Search Acme docs and tickets".to_string());
        repo.register(&acme).await.unwrap();
        repo.register(&registration("scim", DeliveryMode::Push, &[("scim", &[])]))
            .await
            .unwrap();

        let connectors = repo.list_pull_connectors().await.unwrap();
        let listed = connectors
            .iter()
            .find(|connector| connector.id == "acme")
            .expect("acme is listed");
        assert_eq!(
            listed.description.as_deref(),
            Some("Search Acme docs and tickets")
        );
        assert_eq!(listed.origin, ConnectorOrigin::External);
        let mut source_types = listed.source_types.clone();
        source_types.sort();
        assert_eq!(source_types, ["acme_docs", "acme_tickets"]);
        assert!(connectors.iter().all(|connector| connector.id != "scim"));
    }

    #[tokio::test]
    async fn sources_need_a_registered_source_type() {
        let (env, repo) = repo().await;
        let insert = |source_type: &'static str| {
            let pool = env.db_pool.pool().clone();
            async move {
                sqlx::query(
                    "INSERT INTO sources (id, name, source_type, config, created_by)
                     VALUES ($1, 'test', $2, '{}', $3)",
                )
                .bind(format!("src-{source_type}"))
                .bind(source_type)
                .bind(SEED_USER_ID)
                .execute(&pool)
                .await
            }
        };
        assert!(insert("unregistered_type").await.is_err());
        repo.register(&registration(
            "acme",
            DeliveryMode::Pull,
            &[("unregistered_type", &[])],
        ))
        .await
        .unwrap();
        assert!(insert("unregistered_type").await.is_ok());
    }
}
