use anyhow::{Result, anyhow};
use omni_connector_sdk::{
    ConnectorEvent, DocumentMetadata, DocumentPermissions, SyncContext, SyncType,
};
use std::collections::{HashMap, HashSet};
use time::format_description::well_known::{Rfc2822, Rfc3339};
use tracing::{error, info, warn};

use crate::access::AccessResolver;
use crate::client::NextcloudClient;
use crate::config::NextcloudConfig;
use crate::connector::NextcloudCredentials;
use crate::models::{DavEntry, NextcloudConnectorState, PendingChanges, SourceState};

const BATCH_SIZE: usize = 20;

pub async fn run_sync(
    config: NextcloudConfig,
    credentials: NextcloudCredentials,
    state: Option<NextcloudConnectorState>,
    pending: Option<PendingChanges>,
    ctx: SyncContext,
) -> Result<()> {
    let sync_run_id = ctx.sync_run_id().to_string();
    let source_id = ctx.source_id().to_string();

    info!(
        "Starting Nextcloud sync for source: {} (sync_run_id: {})",
        source_id, sync_run_id
    );

    if !config.sync_enabled {
        info!("Sync disabled for source {}, skipping", source_id);
        ctx.complete().await?;
        return Ok(());
    }

    let mut state = state.unwrap_or_default();
    if ctx.sync_mode() == SyncType::Full {
        // Everything is read again, but the known files are still needed to find deletions.
        info!(
            "Full sync requested, rereading every file of source {}",
            source_id
        );
        state.etags.clear();
        state.paths.clear();
    }

    // Changes sent by a sync whose checkpoint didn't count are unknown: send them again,
    // and remove the ones that are gone by now.
    let mut uncertain = HashSet::new();
    let mut gone_before = HashSet::new();
    // Rewritten even when nothing is uncertain, so that the note of an earlier run isn't
    // taken for a failed one later.
    let noted_before = pending.is_some();
    if let Some(pending) = pending
        && state.sync_run_id.as_deref() != Some(pending.sync_run_id.as_str())
    {
        for key in &pending.file_keys {
            state.access.insert(key.clone(), None);
            if !state.known_files.contains(key) {
                state.known_files.push(key.clone());
            }
        }
        uncertain = pending.file_keys;
        state.waiting.extend(pending.gone.iter().cloned());
        gone_before = pending.gone;
    }
    state.sync_run_id = Some(sync_run_id.clone());
    let mut pending = PendingChanges {
        sync_run_id: sync_run_id.clone(),
        file_keys: uncertain,
        gone: gone_before,
    };
    if noted_before {
        save_pending(&ctx, &pending).await?;
    }

    let result = execute_sync(&config, &credentials, &ctx, &mut pending, &mut state).await;

    if ctx.is_cancelled() {
        info!("Nextcloud sync {} was cancelled", sync_run_id);
        let _ = ctx.save_checkpoint(state.to_json()).await;
        let _ = ctx.cancel().await;
        return Ok(());
    }

    match result {
        Ok((total_scanned, total_processed)) => {
            info!(
                "Nextcloud sync completed for source {}: {} scanned, {} processed",
                source_id, total_scanned, total_processed
            );
            ctx.save_checkpoint(state.to_json()).await?;
            ctx.complete().await?;
            Ok(())
        }
        Err(e) => {
            let _ = ctx.save_checkpoint(state.to_json()).await;
            error!("Nextcloud sync failed for source {}: {}", source_id, e);
            Err(e)
        }
    }
}

