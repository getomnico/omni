use crate::client::{SdkClient, UnseenDecision};
use anyhow::Result;
use shared::models::{ConnectorEvent, PersonSyncRecord, SyncType};
use std::collections::HashSet;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Mutex, MutexGuard, PoisonError};
use tracing::warn;

const UNSEEN_PAGE_SIZE: usize = 1_000;

/// The ids of documents this sync dealt with.
#[derive(Default)]
struct HandledDocuments {
    seen: HashSet<String>,
    deleted: HashSet<String>,
}

/// What [`SyncContext::remove_unseen`] did.
#[derive(Debug, Default, PartialEq, Eq)]
pub struct UnseenRemoval {
    pub removed: Vec<String>,
    /// Whether nothing is waiting for a later sync. If false, documents of items that are gone
    /// from the app can still be in Omni.
    pub complete: bool,
}

#[derive(Clone)]
pub struct SyncContext {
    sdk_client: SdkClient,
    sync_run_id: String,
    source_id: String,
    source_type: String,
    sync_mode: SyncType,
    is_resume: bool,
    cancelled: Arc<AtomicBool>,
    documents: Arc<Mutex<HandledDocuments>>,
}

impl SyncContext {
    pub fn new(
        sdk_client: SdkClient,
        sync_run_id: String,
        source_id: String,
        source_type: impl Into<String>,
        sync_mode: SyncType,
        cancelled: Arc<AtomicBool>,
    ) -> Self {
        Self::new_with_resume(
            sdk_client,
            sync_run_id,
            source_id,
            source_type,
            sync_mode,
            false,
            cancelled,
        )
    }

    pub fn new_with_resume(
        sdk_client: SdkClient,
        sync_run_id: String,
        source_id: String,
        source_type: impl Into<String>,
        sync_mode: SyncType,
        is_resume: bool,
        cancelled: Arc<AtomicBool>,
    ) -> Self {
        Self {
            sdk_client,
            sync_run_id,
            source_id,
            source_type: source_type.into(),
            sync_mode,
            is_resume,
            cancelled,
            documents: Arc::default(),
        }
    }

    pub fn sdk_client(&self) -> &SdkClient {
        &self.sdk_client
    }

    pub fn sync_run_id(&self) -> &str {
        &self.sync_run_id
    }

    pub fn source_id(&self) -> &str {
        &self.source_id
    }

    pub fn source_type(&self) -> String {
        self.source_type.clone()
    }

    pub fn sync_mode(&self) -> SyncType {
        self.sync_mode
    }

    pub fn is_resume(&self) -> bool {
        self.is_resume
    }

    pub fn is_cancelled(&self) -> bool {
        self.cancelled.load(Ordering::SeqCst)
    }

    /// Emit a single event. Events are buffered in memory and auto-flushed
    /// according to the sync's mode (see [`thresholds_for`]):
    /// - Full: 500 events or 5min, whichever first
    /// - Incremental: 100 events or 60s
    /// - Realtime: flush on every emit
    ///
    /// If an auto-flush fails, the error is returned to the caller so the
    /// connector knows the event was not persisted before checkpointing.
    pub async fn emit_event(&self, event: ConnectorEvent) -> Result<()> {
        match &event {
            _ if !self.can_remove_unseen() => {}
            ConnectorEvent::DocumentCreated { document_id, .. }
            | ConnectorEvent::DocumentUpdated { document_id, .. } => {
                self.mark_seen([document_id.as_str()]);
            }
            ConnectorEvent::DocumentDeleted { document_id, .. } => {
                let mut documents = self.documents();
                documents.seen.remove(document_id);
                documents.deleted.insert(document_id.clone());
            }
            _ => {}
        }
        self.sdk_client
            .emit_event(&self.sync_run_id, &self.source_id, event)
            .await?;
        Ok(())
    }

    /// Whether this sync can have listed everything on its own. Others don't need to remember
    /// the documents they dealt with, and a realtime sync can run for weeks.
    fn can_remove_unseen(&self) -> bool {
        !self.is_resume && self.sync_mode != SyncType::Realtime
    }

