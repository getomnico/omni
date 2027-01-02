use anyhow::{Result, anyhow};
use futures::stream::StreamExt;
use omni_connector_sdk::{ConnectorEvent, DocumentPermissions, SdkClient, SyncContext};
use std::collections::{BTreeMap, HashMap, HashSet, VecDeque};
use std::sync::Arc;
use tracing::{debug, error, info, warn};

use crate::access::{Accounts, Principals, ViewerGroup, fingerprint, group_permissions};
use crate::auth::AtlassianCredentials;
use crate::client::AtlassianApi;
use crate::groups::{send_atlassian_groups, send_viewer_groups};
use crate::models::{
    ConfluenceAccessClass, ConfluenceContentParent, ConfluenceContentRef, ConfluenceContentType,
    ConfluencePage, ConfluencePageStatus, ConfluenceSpace, IndexedPage,
};
use crate::pending::PendingChanges;
use crate::user_resolver::UserResolver;

const PAGES_PER_BATCH: usize = 50;
/// Retries make each failure slow, so an outage shouldn't be tried on every page.
const MAX_FAILURES_IN_A_ROW: u32 = 5;
const UNREADABLE_BATCHES_IN_AN_OUTAGE: u32 = 2;

pub struct ConfluenceProcessor {
    client: Arc<dyn AtlassianApi>,
    sdk_client: SdkClient,
    user_resolver: Arc<UserResolver>,
}

#[derive(Debug, Default)]
pub struct ConfluenceSyncResult {
    pub pages_processed: u32,
    pages_removed: u32,
    /// Indexed pages by "{space_id}:{page_id}".
    pub indexed_pages: HashMap<String, IndexedPage>,
}

fn page_key(space_id: &str, page_id: &str) -> String {
    format!("{}:{}", space_id, page_id)
}

/// View restrictions of a page and of everything above it, nearest first. A
/// reader has to pass all of them.
struct RestrictionChain {
    /// The page or nearest parent with a restriction of its own. All content
    /// below it without one has the same readers.
    nearest_id: String,
    restrictions: Vec<Principals>,
}

/// Who each item of a space's content tree is restricted to, loaded on demand.
/// A failed lookup is kept too, so that it isn't repeated for every page below
/// the item.
struct ContentTree<'a> {
    client: &'a dyn AtlassianApi,
    creds: &'a AtlassianCredentials,
    viewers: HashMap<String, Option<Option<Principals>>>,
    parents: HashMap<String, Option<Option<ConfluenceContentRef>>>,
}

impl ContentTree<'_> {
    async fn own_viewers(&mut self, content: &ConfluenceContentRef) -> Result<Option<Principals>> {
        if !self.viewers.contains_key(&content.id) {
            let viewers = self
                .client
                .get_confluence_content_viewers(self.creds, content)
                .await
                .inspect_err(|e| warn!("Failed to read restrictions of {:?}: {}", content, e))
                .ok();
            self.viewers.insert(content.id.clone(), viewers);
        }
        self.viewers[&content.id]
            .clone()
            .ok_or_else(|| anyhow!("Restrictions of {:?} can't be read", content))
    }

    async fn parent(
        &mut self,
        content: &ConfluenceContentRef,
    ) -> Result<Option<ConfluenceContentRef>> {
        if !self.parents.contains_key(&content.id) {
            let parent = self
                .client
                .get_confluence_content_parent(self.creds, content)
                .await
                .and_then(|parent| parent.to_ref())
                .inspect_err(|e| warn!("Failed to read the parent of {:?}: {}", content, e))
                .ok();
            self.parents.insert(content.id.clone(), parent);
        }
        self.parents[&content.id]
            .clone()
            .ok_or_else(|| anyhow!("The parent of {:?} can't be read", content))
    }

    async fn restriction_chain(&mut self, page_id: &str) -> Result<Option<RestrictionChain>> {
        let mut chain: Option<RestrictionChain> = None;
        let mut visited = HashSet::new();
        let mut current = Some(ConfluenceContentRef {
            content_type: ConfluenceContentType::Page,
            id: page_id.to_string(),
        });
        while let Some(content) = current {
            if !visited.insert(content.id.clone()) {
                return Err(anyhow!("Content {} is its own ancestor", content.id));
            }
            if let Some(viewers) = self.own_viewers(&content).await? {
                chain
                    .get_or_insert_with(|| RestrictionChain {
                        nearest_id: content.id.clone(),
                        restrictions: vec![],
                    })
                    .restrictions
                    .push(viewers);
            }
            current = self.parent(&content).await?;
        }
        Ok(chain)
    }
}

