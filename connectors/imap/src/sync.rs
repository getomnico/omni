use anyhow::{Context, Result, anyhow};
use omni_connector_sdk::SyncContext;
use omni_connector_sdk::{ConnectorEvent, SyncType};
use std::collections::{HashMap, HashSet};
use std::io;
use tracing::{error, info, warn};

use crate::client::{ImapSession, MailFolder};
use crate::config::{ImapAccountConfig, ImapCredentials};
use crate::models::{
    FolderSyncState, ImapConnectorState, ParsedEmail, build_thread_connector_event,
    decode_folder_name, generate_thread_content, parse_raw_email, resolve_new_email_thread_root,
    resolve_thread_root, thread_document_id,
};

const FETCH_BATCH_SIZE: usize = 50;

/// A checkpoint holds metadata for every indexed message, so it is not saved after each batch.
const BATCHES_PER_CHECKPOINT: usize = 10;

/// What one sync run knows about the source, shared by every folder.
struct SourceSync<'a> {
    ctx: &'a SyncContext,
    config: &'a ImapAccountConfig,
    display_name: &'a str,
    /// The only person who can see the indexed mail.
    owner_email: &'a str,
}

/// Returns `true` when the error chain indicates the underlying TCP
/// connection was lost (broken pipe, connection reset, unexpected EOF,
/// etc.).  Used to decide whether an IMAP session should be
/// re-established after a folder sync failure.
fn is_connection_error(e: &anyhow::Error) -> bool {
    e.chain().any(|cause| {
        if let Some(io_err) = cause.downcast_ref::<io::Error>() {
            return matches!(
                io_err.kind(),
                io::ErrorKind::BrokenPipe
                    | io::ErrorKind::ConnectionReset
                    | io::ErrorKind::ConnectionAborted
                    | io::ErrorKind::NotConnected
                    | io::ErrorKind::UnexpectedEof
                    // A command that hit its deadline leaves the session's
                    // protocol state indeterminate, so it must be rebuilt.
                    | io::ErrorKind::TimedOut
            );
        }
        false
    })
}

/// Run the HTML→text conversion and attachment-text extraction that turn a
/// freshly parsed message into its final indexable body.  Shared by the
/// new-message indexing pass and the on-demand body re-fetch used when
/// rebuilding a thread document, so a re-fetched body is byte-for-byte
/// identical to the one produced at first index time.
async fn finalize_email_content(
    ctx: &SyncContext,
    sync_run_id: &str,
    email: &mut ParsedEmail,
    raw_attachments: Vec<crate::attachment::RawAttachment>,
) {
    // If the email body is HTML (no plain-text alternative), convert it via the
    // connector manager so Docling is used when enabled. On failure, fall back
    // to a local conversion so we never index raw HTML tags.
    if email.body_is_html && !email.body_text.is_empty() {
        match ctx
            .sdk_client()
            .extract_text(
                sync_run_id,
                email.body_text.as_bytes().to_vec(),
                "text/html",
                None,
            )
            .await
        {
            Ok(text) => email.body_text = text,
            Err(e) => {
                warn!(
                    "Failed to convert HTML body for UID {}: {}, converting it locally",
                    email.imap_uid, e
                );
                email.body_text = crate::html::html_to_text(&email.body_text);
            }
        }
        email.body_is_html = false;
    }

    // Extract attachment text via the connector manager (supports Docling when
    // enabled) and append to the email body.
    for att in raw_attachments {
        match ctx
            .sdk_client()
            .extract_text(sync_run_id, att.data, &att.mime_type, Some(&att.filename))
            .await
        {
            Ok(text) if !text.trim().is_empty() => {
                email.body_text.push_str("\n\n");
                email
                    .body_text
                    .push_str(&format!("[Attachment: {}]\n", att.filename));
                email.body_text.push_str(&text);
            }
            Ok(_) => {}
            Err(e) => {
                warn!(
                    "Failed to extract attachment '{}' for UID {}: {}",
                    att.filename, email.imap_uid, e
                );
            }
        }
    }
}

