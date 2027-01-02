use std::sync::Arc;

use axum::extract::{Query, State};
use axum::http::StatusCode;
use axum::routing::post;
use axum::{Json, Router};
use serde::Deserialize;
use tracing::{error, info, warn};

use crate::models::AtlassianWebhookEvent;
use crate::sync::{SyncManager, WebhookSender};

#[derive(Clone)]
struct RoutesState {
    sync_manager: Arc<SyncManager>,
}

#[derive(Debug, Deserialize)]
struct WebhookQuery {
    source_id: String,
    token: Option<String>,
}

pub fn build_router(sync_manager: Arc<SyncManager>) -> Router {
    Router::new()
        .route("/webhook", post(handle_webhook))
        .with_state(RoutesState { sync_manager })
}

async fn handle_webhook(
    State(state): State<RoutesState>,
    Query(query): Query<WebhookQuery>,
    Json(event): Json<AtlassianWebhookEvent>,
) -> StatusCode {
    let source_id = query.source_id;
    let sync_manager = state.sync_manager.clone();

    let sender = match sync_manager
        .identify_webhook_sender(&source_id, query.token.as_deref())
        .await
    {
        Ok(sender) => sender,
        Err(e) => {
            error!("Failed to check a webhook event for source {source_id}: {e}");
            return StatusCode::SERVICE_UNAVAILABLE;
        }
    };
    if sender == WebhookSender::Unknown {
        warn!("Refused a webhook event without the token of source {source_id}");
        return StatusCode::UNAUTHORIZED;
    }

    info!(
        "Received webhook event '{}' for source {}",
        event.webhook_event, source_id
    );

    tokio::spawn(async move {
        let result = match sender {
            WebhookSender::Atlassian => sync_manager.handle_webhook_event(&source_id, event).await,
            _ => {
                sync_manager
                    .sync_to_replace_webhook(&source_id, &event)
                    .await
            }
        };
        if let Err(e) = result {
            error!(
                "Failed to handle webhook event for source {}: {}",
                source_id, e
            );
        }
    });

    StatusCode::OK
}