impl ConfluenceProcessor {
    pub fn new(
        client: Arc<dyn AtlassianApi>,
        sdk_client: SdkClient,
        user_resolver: Arc<UserResolver>,
    ) -> Self {
        Self {
            client,
            sdk_client,
            user_resolver,
        }
    }

    /// Brings every space up to date. Each sync reads who can open each page,
    /// because Atlassian doesn't report permission changes as page updates.
    ///
    /// `reindex` sends all pages again instead of only those whose version or
    /// permissions changed. Returns None if the sync was cancelled.
    pub async fn sync_spaces(
        &self,
        creds: &AtlassianCredentials,
        ctx: &SyncContext,
        pending: &PendingChanges<'_>,
        space_filters: Option<&[String]>,
        mut indexed_pages: HashMap<String, IndexedPage>,
        reindex: bool,
    ) -> Result<Option<ConfluenceSyncResult>> {
        self.user_resolver.app_users(creds).await?;
        let listed = self.client.get_confluence_spaces(creds).await?;
        if listed.is_empty() && !indexed_pages.is_empty() {
            return Err(anyhow!("Atlassian returned no Confluence spaces"));
        }
        let (spaces, unwanted): (Vec<ConfluenceSpace>, Vec<ConfluenceSpace>) = listed
            .into_iter()
            .partition(|space| is_wanted(space, space_filters));
        debug!("Found {} Confluence spaces to sync", spaces.len());
        for (key, page) in &mut indexed_pages {
            if let Some((space_id, _)) = key.split_once(':')
                && pending.is_left_over(space_id)
            {
                page.access = None;
            }
        }
        for (space_id, page_ids) in pending.left_over_documents() {
            for page_id in page_ids {
                let page = indexed_pages.entry(page_key(space_id, page_id));
                page.or_insert(IndexedPage {
                    version: 0,
                    access: None,
                });
            }
        }
        let mut result = ConfluenceSyncResult {
            pages_processed: 0,
            pages_removed: 0,
            indexed_pages,
        };
        self.remove_dropped_spaces(creds, ctx, pending, &spaces, &unwanted, &mut result)
            .await;
        let mut failed_spaces = 0;

        for space in &spaces {
            info!(
                "Syncing Confluence space: {} [key={}, id={}]",
                space.name, space.key, space.id
            );
            let processed_before = result.pages_processed;
            let synced = self
                .sync_space(creds, ctx, pending, space, reindex, &mut result)
                .await;
            if ctx.is_cancelled() {
                info!("Confluence sync {} cancelled", ctx.sync_run_id());
                return Ok(None);
            }
            match synced {
                Ok(()) => {
                    pending
                        .save_resume_point(|checkpoint| {
                            checkpoint.confluence_pages = result.indexed_pages.clone()
                        })
                        .await?
                }
                Err(e) => {
                    error!(
                        "Failed to sync space {}, will try again next sync: {:#}",
                        space.key, e
                    );
                    failed_spaces += 1;
                }
            }

            let processed = result.pages_processed - processed_before;
            if let Err(e) = self
                .sdk_client
                .increment_scanned(ctx.sync_run_id(), processed as i32)
                .await
            {
                error!("Failed to increment scanned count: {}", e);
            }
        }

        // A run that fails loses track of the pages it sent or removed.
        let changed_pages = result.pages_processed > 0 || result.pages_removed > 0;
        if failed_spaces > 0 && failed_spaces == spaces.len() && !changed_pages {
            return Err(anyhow!(
                "None of the {} Confluence spaces could be synced",
                failed_spaces
            ));
        }
        info!(
            "Completed Confluence sync. Pages processed: {}, spaces failed: {}",
            result.pages_processed, failed_spaces
        );
        Ok(Some(result))
    }