async fn execute_sync(
    config: &NextcloudConfig,
    credentials: &NextcloudCredentials,
    ctx: &SyncContext,
    pending: &mut PendingChanges,
    state: &mut NextcloudConnectorState,
) -> Result<(usize, usize)> {
    let client = NextcloudClient::new(&credentials.username, &credentials.password);
    let base_url = config.webdav_base_url(&credentials.username);

    info!("Listing files from {}", base_url);

    let mut access =
        AccessResolver::new(&client, ctx, &config.server_url, &credentials.username).await?;

    let mut total_scanned = 0usize;
    let mut total_processed = 0usize;
    let mut current_keys = HashSet::<String>::new();
    // Keys for files that exist on the server but whose format is not supported for extraction.
    // Kept separate from current_keys (which drives deletion detection) so that their
    // "skipped:{etag}" etag entries survive the retain() pruning pass at the end.
    let mut skipped_server_keys = HashSet::<String>::new();

    // TODO: this is not real incremental sync, we do a full PROPFIND every run,
    // and skip based on e-tags. Also, we save state (checkpoint) only at the end.
    // Things to do to make this a proper incremental sync:
    //  (1) save state per batch so crashes don't lose progress
    //  (2) switch to WebDAV sync-collection REPORT (RFC 6578) with a sync_token.

    // Try Depth: infinity first (loads all entries at once — fast for small instances).
    // Falls back to paginated BFS directory traversal when the server rejects it.
    match client.try_list_all(&base_url).await {
        Ok(entries) => {
            let file_entries: Vec<DavEntry> = entries
                .into_iter()
                .filter(|e| !e.is_collection && config.should_index_file(&e.filename()))
                .collect();

            info!(
                "Found {} files to process for source {}",
                file_entries.len(),
                ctx.source_id()
            );

            for entry in &file_entries {
                current_keys.insert(entry.file_key());
            }

            let (s, p, unsupported) = process_file_batch(
                &file_entries,
                &client,
                config,
                &credentials.username,
                ctx,
                &mut access,
                pending,
                state,
            )
            .await?;
            total_scanned += s;
            total_processed += p;
            for key in unsupported {
                current_keys.remove(&key);
                skipped_server_keys.insert(key);
            }
        }
        Err(e) => {
            info!(
                "Depth: infinity listing failed, using paginated directory traversal: {:#}",
                e
            );

            let mut dir_queue = std::collections::VecDeque::new();
            dir_queue.push_back(base_url.clone());
            let mut visited = HashSet::<String>::new();

            while let Some(dir_url) = dir_queue.pop_front() {
                if ctx.is_cancelled() {
                    break;
                }

                let canonical = crate::client::extract_path(&dir_url)
                    .trim_end_matches('/')
                    .to_string();
                if !visited.insert(canonical.clone()) {
                    warn!("Cycle detected: already visited {}, skipping", dir_url);
                    continue;
                }

                // Deletions are inferred from what the listing lacks, so any gap in it fails
                // the run. That includes a 404: a folder that was really removed is absent
                // from its parent's listing on the next run.
                let entries = client
                    .list_directory(&dir_url)
                    .await
                    .map_err(|e| anyhow!("Failed to list directory {}: {:#}", dir_url, e))?;

                let parent_path = canonical;
                let mut page_files = Vec::new();

                for entry in entries {
                    let entry_path = entry.href.trim_end_matches('/');
                    if entry_path == parent_path {
                        continue; // skip the parent itself
                    }
                    if entry.is_collection {
                        let child_url = crate::client::build_child_url(&dir_url, &entry.href);
                        dir_queue.push_back(child_url);
                    } else if config.should_index_file(&entry.filename()) {
                        current_keys.insert(entry.file_key());
                        page_files.push(entry);
                    }
                }

                let (s, p, unsupported) = process_file_batch(
                    &page_files,
                    &client,
                    config,
                    &credentials.username,
                    ctx,
                    &mut access,
                    pending,
                    state,
                )
                .await?;
                total_scanned += s;
                total_processed += p;
                for key in unsupported {
                    current_keys.remove(&key);
                    skipped_server_keys.insert(key);
                }
            }
        }
    }

    // A cancelled scan may have missed files.
    if !ctx.is_cancelled() {
        let known: HashSet<String> = state.known_files.iter().cloned().collect();
        let gone: Vec<String> = known.difference(&current_keys).cloned().collect();
        if !gone.is_empty() {
            pending.file_keys.extend(gone.iter().cloned());
            pending.gone = gone.iter().cloned().collect();
            save_pending(ctx, pending).await?;
        }

        // Nothing known about them counts any more, also if the run fails from here on.
        for key in &gone {
            if !skipped_server_keys.contains(key) {
                state.etags.remove(key);
            }
            state.access.insert(key.clone(), None);
        }

        // Still in Nextcloud, but too large or without text now.
        let (skipped, missing): (Vec<String>, Vec<String>) = gone
            .into_iter()
            .partition(|key| skipped_server_keys.contains(key));
        let mut kept = delete_documents(ctx, &skipped).await;
        ctx.mark_seen(
            current_keys
                .iter()
                .chain(&skipped)
                .map(|key| document_id(ctx.source_id(), key)),
        );

        let removal = ctx.remove_unseen().await?;
        let removed: HashSet<String> = removal.removed.into_iter().collect();
        let left: Vec<String> = missing
            .into_iter()
            .filter(|key| !removed.contains(&document_id(ctx.source_id(), key)))
            .collect();
        state.waiting.clear();
        // What is left may come from an earlier sync and not be in the index yet, so Omni
        // couldn't count it. Many at once wait until it can.
        let found_nothing = current_keys.is_empty() && skipped.is_empty();
        if removal.complete && !found_nothing && !is_large_drop(left.len(), known.len()) {
            kept.extend(delete_documents(ctx, &left).await);
        } else {
            state.waiting = left.iter().cloned().collect();
            kept.extend(left);
        }

        // Unsupported files that still exist keep their "skipped:" marker, so that they aren't
        // downloaded again on every sync.
        state.etags.retain(|k, v| {
            current_keys.contains(k)
                || (v.starts_with("skipped:") && skipped_server_keys.contains(k))
        });
        state
            .paths
            .retain(|k, _| current_keys.contains(k) || skipped_server_keys.contains(k));
        state.known_files = current_keys.into_iter().chain(kept).collect();
        let known: HashSet<&String> = state.known_files.iter().collect();
        state.access.retain(|k, _| known.contains(k));
    }

    Ok((total_scanned, total_processed))
}

