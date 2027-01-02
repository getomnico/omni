import type { SdkClient } from './client.js';
import {
  EventType,
  SyncMode,
  UserFilterMode,
  type Document,
  type DocumentIdsPage,
  type DocumentMetadata,
  type DocumentPermissions,
  type ConnectorEventPayload,
  type GroupMembershipEventPayload,
  type PersonDeletedEventPayload,
  type PersonSyncEventPayload,
  type PersonSyncRecord,
  type UnseenRemoval,
} from './models.js';
import { ContentStorage } from './storage.js';
import { getLogger } from './logger.js';

const logger = getLogger('sdk:context');

const UNSEEN_PAGE_SIZE = 1_000;

/** Buffer thresholds (size, timeMs) per sync mode. `null` timeMs = flush-on-emit. */
function thresholdsFor(syncMode: SyncMode): { size: number; timeMs: number | null } {
  if (syncMode === SyncMode.FULL) return { size: 500, timeMs: 300_000 };
  if (syncMode === SyncMode.REALTIME) return { size: 1, timeMs: null };
  return { size: 100, timeMs: 60_000 }; // Incremental (default)
}

export class SyncContext {
  private readonly client: SdkClient;
  private readonly _syncRunId: string;
  private readonly _sourceId: string;
  private _state: Record<string, unknown>;
  private readonly abortController: AbortController;
  private _documentsEmitted = 0;
  private _documentsScanned = 0;
  private readonly _contentStorage: ContentStorage;
  private readonly _syncMode: SyncMode;
  private readonly _isResume: boolean;
  private readonly bufferSizeThreshold: number;
  private readonly bufferTimeThresholdMs: number | null;
  private eventBuffer: ConnectorEventPayload[] = [];
  private oldestEventAt: number | null = null;
  private readonly seen = new Set<string>();
  private readonly deleted = new Set<string>();
  private readonly _sourceType: string | null;
  private readonly _userFilterMode: UserFilterMode;
  private readonly _userWhitelist: ReadonlySet<string>;
  private readonly _userBlacklist: ReadonlySet<string>;

  constructor(
    client: SdkClient,
    syncRunId: string,
    sourceId: string,
    state?: Record<string, unknown>,
    syncMode: SyncMode = SyncMode.INCREMENTAL,
    documentsScanned = 0,
    documentsUpdated = 0,
    options?: {
      isResume?: boolean;
      sourceType?: string | null;
      userFilterMode?: UserFilterMode;
      userWhitelist?: string[] | null;
      userBlacklist?: string[] | null;
    }
  ) {
    this.client = client;
    this._syncRunId = syncRunId;
    this._sourceId = sourceId;
    this._state = state ?? {};
    this.abortController = new AbortController();
    this._contentStorage = new ContentStorage(client, syncRunId);
    this._syncMode = syncMode;
    this._isResume = options?.isResume ?? false;
    const thresholds = thresholdsFor(syncMode);
    this.bufferSizeThreshold = thresholds.size;
    this.bufferTimeThresholdMs = thresholds.timeMs;
    // Seed counters from the dispatch payload so resume continues from
    // the manager's running tally rather than restarting at zero.
    this._documentsScanned = documentsScanned;
    this._documentsEmitted = documentsUpdated;
    this._sourceType = options?.sourceType ?? null;
    this._userFilterMode = options?.userFilterMode ?? UserFilterMode.ALL;
    // Store as lowercased set so shouldIndexUser is case-insensitive
    // (mirrors Python's should_index_user; deliberately differs from
    // Rust's case-sensitive Source::should_index_user).
    this._userWhitelist = new Set(
      (options?.userWhitelist ?? []).map((e) => e.toLowerCase())
    );
    this._userBlacklist = new Set(
      (options?.userBlacklist ?? []).map((e) => e.toLowerCase())
    );
  }

  get syncRunId(): string {
    return this._syncRunId;
  }

  get sourceId(): string {
    return this._sourceId;
  }

  get state(): Record<string, unknown> {
    return this._state;
  }

  get contentStorage(): ContentStorage {
    return this._contentStorage;
  }

  get documentsEmitted(): number {
    return this._documentsEmitted;
  }

  get documentsScanned(): number {
    return this._documentsScanned;
  }

  /**
   * The sync mode the manager dispatched this run with — full, incremental,
   * or realtime. Connectors should branch reset/resume behavior on this,
   * not on `state` presence: a manual "Full" trigger from the UI carries
   * existing state but should still reset cursors and run delete
   * reconciliation.
   */
  get syncMode(): SyncMode {
    return this._syncMode;
  }

  get isResume(): boolean {
    return this._isResume;
  }

  get sourceType(): string | null {
    return this._sourceType;
  }