/// Ensure every UID in `uids` has its indexable body available in `messages`,
/// re-fetching and re-processing it from the IMAP server when the stored
/// snapshot only carries metadata (bodies are not persisted in the checkpoint).
///
/// `loaded` is a per-sync-run cache of UIDs whose body is already in memory, so
/// a message is fetched at most once regardless of how many thread rebuilds
/// reference it.  Connection-level fetch failures are propagated so the caller
/// can abort and reconnect rather than emit a thread document with missing
/// content; other failures (e.g. an individual message the server will not
/// return) are logged and that message is left body-less, degrading it to
/// headers only.
async fn ensure_bodies_loaded(
    session: &mut ImapSession,
    ctx: &SyncContext,
    folder: &str,
    messages: &mut HashMap<u32, ParsedEmail>,
    loaded: &mut HashSet<u32>,
    uids: &[u32],
) -> Result<()> {
    let missing: Vec<u32> = uids
        .iter()
        .copied()
        .filter(|uid| !loaded.contains(uid) && messages.contains_key(uid))
        .collect();
    if missing.is_empty() {
        return Ok(());
    }

    let sync_run_id = ctx.sync_run_id();
    for chunk in missing.chunks(FETCH_BATCH_SIZE) {
        let raw_messages = match session.fetch_messages(chunk).await {
            Ok(msgs) => msgs,
            Err(e) => {
                if is_connection_error(&e) {
                    return Err(e.context(format!(
                        "Connection lost while loading message bodies in folder '{}'",
                        folder
                    )));
                }
                warn!(
                    "Failed to load bodies for thread rebuild in '{}': {}",
                    folder, e
                );
                continue;
            }
        };

        for raw in &raw_messages {
            let (mut email, raw_attachments) = match parse_raw_email(&raw.data, raw.uid, folder) {
                Ok(parsed) => parsed,
                Err(e) => {
                    warn!(
                        "Failed to re-parse message UID {} in '{}' for thread rebuild: {}",
                        raw.uid, folder, e
                    );
                    continue;
                }
            };
            finalize_email_content(ctx, sync_run_id, &mut email, raw_attachments).await;
            // Restore only the body onto the existing snapshot; its metadata
            // (flags, threading headers) remains authoritative.
            if let Some(existing) = messages.get_mut(&raw.uid) {
                existing.body_text = email.body_text;
                existing.body_is_html = email.body_is_html;
            }
            loaded.insert(raw.uid);
        }
    }

    Ok(())
}

async fn emit_deleted(ctx: &SyncContext, document_id: String) -> Result<()> {
    ctx.emit_event(ConnectorEvent::DocumentDeleted {
        sync_run_id: ctx.sync_run_id().to_string(),
        source_id: ctx.source_id().to_string(),
        document_id,
    })
    .await
}

/// The stored messages of a folder, grouped into the threads they were indexed as.
fn threads(folder_state: &FolderSyncState) -> HashMap<String, Vec<ParsedEmail>> {
    let by_message_id: HashMap<String, u32> = folder_state
        .messages
        .values()
        .filter_map(|m| m.message_id.as_ref().map(|id| (id.clone(), m.imap_uid)))
        .collect();
    let mut threads: HashMap<String, Vec<ParsedEmail>> = HashMap::new();
    for (&uid, message) in &folder_state.messages {
        let root = resolve_thread_root(uid, &folder_state.messages, &by_message_id);
        threads.entry(root).or_default().push(message.clone());
    }
    threads
}

/// The ID of the document that holds the indexed messages of a thread, if there are any.
fn indexed_document_id(
    messages: &HashMap<u32, ParsedEmail>,
    thread_roots: &HashMap<u32, String>,
    root: &String,
) -> Option<String> {
    let members: Vec<ParsedEmail> = messages
        .values()
        .filter(|m| thread_roots.get(&m.imap_uid) == Some(root))
        .cloned()
        .collect();
    (!members.is_empty()).then(|| thread_document_id(&members))
}

/// Store a thread's content and emit its document.
async fn emit_thread(
    source: &SourceSync<'_>,
    messages: &[ParsedEmail],
    existed: bool,
) -> Result<()> {
    let ctx = source.ctx;
    let content_id = ctx
        .store_content(&generate_thread_content(messages))
        .await?;
    ctx.emit_event(build_thread_connector_event(
        messages,
        ctx.sync_run_id().to_string(),
        ctx.source_id().to_string(),
        content_id,
        source.display_name,
        source.config.webmail_url_template.as_deref(),
        source.owner_email,
        existed,
    ))
    .await
}