    /// Who can open the space itself. Fails if nobody is listed: some sites
    /// assign access in ways this endpoint doesn't show.
    async fn get_space_readers(
        &self,
        creds: &AtlassianCredentials,
        space: &ConfluenceSpace,
    ) -> Result<Principals> {
        let permissions = self
            .client
            .get_confluence_space_permissions(creds, &space.id)
            .await?;

        let mut readers = Principals::default();
        for permission in permissions {
            if permission.operation.key != "read" || permission.operation.target_type != "space" {
                continue;
            }
            match permission.principal.principal_type.as_str() {
                "user" => {
                    readers.users.insert(permission.principal.id);
                }
                "group" => {
                    readers.groups.insert(permission.principal.id);
                }
                "anonymous" => readers.anyone = true,
                "access-class" => {
                    match ConfluenceAccessClass::from_principal_id(&permission.principal.id) {
                        Some(class) => readers
                            .groups
                            .extend(self.user_resolver.access_groups(creds, class).await?),
                        None => warn!(
                            "Ignoring read permission of unknown access class '{}' in space {}",
                            permission.principal.id, space.key
                        ),
                    }
                }
                other => warn!(
                    "Ignoring read permission of unsupported type '{}' in space {}",
                    other, space.key
                ),
            }
        }
        if readers.is_empty() {
            return Err(anyhow!("Atlassian returned no readers for the space"));
        }
        Ok(readers)
    }

    async fn list_pages(
        &self,
        creds: &AtlassianCredentials,
        ctx: &SyncContext,
        space: &ConfluenceSpace,
    ) -> Result<Vec<ConfluencePage>> {
        let mut pages = Vec::new();
        let mut stream = self.client.get_confluence_pages(creds, &space.id);
        while let Some(page) = stream.next().await {
            if ctx.is_cancelled() {
                break;
            }
            pages.push(page?);
        }
        Ok(pages)
    }