/// The limits Omni applies to the documents in its index.
fn is_large_drop(missing: usize, known: usize) -> bool {
    missing > 50 && missing * 100 > known * 20
}

/// Returns the keys for which that failed.
async fn delete_documents(ctx: &SyncContext, keys: &[String]) -> Vec<String> {
    let mut failed = Vec::new();
    for key in keys {
        let event = ConnectorEvent::DocumentDeleted {
            sync_run_id: ctx.sync_run_id().to_string(),
            source_id: ctx.source_id().to_string(),
            document_id: document_id(ctx.source_id(), key),
        };
        if let Err(e) = ctx.emit_event(event).await {
            warn!("Failed to emit deletion event for {}: {}", key, e);
            failed.push(key.clone());
        }
    }
    failed
}

/// Whether the file can get a document in this sync: it is within the size limit and isn't
/// an unchanged file without text.
fn will_be_sent(
    entry: &DavEntry,
    config: &NextcloudConfig,
    state: &NextcloudConnectorState,
) -> bool {
    let file_size = entry.content_length.or(entry.oc_size).unwrap_or(0);
    let too_large = config.max_file_size > 0 && file_size > config.max_file_size;
    let without_text = state.etags.get(&entry.file_key()).is_some_and(|stored| {
        stored.strip_prefix("skipped:") == Some(entry.effective_etag().as_deref().unwrap_or(""))
    });
    !too_large && !without_text
}

/// A new version of an indexed file couldn't be sent. Its document still has the access it
/// was sent with, so if that has changed, the document is removed until the file can be sent.
async fn withdraw_if_access_changed(
    ctx: &SyncContext,
    key: &str,
    permissions: &DocumentPermissions,
    state: &mut NextcloudConnectorState,
) -> Result<()> {
    let current = fingerprint(permissions)?;
    let unchanged = match state.access.get(key) {
        Some(sent) => sent.as_deref() == Some(current.as_str()),
        // Nothing recorded for a file indexed before: it was sent without Nextcloud's
        // access, so its document can't be trusted either.
        None => {
            let skipped = state
                .etags
                .get(key)
                .is_some_and(|etag| etag.starts_with("skipped:"));
            skipped || !state.known_files.iter().any(|known| known == key)
        }
    };
    if unchanged {
        return Ok(());
    }
    let event = ConnectorEvent::DocumentDeleted {
        sync_run_id: ctx.sync_run_id().to_string(),
        source_id: ctx.source_id().to_string(),
        document_id: document_id(ctx.source_id(), key),
    };
    if let Err(e) = ctx.emit_event(event).await {
        warn!("Failed to remove the document of {}: {}", key, e);
        return Ok(());
    }
    state.etags.remove(key);
    state.access.insert(key.to_string(), Some(current));
    Ok(())
}

