use anyhow::{Context, Result};
use omni_connector_sdk::SyncContext;
use std::collections::{BTreeMap, BTreeSet};
use std::time::{Duration, Instant};
use tokio::sync::Mutex;

use crate::models::{AtlassianConnectorState, AtlassianSyncCheckpoint, PendingScopes, ReaderCount};

/// The spaces or projects whose indexed documents a sync is about to change or
/// remove.
///
/// A sync sends documents as it goes, but its checkpoint only counts if it
/// succeeds. After a sync that didn't, the checkpoint no longer describes what
/// is indexed, so the next sync has to read these in full.
pub struct PendingChanges<'a> {
    ctx: &'a SyncContext,
    left_over: Changes,
    changes: Mutex<Changes>,
    resume_base: Option<AtlassianSyncCheckpoint>,
    resume_point_saved_at: Mutex<Option<Instant>>,
}

#[derive(Debug, Clone, Default)]
struct Changes {
    scopes: BTreeSet<String>,
    new_documents: BTreeMap<String, BTreeSet<String>>,
}

/// A checkpoint lists everything indexed so far, so a site with many small
/// spaces shouldn't save one after each of them.
const RESUME_POINT_INTERVAL: Duration = Duration::from_secs(60);

impl<'a> PendingChanges<'a> {
    /// `checkpoint_run_id` is the sync that the checkpoint comes from. That is
    /// this same sync when it was interrupted and now resumes.
    pub async fn load(ctx: &'a SyncContext, checkpoint_run_id: Option<&str>) -> Result<Self> {
        let saved = read_state(ctx).await?.1.pending;
        let has_saved = saved.is_some();
        let left_over = saved
            .filter(|saved| {
                Some(saved.sync_run_id.as_str()) != checkpoint_run_id
                    || saved.sync_run_id == ctx.sync_run_id()
            })
            .map(|saved| Changes {
                scopes: saved.scopes,
                new_documents: saved.new_documents,
            })
            .unwrap_or_default();
        let pending = Self {
            ctx,
            left_over: left_over.clone(),
            changes: Mutex::new(left_over),
            resume_base: None,
            resume_point_saved_at: Mutex::new(None),
        };
        if has_saved {
            pending.save(&pending.left_over).await?;
        }
        Ok(pending)
    }

    /// Lets the sync continue from its last finished space or project if the
    /// connector restarts. `base` is the checkpoint without what is indexed.
    pub fn with_resume_points(mut self, base: AtlassianSyncCheckpoint) -> Self {
        self.resume_base = Some(base);
        self
    }

    pub async fn save_resume_point(
        &self,
        add_indexed: impl FnOnce(&mut AtlassianSyncCheckpoint),
    ) -> Result<()> {
        let Some(base) = &self.resume_base else {
            return Ok(());
        };
        let mut saved_at = self.resume_point_saved_at.lock().await;
        if saved_at.is_some_and(|at| at.elapsed() < RESUME_POINT_INTERVAL) {
            return Ok(());
        }
        let mut checkpoint = base.clone();
        add_indexed(&mut checkpoint);
        self.ctx
            .save_checkpoint(serde_json::to_value(checkpoint)?)
            .await?;
        *saved_at = Some(Instant::now());
        Ok(())
    }

    /// Whether an earlier sync changed the scope without finishing.
    pub fn is_left_over(&self, scope: &str) -> bool {
        self.left_over.scopes.contains(scope)
    }

    /// Documents that an unfinished sync may have added, by scope. Nothing else
    /// remembers them, so they would stay if they are gone from Atlassian.
    pub fn left_over_documents(&self) -> &BTreeMap<String, BTreeSet<String>> {
        &self.left_over.new_documents
    }

    /// Call this before sending the change.
    pub async fn add(&self, scope: &str) -> Result<()> {
        let mut changes = self.changes.lock().await;
        if changes.scopes.contains(scope) {
            return Ok(());
        }
        let mut extended = changes.clone();
        extended.scopes.insert(scope.to_string());
        self.save(&extended).await?;
        *changes = extended;
        Ok(())
    }

    /// Call this before sending documents that no checkpoint lists yet, given by
    /// scope. Each call that adds some saves all of them again, so pass as many
    /// as are known.
    pub async fn add_new(&self, documents: BTreeMap<String, BTreeSet<String>>) -> Result<()> {
        let mut changes = self.changes.lock().await;
        let all_known = documents.iter().all(|(scope, ids)| {
            let known = changes.new_documents.get(scope);
            ids.is_empty() || known.is_some_and(|known| ids.is_subset(known))
        });
        if all_known {
            return Ok(());
        }
        let mut extended = changes.clone();
        for (scope, ids) in documents.into_iter().filter(|(_, ids)| !ids.is_empty()) {
            extended.new_documents.entry(scope).or_default().extend(ids);
        }
        self.save(&extended).await?;
        *changes = extended;
        Ok(())
    }

    async fn save(&self, changes: &Changes) -> Result<()> {
        let (mut raw, _) = read_state(self.ctx).await?;
        let has_changes = !changes.scopes.is_empty() || !changes.new_documents.is_empty();
        raw["pending"] = serde_json::to_value(has_changes.then(|| PendingScopes {
            sync_run_id: self.ctx.sync_run_id().to_string(),
            scopes: changes.scopes.clone(),
            new_documents: changes.new_documents.clone(),
        }))?;
        self.ctx
            .sdk_client()
            .save_connector_state(self.ctx.source_id(), raw)
            .await
            .context("Failed to save the connector state")
    }
}

pub async fn save_reader_count(ctx: &SyncContext, count: ReaderCount) -> Result<()> {
    let (mut raw, _) = read_state(ctx).await?;
    raw["readers"] = serde_json::to_value(count)?;
    ctx.sdk_client()
        .save_connector_state(ctx.source_id(), raw)
        .await
        .context("Failed to save the connector state")
}

async fn read_state(ctx: &SyncContext) -> Result<(serde_json::Value, AtlassianConnectorState)> {
    let raw = ctx
        .sdk_client()
        .get_connector_state(ctx.source_id())
        .await
        .context("Failed to read the connector state")?
        .filter(|state| !state.is_null())
        .unwrap_or_else(|| serde_json::json!({}));
    let state =
        serde_json::from_value(raw.clone()).context("The connector state has an unknown form")?;
    Ok((raw, state))
}