    fn documents(&self) -> MutexGuard<'_, HandledDocuments> {
        self.documents
            .lock()
            .unwrap_or_else(PoisonError::into_inner)
    }

    /// Note documents that are in the app but that this sync doesn't emit, such as unchanged
    /// ones and ones it couldn't read. Only needed before [`Self::remove_unseen`]. Documents
    /// emitted through this context count by themselves.
    pub fn mark_seen<I>(&self, document_ids: I)
    where
        I: IntoIterator,
        I::Item: Into<String>,
    {
        if self.can_remove_unseen() {
            self.documents()
                .seen
                .extend(document_ids.into_iter().map(Into::into));
        }
    }

    /// Remove the source's documents that this sync neither emitted nor marked as seen.
    ///
    /// Call it once, at the end of a sync that listed everything in the app. Don't call it
    /// when any listing failed or was cut short, or when the sync only asked for changes.
    ///
    /// Nothing is removed in a resumed, cancelled or realtime sync. If very many documents are
    /// gone, or all of them, they wait for a later sync to confirm it. So forget the version of
    /// every item that is gone from the app, also of those whose documents stay for now. An Omni
    /// version that is too old for this removes nothing.
    pub async fn remove_unseen(&self) -> Result<UnseenRemoval> {
        let mut result = UnseenRemoval::default();
        if !self.can_remove_unseen() || self.is_cancelled() {
            return Ok(result);
        }
        self.flush().await?;

        let run = self.sync_run_id.as_str();
        let mut unseen = Vec::new();
        let mut after: Option<String> = None;
        loop {
            let Some(page) = self
                .sdk_client
                .list_documents(run, after.as_deref())
                .await?
            else {
                warn!("This Omni version can't remove unseen documents, so they stay");
                return Ok(result);
            };
            after = page.document_ids.last().cloned();
            {
                let documents = self.documents();
                unseen.extend(
                    page.document_ids.into_iter().filter(|id| {
                        !documents.seen.contains(id) && !documents.deleted.contains(id)
                    }),
                );
            }
            if page.done {
                break;
            }
        }
        for page in unseen.chunks(UNSEEN_PAGE_SIZE) {
            self.sdk_client.add_unseen_documents(run, page).await?;
        }

        let seen = self.documents().seen.len();
        let response = self
            .sdk_client
            .decide_unseen_documents(run, seen, unseen.len())
            .await?;
        if response.decision != UnseenDecision::Remove {
            return Ok(result);
        }
        while !self.is_cancelled() {
            let page = self.sdk_client.remove_unseen_documents(run).await?;
            result.removed.extend(page.document_ids);
            if page.done {
                result.complete = !response.waiting;
                break;
            }
        }
        Ok(result)
    }

    pub async fn emit_person_sync(&self, person: PersonSyncRecord) -> Result<()> {
        self.emit_event(ConnectorEvent::PersonSync {
            sync_run_id: self.sync_run_id.clone(),
            source_id: self.source_id.clone(),
            person,
        })
        .await
    }

    pub async fn emit_person_deleted(&self, email: String) -> Result<()> {
        self.emit_event(ConnectorEvent::PersonDeleted {
            sync_run_id: self.sync_run_id.clone(),
            source_id: self.source_id.clone(),
            email,
        })
        .await
    }

    /// Flush all buffered events for this (sync_run_id, source_id) pair.
    pub async fn flush(&self) -> Result<()> {
        self.sdk_client
            .flush_events(&self.sync_run_id, &self.source_id)
            .await?;
        Ok(())
    }

    /// Flush all buffered events across all (sync_run_id, source_id) pairs.
    pub async fn flush_all(&self) -> Result<()> {
        self.sdk_client.flush_all().await?;
        Ok(())
    }

    pub async fn extract_and_store_content(
        &self,
        data: Vec<u8>,
        mime_type: &str,
        filename: Option<&str>,
    ) -> Result<String> {
        Ok(self
            .sdk_client
            .extract_and_store_content(&self.sync_run_id, data, mime_type, filename)
            .await?)
    }

    pub async fn store_content(&self, content: &str) -> Result<String> {
        Ok(self
            .sdk_client
            .store_content(&self.sync_run_id, content)
            .await?)
    }

    pub async fn increment_scanned(&self, count: i32) -> Result<()> {
        self.sdk_client
            .increment_scanned(&self.sync_run_id, count)
            .await?;
        Ok(())
    }

    pub async fn increment_updated(&self, count: i32) -> Result<()> {
        self.sdk_client
            .increment_updated(&self.sync_run_id, count)
            .await?;
        Ok(())
    }

    /// Mark sync as completed. Flushes any buffered events first so the
    /// completion never races ahead of the final events for this sync.
    /// Status flip only — counts come from `increment_scanned`/`updated`,
    /// checkpoint from `save_checkpoint`.
    pub async fn complete(&self) -> Result<()> {
        self.sdk_client.complete(&self.sync_run_id).await?;
        Ok(())
    }

    /// Mark sync as failed. The client performs the scoped best-effort flush
    /// of this run's buffered events and discards them only after connector
    /// manager confirms the failure, so a failed report never loses events
    /// that could still be admitted. Only this run's buffers are touched so
    /// another run's retained batch can never block the failure report.
    pub async fn fail(&self, error: &str) -> Result<()> {
        self.sdk_client.fail(&self.sync_run_id, error).await?;
        Ok(())
    }

    pub async fn heartbeat(&self) -> Result<()> {
        self.sdk_client.heartbeat(&self.sync_run_id).await?;
        Ok(())
    }

    pub async fn cancel(&self) -> Result<()> {
        self.sdk_client.cancel(&self.sync_run_id).await?;
        Ok(())
    }

    /// Checkpoint state for resumability. Flushes buffered events first —
    /// without this, a crash after checkpointing would lose events that the
    /// connector considered emitted (the next run resumes past them).
    pub async fn save_checkpoint(&self, checkpoint: serde_json::Value) -> Result<()> {
        self.sdk_client
            .save_checkpoint(&self.sync_run_id, &self.source_id, checkpoint)
            .await?;
        Ok(())
    }

    #[deprecated(note = "use save_checkpoint")]
    pub async fn save_connector_state(&self, state: serde_json::Value) -> Result<()> {
        self.save_checkpoint(state).await
    }

    pub async fn get_user_email_for_source(&self) -> Result<String> {
        Ok(self
            .sdk_client
            .get_user_email_for_source(&self.source_id)
            .await?)
    }
}