/// Process a batch of file entries: check etag, download, extract, store, emit.
/// Returns (scanned, processed, unsupported_keys) where unsupported_keys are file keys
/// whose extraction succeeded without any text. The caller must remove these from current_keys
/// so that already-indexed documents for these files get deletion events. Files whose download
/// or extraction failed are not among them: they keep their documents and are retried.
async fn process_file_batch(
    entries: &[DavEntry],
    client: &NextcloudClient,
    config: &NextcloudConfig,
    username: &str,
    ctx: &SyncContext,
    access: &mut AccessResolver<'_>,
    pending: &mut PendingChanges,
    state: &mut NextcloudConnectorState,
) -> Result<(usize, usize, Vec<String>)> {
    let mut scanned = 0usize;
    let mut processed = 0usize;
    let mut unsupported_keys = Vec::new();

    // Who may open each file is read on every sync, as sharing changes no ETag. What is
    // about to change is noted before the first file is sent.
    let noted = pending.file_keys.len();
    let mut resolved = Vec::with_capacity(entries.len());
    for entry in entries {
        if ctx.is_cancelled() {
            break;
        }
        let permissions = access.permissions(entry).await;
        if let Some(permissions) = &permissions {
            let sent = state.access.get(&entry.file_key());
            // Files that end up without a document record no access.
            if will_be_sent(entry, config, state)
                && sent.and_then(Option::as_deref) != Some(fingerprint(permissions)?.as_str())
            {
                pending.file_keys.insert(entry.file_key());
            }
        }
        resolved.push(permissions);
    }
    if pending.file_keys.len() > noted {
        save_pending(ctx, pending).await?;
    }
    let mut resolved = resolved.into_iter();

    for batch in entries.chunks(BATCH_SIZE) {
        if ctx.is_cancelled() {
            break;
        }

        for entry in batch {
            scanned += 1;
            let key = entry.file_key();
            let permissions = resolved.next().flatten();

            // Checked before the etag skip, so that lowering the limit also removes
            // files that were indexed earlier and haven't changed since.
            let file_size = entry.content_length.or(entry.oc_size).unwrap_or(0);
            if config.max_file_size > 0 && file_size > config.max_file_size {
                warn!(
                    "Skipping file '{}': size {} exceeds limit {}",
                    entry.filename(),
                    file_size,
                    config.max_file_size
                );
                unsupported_keys.push(key);
                continue;
            }

            // Skip unchanged files (compare effective etag — real or synthetic).
            // Etags prefixed with "skipped:" were stored for unsupported-format files;
            // strip the prefix before comparing, and re-add to unsupported_keys so they
            // continue to be excluded from current_keys.
            let effective = entry.effective_etag();
            if let Some(stored) = state.etags.get(&key) {
                let (was_skipped, stored_etag) = stored
                    .strip_prefix("skipped:")
                    .map(|rest| (true, rest))
                    .unwrap_or((false, stored.as_str()));

                // When effective is None (server provides no change metadata) treat it
                // as matching an empty stored_etag. This is the case when we stored
                // "skipped:" (no suffix) for a file with no etag/last-modified: without
                // this special case, None == Some("") is always false and the file is
                // re-downloaded and re-skipped on every sync.
                let etags_match = match effective.as_deref() {
                    None => stored_etag.is_empty(),
                    Some(e) => e == stored_etag,
                };
                // State written before paths were recorded has none.
                let moved = state
                    .paths
                    .get(&key)
                    .is_some_and(|href| href != &entry.href);
                // A skipped file has no document, so its access doesn't matter.
                let access_sent = was_skipped
                    || match &permissions {
                        Some(permissions) => {
                            state.access.get(&key).and_then(Option::as_deref)
                                == Some(fingerprint(permissions)?.as_str())
                        }
                        None => false,
                    };
                if etags_match && !moved && access_sent {
                    state.paths.insert(key.clone(), entry.href.clone());
                    if was_skipped {
                        unsupported_keys.push(key.clone());
                    }
                    continue;
                }
            }

            // Without its access a file isn't sent: a new one stays unindexed and an indexed
            // one stays as it is, until a sync can read its shares.
            let Some(permissions) = permissions else {
                // Its document only stayed because it was gone together with many others.
                if state.waiting.contains(&key)
                    && !delete_documents(ctx, std::slice::from_ref(&key))
                        .await
                        .is_empty()
                {
                    return Err(anyhow!("Failed to remove the document of {}", key));
                }
                continue;
            };

            // is_update is true only when we have previously indexed this file
            // (etag stored without a "skipped:" prefix).
            let is_update = state
                .etags
                .get(&key)
                .map(|e| !e.starts_with("skipped:"))
                .unwrap_or(false);

            let download_url = build_download_url(&config.server_url, &entry.href);

            let content_text = match download_and_extract(client, &download_url, entry, ctx).await {
                Ok(text) => text,
                Err(e) => {
                    warn!(
                        "Failed to process file '{}', retrying next sync: {:#}",
                        entry.filename(),
                        e
                    );
                    // Download or extraction failure: keep in current_keys so an indexed
                    // document is not deleted, and leave the stored etag untouched so the
                    // next sync still sees the file as changed and retries it.
                    withdraw_if_access_changed(ctx, &key, &permissions, state).await?;
                    continue;
                }
            };

            if content_text.is_empty() {
                // Unsupported format: extraction succeeded but returned no text.
                // Don't index the file. Store a "skipped:" marker etag so we avoid
                // re-downloading on every sync until the file actually changes.
                warn!(
                    "Skipping '{}': unsupported format, no text content could be extracted",
                    entry.filename()
                );
                let marker = format!("skipped:{}", effective.as_deref().unwrap_or(""));
                state.etags.insert(key.clone(), marker);
                state.paths.insert(key.clone(), entry.href.clone());
                unsupported_keys.push(key.clone());
                continue;
            }

            let markdown = entry.to_markdown(username, &config.server_url, &content_text);

            let content_id = match ctx.store_content(&markdown).await {
                Ok(id) => id,
                Err(e) => {
                    warn!("Failed to store content for '{}': {}", entry.filename(), e);
                    withdraw_if_access_changed(ctx, &key, &permissions, state).await?;
                    continue;
                }
            };

            let sent_access = fingerprint(&permissions)?;
            let sent_for = permissions.clone();
            let event = build_file_event(
                entry,
                username,
                &config.server_url,
                ctx.sync_run_id(),
                ctx.source_id(),
                &content_id,
                permissions,
                is_update,
            );

            if let Err(e) = ctx.emit_event(event).await {
                warn!("Failed to emit event for '{}': {}", entry.filename(), e);
                withdraw_if_access_changed(ctx, &key, &sent_for, state).await?;
                continue;
            }

            // Store effective etag (real or synthetic)
            if let Some(etag) = effective {
                state.etags.insert(key.clone(), etag);
            }
            state.access.insert(key.clone(), Some(sent_access));
            state.paths.insert(key, entry.href.clone());
            processed += 1;
        }

        let _ = ctx.increment_scanned(batch.len() as i32).await;
    }

    Ok((scanned, processed, unsupported_keys))
}

