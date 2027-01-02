use omni_connector_sdk::{ConnectorEvent, SyncContext};
use std::collections::BTreeMap;
use tracing::{info, warn};

use crate::access::{ViewerGroup, atlassian_group_name};
use crate::auth::AtlassianCredentials;
use crate::user_resolver::UserResolver;

/// Sends the members of Atlassian groups, given by id with their name where we
/// came across it. This happens on each sync for every group that documents
/// refer to, so that members stay current without touching the documents, and
/// before the documents, so that those can be found as soon as they arrive.
///
/// A group that can't be read is skipped and keeps its stored members.
pub async fn send_atlassian_groups(
    creds: &AtlassianCredentials,
    ctx: &SyncContext,
    resolver: &UserResolver,
    groups: &BTreeMap<String, Option<String>>,
) {
    info!("Sending members of {} Atlassian groups", groups.len());
    for (group_id, name) in groups {
        let members = match resolver.group_members(creds, group_id).await {
            Ok(ids) => resolver.emails(creds, &ids).await,
            Err(e) => Err(e),
        };
        match members {
            Ok(emails) => {
                let group = atlassian_group_name(ctx.source_id(), group_id);
                send_group(ctx, group, name.clone(), emails).await
            }
            Err(e) => warn!("Failed to read members of group {}: {:#}", group_id, e),
        }
    }
}

pub async fn send_viewer_groups(ctx: &SyncContext, groups: Vec<ViewerGroup>) {
    for group in groups {
        send_group(
            ctx,
            group.name,
            Some(group.display_name),
            group.member_emails,
        )
        .await;
    }
}

// FIXME(groups-key-rename): `group_email` and the `groups.email` column hold
// group names here. Rename them to a generic identifier so non-email-keyed
// group systems are supported first-class.
async fn send_group(
    ctx: &SyncContext,
    group_id: String,
    group_name: Option<String>,
    member_emails: Vec<String>,
) {
    let event = ConnectorEvent::GroupMembershipSync {
        sync_run_id: ctx.sync_run_id().to_string(),
        source_id: ctx.source_id().to_string(),
        group_email: group_id.clone(),
        group_name,
        member_emails,
    };
    if let Err(e) = ctx
        .sdk_client()
        .emit_event(ctx.sync_run_id(), ctx.source_id(), event)
        .await
    {
        warn!("Failed to send members of group {}: {}", group_id, e);
    }
}