  private async bufferEvent(event: ConnectorEventPayload): Promise<void> {
    this.eventBuffer.push(event);
    if (this.oldestEventAt === null) {
      this.oldestEventAt = Date.now();
    }

    const sizeHit = this.eventBuffer.length >= this.bufferSizeThreshold;
    const timeHit =
      this.bufferTimeThresholdMs !== null &&
      this.oldestEventAt !== null &&
      Date.now() - this.oldestEventAt >= this.bufferTimeThresholdMs;
    if (sizeHit || timeHit) {
      await this.flush();
    }
  }

  async flush(): Promise<void> {
    if (this.eventBuffer.length === 0) {
      return;
    }
    const batch = this.eventBuffer;
    this.eventBuffer = [];
    this.oldestEventAt = null;
    try {
      await this.client.emitEventBatch(this._syncRunId, this._sourceId, batch);
    } catch (error) {
      this.eventBuffer = [...batch, ...this.eventBuffer];
      this.oldestEventAt ??= Date.now();
      throw error;
    }
  }

  async emit(doc: Document): Promise<void> {
    // Shim Document.title into metadata.title — the indexer reads only
    // metadata.title and falls back to "Untitled" otherwise. Non-mutating
    // spread so the caller's Document is never modified (broader than
    // Python's conditional shim, which skips bare-metadata docs).
    const metadata: DocumentMetadata = { ...(doc.metadata ?? {}) };
    if (!metadata.title) {
      metadata.title = doc.title;
    }
    const event: ConnectorEventPayload = {
      type: EventType.DOCUMENT_CREATED,
      sync_run_id: this._syncRunId,
      source_id: this._sourceId,
      document_id: doc.external_id,
      content_id: doc.content_id,
      metadata,
      permissions: doc.permissions ?? { public: false, users: [], groups: [] },
      attributes: doc.attributes,
    };
    this.markSeen([doc.external_id]);
    await this.bufferEvent(event);
    this._documentsEmitted++;
  }

  async emitUpdated(doc: Document): Promise<void> {
    const metadata: DocumentMetadata = { ...(doc.metadata ?? {}) };
    if (!metadata.title) {
      metadata.title = doc.title;
    }
    const event: ConnectorEventPayload = {
      type: EventType.DOCUMENT_UPDATED,
      sync_run_id: this._syncRunId,
      source_id: this._sourceId,
      document_id: doc.external_id,
      content_id: doc.content_id,
      metadata,
      permissions: doc.permissions,
      attributes: doc.attributes,
    };
    this.markSeen([doc.external_id]);
    await this.bufferEvent(event);
    this._documentsEmitted++;
  }

  async emitDeleted(externalId: string): Promise<void> {
    const event: ConnectorEventPayload = {
      type: EventType.DOCUMENT_DELETED,
      sync_run_id: this._syncRunId,
      source_id: this._sourceId,
      document_id: externalId,
    };
    if (this.canRemoveUnseen()) {
      this.seen.delete(externalId);
      this.deleted.add(externalId);
    }
    await this.bufferEvent(event);
  }

  /**
   * Note documents that are in the app but that this sync doesn't emit, such as
   * unchanged ones and ones it couldn't read. Only needed before `removeUnseen()`.
   * Emitted documents count by themselves.
   */
  markSeen(externalIds: Iterable<string>): void {
    if (!this.canRemoveUnseen()) return;
    for (const id of externalIds) this.seen.add(id);
  }

  /**
   * Whether this sync can have listed everything on its own. Others don't need to
   * remember the documents they dealt with, and a realtime sync can run for weeks.
   */
  private canRemoveUnseen(): boolean {
    return !this._isResume && this._syncMode !== SyncMode.REALTIME;
  }

  /**
   * Remove the source's documents that this sync neither emitted nor marked as seen.
   *
   * Call it once, at the end of a sync that listed everything in the app. Don't call
   * it when any listing failed or was cut short, or when the sync only asked for
   * changes.
   *
   * Nothing is removed in a resumed, cancelled or realtime sync. If very many
   * documents are gone, or all of them, they wait for a later sync to confirm it. So
   * forget the version of every item that is gone from the app, also of those whose
   * documents stay for now. An Omni version that is too old for this removes nothing.
   */
  async removeUnseen(): Promise<UnseenRemoval> {
    const result: UnseenRemoval = { removed: [], complete: false };
    if (!this.canRemoveUnseen() || this.isCancelled()) return result;
    await this.flush();

    const unseen: string[] = [];
    let after: string | null = null;
    for (;;) {
      const page: DocumentIdsPage | null = await this.client.listDocuments(
        this._syncRunId,
        after
      );
      if (page === null) {
        logger.warn("This Omni version can't remove unseen documents, so they stay");
        return result;
      }
      for (const id of page.document_ids) {
        if (!this.seen.has(id) && !this.deleted.has(id)) unseen.push(id);
      }
      if (page.done) break;
      after = page.document_ids[page.document_ids.length - 1];
    }
    for (let start = 0; start < unseen.length; start += UNSEEN_PAGE_SIZE) {
      await this.client.addUnseenDocuments(
        this._syncRunId,
        unseen.slice(start, start + UNSEEN_PAGE_SIZE)
      );
    }

    const { decision, waiting } = await this.client.decideUnseenDocuments(
      this._syncRunId,
      this.seen.size,
      unseen.length
    );
    if (decision !== 'remove') return result;
    while (!this.isCancelled()) {
      const page = await this.client.removeUnseenDocuments(this._syncRunId);
      for (const id of page.document_ids) result.removed.push(id);
      if (page.done) {
        result.complete = !waiting;
        break;
      }
    }
    return result;
  }