    async fn sync_space(
        &self,
        creds: &AtlassianCredentials,
        ctx: &SyncContext,
        pending: &PendingChanges<'_>,
        space: &ConfluenceSpace,
        reindex: bool,
        result: &mut ConfluenceSyncResult,
    ) -> Result<()> {
        // Listed before the space's readers and the page restrictions are read, so
        // that those are never older than the versions whose text is sent.
        let pages = self.list_pages(creds, ctx, space).await?;
        if ctx.is_cancelled() {
            return Ok(());
        }
        let space_readers = self.get_space_readers(creds, space).await?;
        let space_permissions = space_readers
            .to_permissions(creds, &self.user_resolver, ctx.source_id())
            .await?;

        let groups = space_readers
            .groups
            .iter()
            .cloned()
            .map(|id| (id, None))
            .collect();
        send_atlassian_groups(creds, ctx, &self.user_resolver, &groups).await;

        let page_viewers = self
            .client
            .get_confluence_space_page_viewers(creds, &space.key)
            .await
            .unwrap_or_else(|e| {
                warn!(
                    "Failed to read page restrictions of space {} at once, reading them one by one: {}",
                    space.key, e
                );
                HashMap::new()
            });
        let mut tree = ContentTree {
            client: self.client.as_ref(),
            creds,
            viewers: page_viewers
                .into_iter()
                .map(|(id, viewers)| (id, Some(viewers)))
                .collect(),
            parents: HashMap::new(),
        };
        for page in &pages {
            let parent = ConfluenceContentParent {
                parent_id: page.parent_id.clone(),
                parent_type: page.parent_type,
            };
            tree.parents.insert(page.id.clone(), parent.to_ref().ok());
        }

        let listed_ids: HashSet<String> = pages.iter().map(|page| page.id.clone()).collect();
        let mut chains: BTreeMap<String, Vec<Principals>> = BTreeMap::new();
        let mut changed = Vec::new();

        for page in pages {
            if ctx.is_cancelled() {
                return Ok(());
            }
            let key = page_key(&page.space_id, &page.id);
            let wanted = match page.status {
                ConfluencePageStatus::Current => true,
                ConfluencePageStatus::Archived => result.indexed_pages.contains_key(&key),
                _ => false,
            };
            if !wanted {
                debug!("Skipping page {} with status: {:?}", page.id, page.status);
                continue;
            }

            let permissions = match tree.restriction_chain(&page.id).await {
                Ok(None) => space_permissions.clone(),
                Ok(Some(chain)) => {
                    let name = viewer_group_name(ctx.source_id(), &chain.nearest_id);
                    chains.insert(chain.nearest_id, chain.restrictions);
                    group_permissions(name)
                }
                Err(e) => {
                    warn!(
                        "Skipping page {} until its readers are known: {:#}",
                        page.id, e
                    );
                    continue;
                }
            };
            let access = Some(fingerprint(&permissions)?);
            let up_to_date = result.indexed_pages.get(&key).is_some_and(|indexed| {
                indexed.version == page.version.number && indexed.access == access
            });
            if reindex || !up_to_date {
                changed.push((page, permissions));
            }
        }

        let viewer_groups = self
            .viewer_groups(creds, ctx.source_id(), &space_readers, chains)
            .await;
        send_viewer_groups(ctx, viewer_groups).await;

        let new = changed
            .iter()
            .filter(|(page, _)| {
                let key = page_key(&page.space_id, &page.id);
                !result.indexed_pages.contains_key(&key)
            })
            .map(|(page, _)| page.id.clone())
            .collect();
        pending
            .add_new(BTreeMap::from([(space.id.clone(), new)]))
            .await?;

        // A space's text may not fit into memory at once.
        let mut batches = changed.chunks(PAGES_PER_BATCH);
        let mut unreadable_in_a_row = 0;
        let mut none_readable = !changed.is_empty();
        for batch in batches.by_ref() {
            if ctx.is_cancelled() {
                return Ok(());
            }
            let readable = self
                .index_pages(creds, ctx, pending, space, batch, result)
                .await?;
            unreadable_in_a_row = if readable { 0 } else { unreadable_in_a_row + 1 };
            none_readable &= !readable;
            if unreadable_in_a_row == UNREADABLE_BATCHES_IN_AN_OUTAGE {
                for (page, permissions) in batches.flatten() {
                    self.leave_for_next_sync(ctx, pending, page, permissions, result)
                        .await?;
                }
                break;
            }
        }

        self.delete_missing_pages(creds, ctx, pending, &space.id, &listed_ids, result)
            .await;
        if unreadable_in_a_row == UNREADABLE_BATCHES_IN_AN_OUTAGE || none_readable {
            return Err(anyhow!("Its pages can't be read for now"));
        }
        Ok(())
    }

    /// Reads pages by themselves if they can't be read together, so that one of
    /// them doesn't hold back the others. After several failures in a row it goes
    /// on from the other end, in case only those pages are broken, and then gives
    /// up. Returns the pages by id, or None if it gave up without reading any.
    async fn read_pages(
        &self,
        creds: &AtlassianCredentials,
        ctx: &SyncContext,
        ids: &[String],
    ) -> Option<HashMap<String, ConfluencePage>> {
        match self.client.get_confluence_pages_with_body(creds, ids).await {
            Ok(pages) => return Some(pages.into_iter().map(|p| (p.id.clone(), p)).collect()),
            Err(e) => warn!(
                "Failed to read {} pages at once, reading them one by one: {:#}",
                ids.len(),
                e
            ),
        }
        let mut pages = HashMap::new();
        let mut untried: VecDeque<&String> = ids.iter().collect();
        for from_start in [true, false] {
            let mut failures_in_a_row = 0;
            while failures_in_a_row < MAX_FAILURES_IN_A_ROW && !ctx.is_cancelled() {
                let next = match from_start {
                    true => untried.pop_front(),
                    false => untried.pop_back(),
                };
                let Some(id) = next else {
                    return Some(pages);
                };
                report_activity(ctx).await;
                match self.client.get_confluence_page_by_id(creds, id).await {
                    Ok(page) => {
                        failures_in_a_row = 0;
                        pages.extend(page.map(|page| (id.clone(), page)));
                    }
                    Err(e) => {
                        error!("Failed to read Confluence page {}: {:#}", id, e);
                        failures_in_a_row += 1;
                    }
                }
            }
        }
        (!pages.is_empty()).then_some(pages)
    }

