//! Keeps the documents of some personal sources for their owner only.
//!
//! The app's own sharing doesn't matter for these sources. Their login, and sometimes the server
//! behind it, is the user's own, so nothing they send may reach other users, and nothing may
//! change who is in a group or in the people directory.

use crate::handlers::ApiError;
use shared::SourceRepository;
use shared::db::repositories::SourceReaders;
use shared::models::{ConnectorEvent, DocumentPermissions};
use sqlx::PgPool;

/// Every event of a connector passes through here before it is queued.
pub async fn limit_to_sole_reader(
    pool: &PgPool,
    source_id: &str,
    events: Vec<ConnectorEvent>,
) -> Result<Vec<ConnectorEvent>, ApiError> {
    let readers = SourceRepository::new(pool)
        .find_readers(source_id)
        .await
        .map_err(|e| ApiError::Internal(format!("Failed to check who may read: {e}")))?;
    match readers {
        SourceReaders::AsSent => Ok(events),
        SourceReaders::Only(email) => Ok(events
            .into_iter()
            .filter_map(|event| limit(event, &email))
            .collect()),
        SourceReaders::Unknown => Err(ApiError::Forbidden(format!(
            "Source {source_id} has its owner's login but isn't set up for it. Disconnect it and connect it again."
        ))),
    }
}

fn limit(mut event: ConnectorEvent, email: &str) -> Option<ConnectorEvent> {
    let only_reader = || DocumentPermissions {
        public: false,
        users: vec![email.to_string()],
        groups: vec![],
    };
    match &mut event {
        ConnectorEvent::DocumentCreated { permissions, .. } => *permissions = only_reader(),
        // Also set where the connector sent none, which would keep what is stored.
        ConnectorEvent::DocumentUpdated { permissions, .. } => *permissions = Some(only_reader()),
        ConnectorEvent::DocumentDeleted { .. } => {}
        ConnectorEvent::GroupMembershipSync { .. }
        | ConnectorEvent::PersonSync { .. }
        | ConnectorEvent::PersonDeleted { .. } => return None,
    }
    Some(event)
}