fn document_id(source_id: &str, key: &str) -> String {
    format!("nextcloud:{}:{}", source_id, urlencoding::encode(key))
}

fn fingerprint(permissions: &DocumentPermissions) -> Result<String> {
    Ok(serde_json::to_string(permissions)?)
}

async fn save_pending(ctx: &SyncContext, pending: &PendingChanges) -> Result<()> {
    let state = serde_json::to_value(SourceState {
        pending: Some(pending.clone()),
    })?;
    ctx.sdk_client()
        .save_connector_state(ctx.source_id(), state)
        .await?;
    Ok(())
}

/// Try to parse a date string as RFC 3339 first, then RFC 2822.
fn parse_datetime(s: &str) -> Option<time::OffsetDateTime> {
    time::OffsetDateTime::parse(s, &Rfc3339)
        .or_else(|_| time::OffsetDateTime::parse(s, &Rfc2822))
        .ok()
}

/// Build an absolute download URL from server_url and the entry href. The href is a full
/// path, so it replaces any path in server_url (Nextcloud installed in a subdirectory).
pub(crate) fn build_download_url(server_url: &str, href: &str) -> String {
    crate::client::build_child_url(server_url.trim_end_matches('/'), href)
}

/// Download a file and extract its text content via the connector manager.
///
/// An empty `Ok` means the format has no extractable text. A failed extraction (HTTP 413 above
/// the input limit, 500, 429 after the SDK's retries, an unreachable connector manager) is an
/// `Err`, so the caller retries the file instead of marking it unsupported.
async fn download_and_extract(
    client: &NextcloudClient,
    url: &str,
    entry: &DavEntry,
    ctx: &SyncContext,
) -> Result<String> {
    let data = client.download_file(url).await?;

    let mime = entry
        .content_type
        .as_deref()
        .unwrap_or("application/octet-stream");
    let filename = entry.filename();

    let text = ctx
        .sdk_client()
        .extract_text(ctx.sync_run_id(), data, mime, Some(&filename))
        .await?;

    Ok(text)
}