    /// Leaves a page for the next sync. An indexed one stays only if its readers
    /// are still the same, as new ones can't be sent without its text.
    async fn leave_for_next_sync(
        &self,
        ctx: &SyncContext,
        pending: &PendingChanges<'_>,
        page: &ConfluencePage,
        permissions: &DocumentPermissions,
        result: &mut ConfluenceSyncResult,
    ) -> Result<()> {
        let access = Some(fingerprint(permissions)?);
        let key = page_key(&page.space_id, &page.id);
        let indexed = result.indexed_pages.get(&key);
        if indexed.is_some_and(|indexed| indexed.access != access) {
            self.remove_page(ctx, pending, &page.space_id, &page.id, result)
                .await;
            // Archived pages are only synced while they are listed here.
            if page.status == ConfluencePageStatus::Archived {
                result.indexed_pages.entry(key).or_insert(IndexedPage {
                    version: 0,
                    access: None,
                });
            }
        }
        Ok(())
    }

    /// Returns false if none of the pages could be read.
    async fn index_pages(
        &self,
        creds: &AtlassianCredentials,
        ctx: &SyncContext,
        pending: &PendingChanges<'_>,
        space: &ConfluenceSpace,
        listed: &[(ConfluencePage, DocumentPermissions)],
        result: &mut ConfluenceSyncResult,
    ) -> Result<bool> {
        let ids: Vec<String> = listed.iter().map(|(page, _)| page.id.clone()).collect();
        let read = self.read_pages(creds, ctx, &ids).await;
        let readable = read.is_some();
        let mut pages = read.unwrap_or_default();
        let authors = pages.values().map(|page| page.author_id.clone()).collect();
        let authors = self
            .user_resolver
            .display_names(creds, &authors)
            .await
            .unwrap_or_else(|e| {
                warn!(
                    "Failed to read who wrote the pages of {}: {:#}",
                    space.key, e
                );
                HashMap::new()
            });

        for (listed, permissions) in listed {
            if ctx.is_cancelled() {
                return Ok(true);
            }
            // The permissions hold for the page's listed version and position.
            let Some(page) = pages.remove(&listed.id).filter(|page| {
                page.space_id == listed.space_id
                    && page.parent_id == listed.parent_id
                    && page.status == listed.status
                    && page.version.number == listed.version.number
            }) else {
                warn!(
                    "Page {} can't be read or changed during the sync, leaving it for the next one",
                    listed.id
                );
                self.leave_for_next_sync(ctx, pending, listed, permissions, result)
                    .await?;
                continue;
            };
            let author = authors.get(&page.author_id).cloned();
            match self
                .index_page(
                    creds,
                    ctx,
                    pending,
                    space,
                    page,
                    author,
                    permissions.clone(),
                    result,
                )
                .await
            {
                Ok(true) => result.pages_processed += 1,
                Ok(false) => {}
                Err(e) => {
                    error!("Failed to index Confluence page {}: {:#}", listed.id, e);
                    self.leave_for_next_sync(ctx, pending, listed, permissions, result)
                        .await?;
                }
            }
        }
        Ok(readable)
    }