async fn remove_folder_documents(ctx: &SyncContext, folder_state: &FolderSyncState) -> Result<()> {
    for messages in threads(folder_state).into_values() {
        emit_deleted(ctx, thread_document_id(&messages)).await?;
    }
    Ok(())
}

/// Take messages that left the folder out of their thread documents, and delete the
/// documents that have nothing left. Returns the number of documents rebuilt.
async fn remove_deleted_messages(
    source: &SourceSync<'_>,
    session: &mut ImapSession,
    folder: &str,
    folder_state: &mut FolderSyncState,
    bodies_loaded: &mut HashSet<u32>,
    deleted: &HashSet<u32>,
) -> Result<usize> {
    if deleted.is_empty() {
        return Ok(0);
    }
    let ctx = source.ctx;
    let mut rebuilt = 0;

    for messages in threads(folder_state).into_values() {
        let (gone, remaining): (Vec<&ParsedEmail>, Vec<&ParsedEmail>) =
            messages.iter().partition(|m| deleted.contains(&m.imap_uid));
        if gone.is_empty() {
            continue;
        }
        let gone: Vec<u32> = gone.iter().map(|m| m.imap_uid).collect();
        let remaining: Vec<u32> = remaining.iter().map(|m| m.imap_uid).collect();
        let previous_id = thread_document_id(&messages);

        if remaining.is_empty() {
            emit_deleted(ctx, previous_id).await?;
        } else {
            ensure_bodies_loaded(
                session,
                ctx,
                folder,
                &mut folder_state.messages,
                bodies_loaded,
                &remaining,
            )
            .await?;
            let remaining: Vec<ParsedEmail> = remaining
                .iter()
                .filter_map(|uid| folder_state.messages.get(uid).cloned())
                .collect();
            if previous_id != thread_document_id(&remaining) {
                emit_deleted(ctx, previous_id).await?;
            }
            emit_thread(source, &remaining, true).await?;
            rebuilt += 1;
        }

        for uid in gone {
            folder_state.messages.remove(&uid);
        }
    }

    Ok(rebuilt)
}

pub struct SyncManager;

impl SyncManager {
    pub fn new() -> Self {
        Self
    }

    pub async fn run_sync(
        &self,
        config: ImapAccountConfig,
        credentials: ImapCredentials,
        state: Option<ImapConnectorState>,
        ctx: SyncContext,
    ) -> Result<()> {
        let sync_run_id = ctx.sync_run_id().to_string();
        let source_id = ctx.source_id().to_string();

        info!(
            "Starting IMAP sync for source: {} (sync_run_id: {})",
            source_id, sync_run_id
        );

        if !config.sync_enabled {
            info!("Sync disabled for source {}, skipping", source_id);
            let _ = ctx.complete().await;
            return Ok(());
        }

        let mut connector_state = state.unwrap_or_default();

        let display_name = config
            .display_name
            .clone()
            .unwrap_or_else(|| "imap".to_string());

        // Without the owner, documents would be stored with nobody allowed to see them,
        // replacing the permissions they already have.
        let owner_email = ctx
            .get_user_email_for_source()
            .await
            .context("Failed to look up the owner of this source")?;

        let source = SourceSync {
            ctx: &ctx,
            config: &config,
            display_name: &display_name,
            owner_email: &owner_email,
        };
        let result = self
            .execute_sync(
                &source,
                &credentials.username,
                &credentials.password,
                &mut connector_state,
            )
            .await;

        if ctx.is_cancelled() {
            info!("IMAP sync {} was cancelled", sync_run_id);
            let _ = ctx.save_checkpoint(connector_state.to_json()).await;
            ctx.cancel().await?;
            return Ok(());
        }

        match result {
            Ok((total_scanned, total_processed)) => {
                info!(
                    "IMAP sync completed for source {}: {} scanned, {} processed",
                    source_id, total_scanned, total_processed
                );
                ctx.increment_updated(total_processed as i32).await?;
                ctx.save_checkpoint(connector_state.to_json()).await?;
                ctx.complete().await?;
                Ok(())
            }
            Err(e) => {
                let _ = ctx.save_checkpoint(connector_state.to_json()).await;
                error!("IMAP sync failed for source {}: {}", source_id, e);
                Err(e)
            }
        }
    }