/// Build a ConnectorEvent for a file.
pub fn build_file_event(
    entry: &DavEntry,
    username: &str,
    server_url: &str,
    sync_run_id: &str,
    source_id: &str,
    content_id: &str,
    permissions: DocumentPermissions,
    is_update: bool,
) -> ConnectorEvent {
    let doc_id = entry.document_id(source_id);
    let web_url = entry.web_url(server_url);
    let relative_path = entry.relative_path(username);
    let filename = entry.filename();

    let created_at = entry.creation_date.as_deref().and_then(parse_datetime);
    let updated_at = entry.last_modified.as_deref().and_then(parse_datetime);

    let mut extra = HashMap::new();
    if let Some(ref fid) = entry.file_id {
        extra.insert("file_id".to_string(), serde_json::json!(fid));
    }
    if let Some(ref perms) = entry.permissions {
        extra.insert("permissions".to_string(), serde_json::json!(perms));
    }
    if entry.favorite {
        extra.insert("favorite".to_string(), serde_json::json!(true));
    }
    if let Some(ref owner) = entry.owner_id {
        extra.insert("owner_id".to_string(), serde_json::json!(owner));
    }

    let metadata = DocumentMetadata {
        title: Some(filename.clone()),
        author: entry
            .owner_display_name
            .clone()
            .or_else(|| entry.owner_id.clone()),
        created_at,
        updated_at,
        content_type: entry.content_type.clone(),
        mime_type: entry.content_type.clone(),
        size: entry
            .content_length
            .or(entry.oc_size)
            .map(|s| s.to_string()),
        url: Some(web_url),
        path: Some(relative_path.clone()),
        extra: if extra.is_empty() { None } else { Some(extra) },
    };

    let mut attributes = HashMap::new();

    // Relative path for display in the chat UI (e.g. "/Documents/report.pdf").
    // Stored in attributes so it's returned alongside the document in search results
    // and can be shown as a subtitle under the filename in citations.
    attributes.insert("path".to_string(), serde_json::json!(relative_path));

    // Extract file extension for filtering
    if let Some(ext_pos) = filename.rfind('.') {
        let ext = &filename[ext_pos + 1..];
        if !ext.is_empty() {
            attributes.insert(
                "file_extension".to_string(),
                serde_json::json!(ext.to_lowercase()),
            );
        }
    }

    if is_update {
        ConnectorEvent::DocumentUpdated {
            sync_run_id: sync_run_id.to_string(),
            source_id: source_id.to_string(),
            document_id: doc_id,
            content_id: content_id.to_string(),
            metadata,
            permissions: Some(permissions),
            attributes: Some(attributes),
        }
    } else {
        ConnectorEvent::DocumentCreated {
            sync_run_id: sync_run_id.to_string(),
            source_id: source_id.to_string(),
            document_id: doc_id,
            content_id: content_id.to_string(),
            metadata,
            permissions,
            attributes: Some(attributes),
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn only(email: &str) -> DocumentPermissions {
        DocumentPermissions {
            public: false,
            users: vec![email.to_string()],
            groups: vec![],
        }
    }

    #[test]
    fn test_build_download_url_relative() {
        assert_eq!(
            build_download_url(
                "https://cloud.example.com",
                "/remote.php/dav/files/alice/doc.pdf"
            ),
            "https://cloud.example.com/remote.php/dav/files/alice/doc.pdf"
        );
    }

    #[test]
    fn test_build_download_url_subdirectory_install() {
        assert_eq!(
            build_download_url(
                "https://example.com/nextcloud",
                "/nextcloud/remote.php/dav/files/alice/doc.pdf"
            ),
            "https://example.com/nextcloud/remote.php/dav/files/alice/doc.pdf"
        );
    }

    #[test]
    fn test_build_download_url_absolute() {
        let url = "https://cloud.example.com/remote.php/dav/files/alice/doc.pdf";
        assert_eq!(build_download_url("https://other.com", url), url);
    }

    #[test]
    fn test_build_file_event_created() {
        let entry = DavEntry {
            href: "/remote.php/dav/files/alice/doc.pdf".into(),
            file_id: Some("42".into()),
            content_type: Some("application/pdf".into()),
            content_length: Some(1024),
            owner_display_name: Some("Alice".into()),
            ..Default::default()
        };

        let event = build_file_event(
            &entry,
            "alice",
            "https://cloud.example.com",
            "run-1",
            "src-1",
            "cnt-1",
            only("alice@example.com"),
            false,
        );

        match event {
            ConnectorEvent::DocumentCreated {
                document_id,
                metadata,
                permissions,
                attributes,
                ..
            } => {
                assert!(document_id.contains("src-1"));
                assert_eq!(metadata.title.as_deref(), Some("doc.pdf"));
                assert_eq!(metadata.author.as_deref(), Some("Alice"));
                assert_eq!(metadata.size.as_deref(), Some("1024"));
                assert!(metadata.url.as_ref().unwrap().contains("/f/42"));
                assert_eq!(permissions.users, vec!["alice@example.com"]);
                assert!(!permissions.public);
                let attrs = attributes.unwrap();
                assert_eq!(
                    attrs.get("file_extension").unwrap(),
                    &serde_json::json!("pdf")
                );
            }
            _ => panic!("Expected DocumentCreated"),
        }
    }

    #[test]
    fn test_build_file_event_updated() {
        let entry = DavEntry {
            href: "/remote.php/dav/files/bob/notes.txt".into(),
            ..Default::default()
        };

        let event = build_file_event(
            &entry,
            "bob",
            "https://nc.local",
            "run-2",
            "src-2",
            "cnt-2",
            only("bob@example.com"),
            true,
        );

        assert!(matches!(event, ConnectorEvent::DocumentUpdated { .. }));
    }

    #[test]
    fn test_parse_datetime_rfc3339() {
        let dt = parse_datetime("2024-01-01T00:00:00+00:00");
        assert!(dt.is_some());
        let dt = dt.unwrap();
        assert_eq!(dt.year(), 2024);
        assert_eq!(dt.month() as u8, 1);
        assert_eq!(dt.day(), 1);
    }

    #[test]
    fn test_parse_datetime_rfc2822() {
        let dt = parse_datetime("Wed, 20 Jul 2022 05:12:23 +0000");
        assert!(dt.is_some());
        let dt = dt.unwrap();
        assert_eq!(dt.year(), 2022);
        assert_eq!(dt.month() as u8, 7);
        assert_eq!(dt.day(), 20);
    }

    #[test]
    fn test_parse_datetime_rfc2822_gmt() {
        // Nextcloud returns "GMT" not "+0000" — verify the parser handles it
        let dt = parse_datetime("Thu, 01 Jan 2024 00:00:00 GMT");
        assert!(
            dt.is_some(),
            "RFC 2822 with GMT timezone must parse successfully"
        );
        assert_eq!(dt.unwrap().year(), 2024);
    }

    #[test]
    fn test_parse_datetime_invalid() {
        assert!(parse_datetime("not a date").is_none());
        assert!(parse_datetime("").is_none());
    }

    #[test]
    fn test_build_file_event_with_dates() {
        let entry = DavEntry {
            href: "/remote.php/dav/files/alice/doc.pdf".into(),
            file_id: Some("42".into()),
            creation_date: Some("2024-03-15T10:30:00+00:00".into()),
            last_modified: Some("Fri, 15 Mar 2024 14:30:00 +0000".into()),
            ..Default::default()
        };

        let event = build_file_event(
            &entry,
            "alice",
            "https://nc.local",
            "run-1",
            "src-1",
            "cnt-1",
            only("alice@example.com"),
            false,
        );

        match event {
            ConnectorEvent::DocumentCreated { metadata, .. } => {
                assert!(metadata.created_at.is_some(), "created_at should be parsed");
                assert!(metadata.updated_at.is_some(), "updated_at should be parsed");
                assert_eq!(metadata.created_at.unwrap().year(), 2024);
                assert_eq!(metadata.updated_at.unwrap().year(), 2024);
            }
            _ => panic!("Expected DocumentCreated"),
        }
    }
}