    /// Returns whether the page was sent to the index.
    #[allow(clippy::too_many_arguments)]
    async fn index_page(
        &self,
        creds: &AtlassianCredentials,
        ctx: &SyncContext,
        pending: &PendingChanges<'_>,
        space: &ConfluenceSpace,
        page: ConfluencePage,
        author: Option<String>,
        permissions: DocumentPermissions,
        result: &mut ConfluenceSyncResult,
    ) -> Result<bool> {
        let key = page_key(&page.space_id, &page.id);
        let access = Some(fingerprint(&permissions)?);
        let indexed = result.indexed_pages.get(&key);
        let access_changed = indexed.is_some_and(|p| p.access != access);
        let now_indexed = IndexedPage {
            version: page.version.number,
            access,
        };

        let content = page.extract_plain_text();
        if content.is_empty() {
            debug!("Page {} has no content", page.id);
            if let Some(indexed) = indexed {
                let was_sent = indexed.access.is_some();
                if was_sent {
                    pending.add(&page.space_id).await?;
                }
                self.emit_deleted(ctx, &page.space_id, &page.id).await?;
                result.pages_removed += u32::from(was_sent);
            }
            result.indexed_pages.insert(key, now_indexed);
            return Ok(false);
        }
        if access_changed {
            pending.add(&page.space_id).await?;
        }

        debug!(
            "Processing Confluence page: {} in space {} (content length: {} chars)",
            page.title,
            page.space_id,
            content.len()
        );
        let content_id = self
            .sdk_client
            .store_content(ctx.sync_run_id(), &content)
            .await?;
        let event = page.to_connector_event(
            ctx.sync_run_id().to_string(),
            ctx.source_id().to_string(),
            &creds.site_base(),
            content_id,
            permissions,
            space,
            author,
        );
        self.sdk_client
            .emit_event(ctx.sync_run_id(), ctx.source_id(), event)
            .await?;
        result.indexed_pages.insert(key, now_indexed);
        Ok(true)
    }

    async fn emit_deleted(&self, ctx: &SyncContext, space_id: &str, page_id: &str) -> Result<()> {
        let event = ConnectorEvent::DocumentDeleted {
            sync_run_id: ctx.sync_run_id().to_string(),
            source_id: ctx.source_id().to_string(),
            document_id: format!("confluence_page_{}_{}", space_id, page_id),
        };
        self.sdk_client
            .emit_event(ctx.sync_run_id(), ctx.source_id(), event)
            .await?;
        Ok(())
    }

    /// Removes indexed pages that are no longer in the space: trashed, moved
    /// elsewhere, or no longer shared with the connector.
    async fn delete_missing_pages(
        &self,
        creds: &AtlassianCredentials,
        ctx: &SyncContext,
        pending: &PendingChanges<'_>,
        space_id: &str,
        listed_ids: &HashSet<String>,
        result: &mut ConfluenceSyncResult,
    ) {
        let prefix = page_key(space_id, "");
        let missing: Vec<String> = result
            .indexed_pages
            .keys()
            .filter_map(|key| key.strip_prefix(&prefix))
            .filter(|id| !listed_ids.contains(*id))
            .map(|id| id.to_string())
            .collect();

        for page_id in missing {
            if ctx.is_cancelled() {
                return;
            }
            report_activity(ctx).await;
            match self.client.get_confluence_page_by_id(creds, &page_id).await {
                Ok(Some(page))
                    if page.space_id == space_id
                        && matches!(
                            page.status,
                            ConfluencePageStatus::Current | ConfluencePageStatus::Archived
                        ) => {}
                Ok(_) => {
                    self.remove_page(ctx, pending, space_id, &page_id, result)
                        .await
                }
                Err(e) => warn!("Failed to look up missing page {}: {:#}", page_id, e),
            }
        }
    }

    async fn remove_page(
        &self,
        ctx: &SyncContext,
        pending: &PendingChanges<'_>,
        space_id: &str,
        page_id: &str,
        result: &mut ConfluenceSyncResult,
    ) {
        let key = page_key(space_id, page_id);
        // Without an access, it may never have been sent, and the next sync
        // reads it again anyway. Marking the whole space as changed for it would
        // make a long outage remove the space's other pages.
        let was_sent = result
            .indexed_pages
            .get(&key)
            .is_some_and(|page| page.access.is_some());
        let marked = match was_sent {
            true => pending.add(space_id).await,
            false => Ok(()),
        };
        let removed = match marked {
            Ok(()) => self.emit_deleted(ctx, space_id, page_id).await,
            Err(e) => Err(e),
        };
        match removed {
            Ok(()) => {
                result.indexed_pages.remove(&key);
                result.pages_removed += u32::from(was_sent);
            }
            Err(e) => error!("Failed to remove page {}: {:#}", page_id, e),
        }
    }