    async fn execute_sync(
        &self,
        source: &SourceSync<'_>,
        username: &str,
        password: &str,
        state: &mut ImapConnectorState,
    ) -> Result<(usize, usize)> {
        let SourceSync { ctx, config, .. } = *source;
        let source_id = ctx.source_id();
        let mut session = ImapSession::connect(config, username, password)
            .await
            .map_err(|e| anyhow!("Failed to connect to IMAP server: {e:#}"))?;

        let folders = session
            .list_folders()
            .await
            .context("Failed to list IMAP folders")?;
        if folders.is_empty() {
            return Err(anyhow!("The IMAP server listed no folders"));
        }

        let folders_to_sync: Vec<MailFolder> = folders
            .into_iter()
            .filter(|f| config.should_index_folder(f))
            .collect();

        // Mail indexed from another mailbox has to go: its UIDs mean nothing in this one.
        let account = format!("{}@{}", username, config.host.to_ascii_lowercase());
        let account_changed = state.account.as_ref().is_some_and(|a| *a != account);

        // Folders that were deleted, renamed or excluded since they were indexed.
        let gone: Vec<String> = state
            .folders
            .keys()
            .filter(|name| account_changed || !folders_to_sync.iter().any(|f| f.name == **name))
            .cloned()
            .collect();
        for name in gone {
            if let Some(folder_state) = state.folders.get(&name) {
                info!("Removing folder '{}' from the index", name);
                remove_folder_documents(ctx, folder_state).await?;
                state.folders.remove(&name);
            }
        }
        state.account = Some(account);

        info!(
            "Syncing {} folders for source {}",
            folders_to_sync.len(),
            source_id
        );

        let mut total_scanned = 0usize;
        let mut total_processed = 0usize;
        let mut failed_folders = 0usize;
        let mut last_error = None;

        for folder in &folders_to_sync {
            if ctx.is_cancelled() {
                info!("Sync cancelled during folder enumeration");
                break;
            }
            let folder = folder.name.as_str();
            let before = state.folders.get(folder).cloned();

            match self.sync_folder(source, &mut session, folder, state).await {
                Ok((scanned, processed)) => {
                    total_scanned += scanned;
                    total_processed += processed;
                }
                Err(e) => {
                    warn!(
                        "Failed to sync folder '{}' for source {}: {:#}",
                        folder, source_id, e
                    );
                    failed_folders += 1;
                    let lost_connection = is_connection_error(&e);
                    last_error = Some(e);
                    // If the error is connection-level, attempt to re-establish
                    // the IMAP session so subsequent folders can still be synced.
                    if lost_connection {
                        match ImapSession::connect(config, username, password).await {
                            Ok(new_session) => {
                                info!(
                                    "Reconnected IMAP session for source {} after connection loss",
                                    source_id
                                );
                                session = new_session;
                            }
                            Err(reconnect_err) => {
                                return Err(reconnect_err.context("Failed to reconnect to IMAP"));
                            }
                        }
                    }
                }
            }
            // A checkpoint holds every folder and can be megabytes, so it is saved only
            // when there is something new to keep.
            if state.folders.get(folder) != before.as_ref() {
                ctx.save_checkpoint(state.to_json()).await?;
            }
        }

        session.logout().await;

        // One bad folder must not stop the others, but a run where none worked has failed.
        match last_error {
            Some(e) if failed_folders == folders_to_sync.len() => {
                Err(e.context("No folder could be synced"))
            }
            _ => Ok((total_scanned, total_processed)),
        }
    }