  async emitGroupMembership(
    groupEmail: string,
    memberEmails: string[],
    groupName?: string,
  ): Promise<void> {
    const event: GroupMembershipEventPayload = {
      type: EventType.GROUP_MEMBERSHIP_SYNC,
      sync_run_id: this._syncRunId,
      source_id: this._sourceId,
      group_email: groupEmail,
      group_name: groupName,
      member_emails: memberEmails,
    };
    await this.bufferEvent(event);
  }

  async emitPersonSync(person: PersonSyncRecord): Promise<void> {
    const event: PersonSyncEventPayload = {
      type: EventType.PERSON_SYNC,
      sync_run_id: this._syncRunId,
      source_id: this._sourceId,
      person,
    };
    await this.bufferEvent(event);
  }

  async emitPersonDeleted(email: string): Promise<void> {
    const event: PersonDeletedEventPayload = {
      type: EventType.PERSON_DELETED,
      sync_run_id: this._syncRunId,
      source_id: this._sourceId,
      email,
    };
    await this.bufferEvent(event);
  }

  emitError(externalId: string, error: string): void {
    logger.warn(`Document error for ${externalId}: ${error}`);
  }

  async incrementScanned(): Promise<void> {
    this._documentsScanned++;
    await this.client.incrementScanned(this._syncRunId);
  }

  /**
   * Bump the server-side documents_updated counter for this sync run.
   *
   * Mirrors Rust SDK's increment_updated. The connector author chooses
   * what counts as "updated" — typically called once per successfully
   * persisted emit/emitUpdated, or batched (e.g. once per processed
   * chunk). Errors propagate so the caller can decide whether a stat
   * miss should fail the sync or be swallowed.
   */
  async incrementUpdated(count: number): Promise<void> {
    if (count <= 0) return;
    await this.client.incrementUpdated(this._syncRunId, count);
  }

  /**
   * Check whether a user should be indexed under this source's user-filter
   * settings. Mirrors the Python SDK's should_index_user.
   *
   * Connectors call this themselves before emitting per-user records — the
   * SDK does NOT auto-skip on emit, since the connector knows whether a
   * given doc is "owned by a user" or workspace-shared.
   *
   * Empty email: ALL admits, WHITELIST/BLACKLIST reject (matches Python).
   * Comparison is case-insensitive (Rust's equivalent is case-sensitive —
   * deliberate divergence; lowercasing here is the friendlier default and
   * matches operator expectations).
   */
  shouldIndexUser(userEmail: string): boolean {
    if (this._userFilterMode === UserFilterMode.ALL) return true;
    const email = userEmail.toLowerCase();
    if (!email) return false;
    if (this._userFilterMode === UserFilterMode.WHITELIST) {
      return this._userWhitelist.has(email);
    }
    if (this._userFilterMode === UserFilterMode.BLACKLIST) {
      return !this._userBlacklist.has(email);
    }
    return true;
  }

  /** Return the Omni email of the user who owns this source. */
  async getUserEmailForSource(): Promise<string> {
    return this.client.getUserEmailForSource(this._sourceId);
  }

  /**
   * Checkpoint state for resumability. Call periodically for long syncs.
   *
   * Flushes buffered events first — without this, a crash right after
   * checkpointing would lose events that the connector considered emitted
   * (the next run resumes past them).
   */
  async saveCheckpoint(checkpoint: Record<string, unknown>): Promise<void> {
    await this.flush();
    this._state = checkpoint;
    await this.client.updateCheckpoint(this._syncRunId, checkpoint);
    await this.client.heartbeat(this._syncRunId);
  }

  async saveState(state: Record<string, unknown>): Promise<void> {
    await this.saveCheckpoint(state);
  }

  async complete(newState?: Record<string, unknown>): Promise<void> {
    await this.flush();
    if (newState !== undefined) {
      this._state = newState;
      await this.client.updateCheckpoint(this._syncRunId, newState);
    }
    await this.client.complete(this._syncRunId);
  }

  async fail(error: string): Promise<void> {
    try {
      await this.flush();
    } catch (e) {
      logger.warn(
        `flush before fail() failed (continuing): sync_run=${this._syncRunId}: ${e}`
      );
    }
    await this.client.fail(this._syncRunId, error);
  }

  isCancelled(): boolean {
    return this.abortController.signal.aborted;
  }

  _setCancelled(): void {
    this.abortController.abort();
  }
}