    /// Removes the pages of spaces that are no longer synced: deselected by an
    /// admin, deleted, or no longer shared with the connector.
    async fn remove_dropped_spaces(
        &self,
        creds: &AtlassianCredentials,
        ctx: &SyncContext,
        pending: &PendingChanges<'_>,
        spaces: &[ConfluenceSpace],
        unwanted: &[ConfluenceSpace],
        result: &mut ConfluenceSyncResult,
    ) {
        let mut dropped: BTreeMap<String, Vec<String>> = BTreeMap::new();
        for key in result.indexed_pages.keys() {
            if let Some((space_id, page_id)) = key.split_once(':')
                && !spaces.iter().any(|space| space.id == space_id)
            {
                let pages = dropped.entry(space_id.to_string()).or_default();
                pages.push(page_id.to_string());
            }
        }
        for (space_id, page_ids) in dropped {
            info!(
                "Space {} is no longer synced, checking its {} pages",
                space_id,
                page_ids.len()
            );
            if unwanted.iter().any(|space| space.id == space_id) {
                for page_id in page_ids {
                    if ctx.is_cancelled() {
                        return;
                    }
                    self.remove_page(ctx, pending, &space_id, &page_id, result)
                        .await;
                }
            } else {
                self.delete_missing_pages(creds, ctx, pending, &space_id, &HashSet::new(), result)
                    .await;
            }
        }
    }

    async fn viewer_groups(
        &self,
        creds: &AtlassianCredentials,
        source_id: &str,
        space_readers: &Principals,
        chains: BTreeMap<String, Vec<Principals>>,
    ) -> Vec<ViewerGroup> {
        let mut groups = Vec::new();
        for (content_id, restrictions) in chains {
            match self
                .viewer_emails(creds, space_readers, &restrictions)
                .await
            {
                Ok(member_emails) => groups.push(ViewerGroup {
                    name: viewer_group_name(source_id, &content_id),
                    display_name: format!("Viewers of Confluence content {}", content_id),
                    member_emails,
                }),
                Err(e) => warn!(
                    "Failed to work out who can view content {}, will try again next sync: {:#}",
                    content_id, e
                ),
            }
        }
        groups
    }

    async fn viewer_emails(
        &self,
        creds: &AtlassianCredentials,
        space_readers: &Principals,
        restrictions: &[Principals],
    ) -> Result<Vec<String>> {
        let mut viewers = self.user_resolver.accounts(creds, space_readers).await?;
        for restriction in restrictions {
            viewers = viewers.intersect(self.user_resolver.accounts(creds, restriction).await?);
        }
        match viewers {
            Accounts::Only(ids) => self.user_resolver.emails(creds, &ids).await,
            Accounts::Everyone => Err(anyhow!("A restriction can't let everyone in")),
        }
    }
}

/// A sync that seems idle is stopped, and a page that can't be read takes up to
/// minutes.
async fn report_activity(ctx: &SyncContext) {
    if let Err(e) = ctx.heartbeat().await {
        warn!("Failed to report that the sync is active: {}", e);
    }
}

fn is_wanted(space: &ConfluenceSpace, space_filters: Option<&[String]>) -> bool {
    // Personal spaces ("~accountId" keyed) are user scratchpads; the permission
    // model there isn't meaningful for org-wide indexing and the noise outweighs
    // the value.
    space.r#type != "personal"
        && space_filters
            .is_none_or(|filters| filters.iter().any(|f| f.eq_ignore_ascii_case(&space.key)))
}

fn viewer_group_name(source_id: &str, content_id: &str) -> String {
    format!("confluence-viewers:{}:{}", source_id, content_id)
}