    async fn sync_folder(
        &self,
        source: &SourceSync<'_>,
        session: &mut ImapSession,
        folder: &str,
        state: &mut ImapConnectorState,
    ) -> Result<(usize, usize)> {
        let ctx = source.ctx;
        let source_id = ctx.source_id();
        let sync_run_id = ctx.sync_run_id();
        let (uid_validity, _exists) = session
            .examine_folder(folder)
            .await
            .with_context(|| format!("Failed to examine folder '{}'", folder))?;

        let mut folder_state =
            state
                .folders
                .entry(folder.to_string())
                .or_insert_with(|| FolderSyncState {
                    uid_validity,
                    indexed_uids: vec![],
                    messages: HashMap::new(),
                    skipped_uids: HashSet::new(),
                    full_sync_run: None,
                    folder_name_decoded: true,
                });

        // If UIDVALIDITY changed, all previously stored UIDs are invalid, so what was
        // indexed under them is removed and every message is fetched again.
        if uid_validity != 0
            && folder_state.uid_validity != 0
            && folder_state.uid_validity != uid_validity
        {
            warn!(
                "UIDVALIDITY changed for folder '{}' (was {}, now {}), performing full resync",
                folder, folder_state.uid_validity, uid_validity
            );
            remove_folder_documents(ctx, folder_state).await?;
            folder_state.indexed_uids.clear();
            folder_state.messages.clear();
            folder_state.skipped_uids.clear();
        }
        // Only persist the server's UIDVALIDITY when it is non-zero.  If the
        // server stops advertising UIDVALIDITY (returns 0), preserving the
        // last-known good value means we can still detect a genuine change the
        // next time the server starts advertising again.
        if uid_validity != 0 {
            folder_state.uid_validity = uid_validity;
        }

        // Fetch all current server UIDs in a single round trip.  This result
        // is used for BOTH new-message detection and deletion detection,
        // avoiding a separate UID SEARCH call for each purpose.
        let server_uids = session
            .fetch_all_uids()
            .await
            .with_context(|| format!("Failed to fetch UIDs for folder '{}'", folder))?;
        let server_uid_set: HashSet<u32> = server_uids.iter().copied().collect();

        // Remove skipped UIDs that no longer exist on the server so the set
        // does not grow unboundedly on active mailboxes.
        folder_state
            .skipped_uids
            .retain(|uid| server_uid_set.contains(uid));

        // A full sync fetches every message again. The marker keeps a resumed run from
        // starting over in folders it has already begun.
        if ctx.sync_mode() == SyncType::Full
            && folder_state.full_sync_run.as_deref() != Some(sync_run_id)
        {
            folder_state.indexed_uids.clear();
            folder_state.skipped_uids.clear();
            folder_state.full_sync_run = Some(sync_run_id.to_string());
        }

        // Documents indexed before folder names were decoded carry the name as the server
        // lists it, where the folder filter can't find them. They are indexed once more.
        if !folder_state.folder_name_decoded && decode_folder_name(folder) != folder {
            info!("Folder '{}': indexing again under its decoded name", folder);
            folder_state.indexed_uids.clear();
            folder_state.folder_name_decoded = true;
        }

        // Per-folder cache of UIDs whose body is currently loaded in
        // `folder_state.messages`.  Bodies are not persisted in the checkpoint,
        // so this set ensures each message is re-fetched at most once per sync
        // run while assembling thread documents.
        let mut bodies_loaded: HashSet<u32> = HashSet::new();

        // Deletions are found from the stored snapshots, which a full sync keeps, so they
        // are not lost when a run stops part way.
        let deleted_uids: HashSet<u32> = folder_state
            .messages
            .keys()
            .copied()
            .filter(|uid| !server_uid_set.contains(uid))
            .collect();
        let deleted_count = deleted_uids.len();
        let mut processed = remove_deleted_messages(
            source,
            session,
            folder,
            folder_state,
            &mut bodies_loaded,
            &deleted_uids,
        )
        .await?;
        folder_state
            .indexed_uids
            .retain(|uid| server_uid_set.contains(uid));

        let indexed_uid_set: HashSet<u32> = folder_state.indexed_uids.iter().copied().collect();
        let mut new_uids: Vec<u32> = server_uids
            .into_iter()
            .filter(|uid| {
                !indexed_uid_set.contains(uid) && !folder_state.skipped_uids.contains(uid)
            })
            .collect();
        new_uids.sort_unstable();

        let count_new = new_uids.len();
        info!("Folder '{}': {} new messages to index", folder, count_new);

        // --- Batch fetch and index --------------------------------------------
        let mut scanned = 0usize;

        // Build message_id → UID index for thread root chain-walking.
        // Maintained incrementally as new messages are indexed.
        let mut by_message_id: HashMap<String, u32> = folder_state
            .messages
            .values()
            .filter_map(|m| m.message_id.as_ref().map(|id| (id.clone(), m.imap_uid)))
            .collect();

        // Precompute canonical thread root per stored UID.
        // Updated as new messages are indexed within this sync run.
        let mut thread_root_map: HashMap<u32, String> = folder_state
            .messages
            .keys()
            .map(|&uid| {
                (
                    uid,
                    resolve_thread_root(uid, &folder_state.messages, &by_message_id),
                )
            })
            .collect();

        // Indexed earlier, but over the size limit now.
        let mut too_large: HashSet<u32> = HashSet::new();

        for (batch, chunk) in new_uids.chunks(FETCH_BATCH_SIZE).enumerate() {
            if ctx.is_cancelled() {
                info!("Sync cancelled during message fetch in folder '{}'", folder);
                break;
            }

            let raw_messages = match session.fetch_messages(chunk).await {
                Ok(msgs) => msgs,
                Err(e) => {
                    warn!("Failed to fetch batch in folder '{}': {}", folder, e);
                    // Attempt to retrieve each message individually so a single
                    // oversized, malformed, or server-rejected message does not
                    // cause the entire batch to be silently skipped.
                    let mut recovered = Vec::new();
                    for &uid in chunk {
                        match session.fetch_messages(&[uid]).await {
                            Ok(msgs) => recovered.extend(msgs),
                            Err(single_err) => {
                                if is_connection_error(&single_err) {
                                    // Propagate immediately so execute_sync can reconnect
                                    // rather than retrying every UID on a dead connection.
                                    return Err(single_err.context(format!(
                                        "Connection lost during UID fetch in folder '{}'",
                                        folder
                                    )));
                                }
                                warn!("Skipping UID {} in '{}': {}", uid, folder, single_err);
                            }
                        }
                    }
                    recovered
                }
            };

            for raw in &raw_messages {
                scanned += 1;

                // Enforce optional message size limit.
                let limit = source.config.max_message_size;
                if limit > 0 && raw.data.len() as u64 > limit {
                    warn!(
                        "Skipping message UID {} in '{}': size {} exceeds limit {}",
                        raw.uid,
                        folder,
                        raw.data.len(),
                        limit
                    );
                    // Record so we don't re-download the body on every subsequent sync.
                    folder_state.skipped_uids.insert(raw.uid);
                    too_large.insert(raw.uid);
                    continue;
                }

                let (mut email, raw_attachments) = match parse_raw_email(&raw.data, raw.uid, folder)
                {
                    Ok(result) => result,
                    Err(e) => {
                        warn!(
                            "Failed to parse message UID {} in '{}': {}",
                            raw.uid, folder, e
                        );
                        continue;
                    }
                };
                email.flags = raw.flags.clone();

                // Convert the HTML body (Docling-aware, via the connector
                // manager) and append extracted attachment text.  Shared with
                // the on-demand body re-fetch path so a re-fetched body matches
                // what is produced here.
                finalize_email_content(ctx, sync_run_id, &mut email, raw_attachments).await;

                // Resolve canonical thread root with full chain-walking so that
                // replies-to-replies without a References header are grouped
                // correctly under the thread's original root message.
                let thread_root =
                    resolve_new_email_thread_root(&email, &folder_state.messages, &by_message_id);
                // Looked up before any message changes thread, so it names the document
                // that is in the index now.
                let previous_id =
                    indexed_document_id(&folder_state.messages, &thread_root_map, &thread_root);
                // A message without References is threaded under a parent that had not
                // been indexed yet. Now that the parent is here, it joins the parent's thread.
                let mut replaced_ids = Vec::new();
                if let Some(id) = email.message_id.as_ref().filter(|id| **id != thread_root) {
                    let orphans: Vec<u32> = folder_state
                        .messages
                        .values()
                        .filter(|m| {
                            m.references.is_empty() && thread_root_map.get(&m.imap_uid) == Some(id)
                        })
                        .map(|m| m.imap_uid)
                        .collect();
                    if !orphans.is_empty() {
                        let old_id =
                            indexed_document_id(&folder_state.messages, &thread_root_map, id);
                        for uid in orphans {
                            thread_root_map.insert(uid, thread_root.clone());
                        }
                        // Replies that name the old thread in References stay in it.
                        let left: Vec<u32> = folder_state
                            .messages
                            .values()
                            .filter(|m| thread_root_map.get(&m.imap_uid) == Some(id))
                            .map(|m| m.imap_uid)
                            .collect();
                        if left.is_empty() {
                            replaced_ids.extend(old_id);
                        } else {
                            ensure_bodies_loaded(
                                session,
                                ctx,
                                folder,
                                &mut folder_state.messages,
                                &mut bodies_loaded,
                                &left,
                            )
                            .await?;
                            let left: Vec<ParsedEmail> = left
                                .iter()
                                .filter_map(|uid| folder_state.messages.get(uid).cloned())
                                .collect();
                            let left_id = thread_document_id(&left);
                            replaced_ids.extend(old_id.filter(|old| *old != left_id));
                            emit_thread(source, &left, true).await?;
                        }
                    }
                }

                let thread_existed = previous_id.is_some();
                replaced_ids.extend(previous_id);

                // Already-indexed siblings of this thread, excluding the new
                // message itself.
                let sibling_uids: Vec<u32> = folder_state
                    .messages
                    .values()
                    .filter(|m| {
                        thread_root_map.get(&m.imap_uid) == Some(&thread_root)
                            && m.imap_uid != email.imap_uid
                    })
                    .map(|m| m.imap_uid)
                    .collect();
                // Bodies are not persisted in the checkpoint, so re-load any
                // sibling whose snapshot is metadata-only before assembling the
                // thread document.
                ensure_bodies_loaded(
                    session,
                    ctx,
                    folder,
                    &mut folder_state.messages,
                    &mut bodies_loaded,
                    &sibling_uids,
                )
                .await?;

                let mut thread_messages: Vec<ParsedEmail> = sibling_uids
                    .iter()
                    .filter_map(|uid| folder_state.messages.get(uid).cloned())
                    .collect();
                thread_messages.push(email.clone());

                let content = generate_thread_content(&thread_messages);
                let content_id = match ctx.store_content(&content).await {
                    Ok(id) => id,
                    Err(e) => {
                        warn!(
                            "Failed to store content for UID {} in '{}': {}",
                            raw.uid, folder, e
                        );
                        continue;
                    }
                };

                let event = build_thread_connector_event(
                    &thread_messages,
                    sync_run_id.to_string(),
                    source_id.to_string(),
                    content_id,
                    source.display_name,
                    source.config.webmail_url_template.as_deref(),
                    source.owner_email,
                    thread_existed,
                );

                if let Err(e) = ctx.emit_event(event).await {
                    warn!(
                        "Failed to emit event for UID {} in '{}': {}",
                        raw.uid, folder, e
                    );
                    continue;
                }
                // A parent that arrives late can change which message names the thread.
                let document_id = thread_document_id(&thread_messages);
                for replaced_id in replaced_ids.into_iter().filter(|id| *id != document_id) {
                    emit_deleted(ctx, replaced_id).await?;
                }

                // Update lookup structures before inserting into the messages map
                // so that the next message in this batch can resolve its thread root.
                if let Some(mid) = &email.message_id {
                    by_message_id.insert(mid.clone(), raw.uid);
                }
                thread_root_map.insert(raw.uid, thread_root.clone());
                folder_state.indexed_uids.push(raw.uid);
                folder_state.messages.insert(raw.uid, email);
                // The freshly indexed message's body is in memory; record it so
                // a later thread rebuild this run does not re-fetch it.
                bodies_loaded.insert(raw.uid);
                processed += 1;
            }

            // Heartbeat / progress update.
            let batch_size = raw_messages.len() as i32;
            let _ = ctx.increment_scanned(batch_size).await;
            if (batch + 1) % BATCHES_PER_CHECKPOINT == 0 {
                ctx.save_checkpoint(state.to_json()).await?;
                folder_state = state
                    .folders
                    .get_mut(folder)
                    .context("Folder state disappeared during sync")?;
            }
        }

        processed += remove_deleted_messages(
            source,
            session,
            folder,
            folder_state,
            &mut bodies_loaded,
            &too_large,
        )
        .await?;
        folder_state
            .indexed_uids
            .retain(|uid| !too_large.contains(uid));

        // --- Flag-change detection -------------------------------------------
        // Fetch FLAGS (no body) for all already-indexed messages still present
        // on the server.  Emit DocumentUpdated for threads where any message's
        // flags changed since it was indexed.  Threads already updated in the
        // new-message pass above are skipped to avoid redundant events.
        {
            let live_indexed: Vec<u32> = folder_state
                .indexed_uids
                .iter()
                .copied()
                .filter(|uid| server_uid_set.contains(uid))
                .collect();

            if !live_indexed.is_empty() {
                // Phase 1: collect all (uid, new_flags) pairs where flags changed.
                let mut flag_changes: Vec<(u32, Vec<String>)> = Vec::new();
                'flag_chunks: for chunk in live_indexed.chunks(FETCH_BATCH_SIZE) {
                    if ctx.is_cancelled() {
                        break 'flag_chunks;
                    }
                    match session.fetch_flags_only(chunk).await {
                        Ok(updates) => {
                            for (uid, mut new_flags) in updates {
                                if let Some(msg) = folder_state.messages.get(&uid) {
                                    // Sort both sides before comparing: the IMAP server
                                    // may return flags in any order, so a plain Vec !=
                                    // check would produce spurious updates every sync.
                                    let mut stored_flags = msg.flags.clone();
                                    stored_flags.sort_unstable();
                                    new_flags.sort_unstable();
                                    if stored_flags != new_flags {
                                        flag_changes.push((uid, new_flags));
                                    }
                                }
                            }
                        }
                        Err(e) => {
                            if is_connection_error(&e) {
                                // Don't keep issuing FETCHes on a dead session:
                                // every remaining chunk would burn a full
                                // command timeout before failing the same way.
                                return Err(e.context(format!(
                                    "Connection lost during flag fetch in folder '{}'",
                                    folder
                                )));
                            }
                            warn!("Failed to fetch flags in '{}': {}", folder, e);
                        }
                    }
                }

                if !flag_changes.is_empty() {
                    // Identify dirty thread roots — all of them, regardless of
                    // whether the thread was touched in the new-message pass.
                    // Skipping threads from the new-message pass would suppress
                    // legitimate flag-change events on already-indexed messages.
                    let dirty_threads: HashSet<String> = flag_changes
                        .iter()
                        .filter_map(|(uid, _)| thread_root_map.get(uid).cloned())
                        .collect();

                    // Phase 2: apply flag updates to stored snapshots.
                    for (uid, new_flags) in flag_changes {
                        if let Some(msg) = folder_state.messages.get_mut(&uid) {
                            msg.flags = new_flags;
                        }
                    }

                    // Phase 3: one DocumentUpdated per dirty thread.
                    for thread_root in dirty_threads {
                        if ctx.is_cancelled() {
                            break;
                        }
                        let member_uids: Vec<u32> = folder_state
                            .messages
                            .values()
                            .filter(|m| {
                                thread_root_map.get(&m.imap_uid).map(String::as_str)
                                    == Some(&thread_root)
                            })
                            .map(|m| m.imap_uid)
                            .collect();
                        if member_uids.is_empty() {
                            continue;
                        }
                        // Re-load bodies (metadata-only in the checkpoint) before
                        // rebuilding the thread document.
                        ensure_bodies_loaded(
                            session,
                            ctx,
                            folder,
                            &mut folder_state.messages,
                            &mut bodies_loaded,
                            &member_uids,
                        )
                        .await?;
                        let thread_messages: Vec<ParsedEmail> = member_uids
                            .iter()
                            .filter_map(|uid| folder_state.messages.get(uid).cloned())
                            .collect();
                        if thread_messages.is_empty() {
                            continue;
                        }
                        let content = generate_thread_content(&thread_messages);
                        let content_id = match ctx.store_content(&content).await {
                            Ok(id) => id,
                            Err(e) => {
                                warn!(
                                    "Failed to store content for flag-updated thread \
                                     '{}' in '{}': {}",
                                    thread_root, folder, e
                                );
                                continue;
                            }
                        };
                        let event = build_thread_connector_event(
                            &thread_messages,
                            sync_run_id.to_string(),
                            source_id.to_string(),
                            content_id,
                            source.display_name,
                            source.config.webmail_url_template.as_deref(),
                            source.owner_email,
                            true, // always an update
                        );
                        match ctx.emit_event(event).await {
                            Err(e) => {
                                warn!(
                                    "Failed to emit DocumentUpdated for flag-changed thread \
                                 '{}' in '{}': {}",
                                    thread_root, folder, e
                                );
                            }
                            _ => {
                                processed += 1;
                            }
                        }
                    }
                }
            }
        }

        folder_state.indexed_uids.sort_unstable();

        info!(
            "Folder '{}': scanned {}, indexed {}, deleted {}",
            folder, scanned, processed, deleted_count
        );
        Ok((scanned, processed))
    }
}
