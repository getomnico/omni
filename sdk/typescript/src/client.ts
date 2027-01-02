import { readFileSync } from 'node:fs';
import { join } from 'node:path';

import { SdkClientError, ConfigurationError } from './errors.js';
import {
  DocumentIdsPageSchema,
  SdkSourceSyncDataSchema,
  UnseenDecisionResponseSchema,
  serializeConnectorEvent,
  type ConnectorEventPayload,
  type ConnectorManifest,
  type DocumentIdsPage,
  type SdkSourceSyncData,
  type UnseenDecisionResponse,
} from './models.js';

// Extraction can OCR a scanned file for minutes, and the AI service stops
// working on a file once its client gave up, so extraction waits longer than
// other requests. Node's fetch gives up on response headers after 5 minutes
// anyway.
const EXTRACT_TIMEOUT_MS = 5 * 60 * 1000;

const MIN_SECRET_LENGTH = 32;

/**
 * The secret that proves to the connector manager which connector is calling. It comes from
 * CONNECTOR_SECRET, or else from the file with that name in SERVICE_SECRETS_DIR.
 */
function readConnectorSecret(): string {
  let secret = process.env.CONNECTOR_SECRET?.trim();
  if (!secret) {
    const dir = process.env.SERVICE_SECRETS_DIR;
    if (!dir) {
      throw new ConfigurationError('CONNECTOR_SECRET or SERVICE_SECRETS_DIR must be set');
    }
    secret = readFileSync(join(dir, 'CONNECTOR_SECRET'), 'utf8').trim();
  }
  if (secret.length < MIN_SECRET_LENGTH) {
    throw new ConfigurationError(
      `CONNECTOR_SECRET must have at least ${MIN_SECRET_LENGTH} characters`
    );
  }
  return secret;
}

export class SdkClient {
  private readonly baseUrl: string;
  private readonly timeout: number;
  private readonly callerHeaders: Record<string, string>;

  constructor(baseUrl?: string, timeout = 30000) {
    const url = baseUrl ?? process.env.CONNECTOR_MANAGER_URL;
    if (!url) {
      throw new ConfigurationError('CONNECTOR_MANAGER_URL environment variable not set');
    }
    this.baseUrl = url.replace(/\/$/, '');
    this.timeout = timeout;
    this.callerHeaders = { 'Omni-Caller-Secret': readConnectorSecret() };
  }

  static fromEnv(): SdkClient {
    return new SdkClient();
  }

  async emitEvent(
    syncRunId: string,
    sourceId: string,
    event: ConnectorEventPayload
  ): Promise<void> {
    const payload = {
      sync_run_id: syncRunId,
      source_id: sourceId,
      event: serializeConnectorEvent(event),
    };

    const response = await this.post('/sdk/events', payload);
    if (!response.ok) {
      const text = await response.text();
      throw new SdkClientError(
        `Failed to emit event: ${response.status} - ${text}`,
        response.status
      );
    }
  }

  async emitEventBatch(
    syncRunId: string,
    sourceId: string,
    events: ConnectorEventPayload[]
  ): Promise<void> {
    if (events.length === 0) {
      return;
    }

    const payload = {
      sync_run_id: syncRunId,
      source_id: sourceId,
      events: events.map((e) => serializeConnectorEvent(e)),
    };

    const response = await this.post('/sdk/events/batch', payload);
    if (!response.ok) {
      const text = await response.text();
      throw new SdkClientError(
        `Failed to emit event batch (${events.length} events): ${response.status} - ${text}`,
        response.status
      );
    }
  }

  async extractAndStoreContent(
    syncRunId: string,
    data: Buffer | Uint8Array,
    mimeType: string,
    filename?: string
  ): Promise<string> {
    const formData = new FormData();
    formData.append('sync_run_id', syncRunId);
    formData.append('mime_type', mimeType);
    formData.append('data', new Blob([data]), 'file');
    if (filename) {
      formData.append('filename', filename);
    }

    const url = `${this.baseUrl}/sdk/extract-content`;
    const response = await fetch(url, {
      method: 'POST',
      headers: this.callerHeaders,
      body: formData,
      signal: AbortSignal.timeout(Math.max(this.timeout, EXTRACT_TIMEOUT_MS)),
    });

    if (!response.ok) {
      const text = await response.text();
      throw new SdkClientError(
        `Failed to extract content: ${response.status} - ${text}`,
        response.status
      );
    }

    const result = (await response.json()) as { content_id: string };
    return result.content_id;
  }

  async extractText(
    syncRunId: string,
    data: Buffer | Uint8Array,
    mimeType: string,
    filename?: string
  ): Promise<string> {
    const formData = new FormData();
    formData.append('sync_run_id', syncRunId);
    formData.append('mime_type', mimeType);
    formData.append('data', new Blob([data]), 'file');
    if (filename) {
      formData.append('filename', filename);
    }

    const url = `${this.baseUrl}/sdk/extract-text`;
    const response = await fetch(url, {
      method: 'POST',
      headers: this.callerHeaders,
      body: formData,
      signal: AbortSignal.timeout(Math.max(this.timeout, EXTRACT_TIMEOUT_MS)),
    });

    if (!response.ok) {
      const text = await response.text();
      throw new SdkClientError(
        `Failed to extract text: ${response.status} - ${text}`,
        response.status
      );
    }

    const result = (await response.json()) as { text: string };
    return result.text;
  }

  async storeContent(
    syncRunId: string,
    content: string,
    contentType = 'text/plain'
  ): Promise<string> {
    const payload = {
      sync_run_id: syncRunId,
      content,
      content_type: contentType,
    };

    const response = await this.post('/sdk/content', payload);
    if (!response.ok) {
      const text = await response.text();
      throw new SdkClientError(
        `Failed to store content: ${response.status} - ${text}`,
        response.status
      );
    }

    const data = (await response.json()) as { content_id: string };
    return data.content_id;
  }

  async updateCheckpoint(
    syncRunId: string,
    checkpoint: Record<string, unknown>
  ): Promise<void> {
    const response = await this.put(
      `/sdk/sync/${syncRunId}/checkpoint`,
      checkpoint
    );
    if (!response.ok) {
      const text = await response.text();
      throw new SdkClientError(
        `Failed to update checkpoint: ${response.status} - ${text}`,
        response.status
      );
    }
  }

  async updateConnectorState(
    sourceId: string,
    state: Record<string, unknown>
  ): Promise<void> {
    const response = await this.put(
      `/sdk/source/${sourceId}/connector-state`,
      state
    );
    if (!response.ok) {
      const text = await response.text();
      throw new SdkClientError(
        `Failed to update connector state: ${response.status} - ${text}`,
        response.status
      );
    }
  }

  async heartbeat(syncRunId: string): Promise<void> {
    const response = await this.post(`/sdk/sync/${syncRunId}/heartbeat`);
    if (!response.ok) {
      const text = await response.text();
      throw new SdkClientError(
        `Failed to heartbeat: ${response.status} - ${text}`,
        response.status
      );
    }
  }

  /**
   * One page of the ids Omni holds for the sync's source, after the id `after`.
   * Leaves out documents indexed since the sync started.
   * Null if this Omni version doesn't know the call.
   */
  async listDocuments(syncRunId: string, after: string | null): Promise<DocumentIdsPage | null> {
    const query = after === null ? '' : `?${new URLSearchParams({ after })}`;
    const response = await this.get(`/sdk/sync/${syncRunId}/documents${query}`);
    if (!response.ok) {
      const text = await response.text();
      // The connector manager's own 404, such as for an unknown sync, has a message.
      if (response.status === 404 && text === '') return null;
      throw new SdkClientError(
        `Failed to list documents: ${response.status} - ${text}`,
        response.status
      );
    }
    return DocumentIdsPageSchema.parse(await response.json());
  }

  /** Report documents of the source that the sync didn't see. */
  async addUnseenDocuments(syncRunId: string, documentIds: string[]): Promise<void> {
    const response = await this.post(`/sdk/sync/${syncRunId}/unseen`, {
      document_ids: documentIds,
    });
    if (!response.ok) {
      const text = await response.text();
      throw new SdkClientError(
        `Failed to report unseen documents: ${response.status} - ${text}`,
        response.status
      );
    }
  }

  /** Ask whether the reported documents can be removed. */
  async decideUnseenDocuments(
    syncRunId: string,
    seen: number,
    unseen: number
  ): Promise<UnseenDecisionResponse> {
    const response = await this.post(`/sdk/sync/${syncRunId}/unseen/decide`, { seen, unseen });
    if (!response.ok) {
      const text = await response.text();
      throw new SdkClientError(
        `Failed to decide about unseen documents: ${response.status} - ${text}`,
        response.status
      );
    }
    return UnseenDecisionResponseSchema.parse(await response.json());
  }

  /** Remove the next page of documents that the decision cleared. */
  async removeUnseenDocuments(syncRunId: string): Promise<DocumentIdsPage> {
    const response = await this.post(`/sdk/sync/${syncRunId}/unseen/remove`);
    if (!response.ok) {
      const text = await response.text();
      throw new SdkClientError(
        `Failed to remove unseen documents: ${response.status} - ${text}`,
        response.status
      );
    }
    return DocumentIdsPageSchema.parse(await response.json());
  }

  async incrementScanned(syncRunId: string): Promise<void> {
    const response = await this.post(`/sdk/sync/${syncRunId}/scanned`, {
      count: 1,
    });
    if (!response.ok) {
      const text = await response.text();
      throw new SdkClientError(
        `Failed to increment scanned: ${response.status} - ${text}`,
        response.status
      );
    }
  }

  async incrementUpdated(syncRunId: string, count: number): Promise<void> {
    const response = await this.post(`/sdk/sync/${syncRunId}/updated`, { count });
    if (!response.ok) {
      const text = await response.text();
      throw new SdkClientError(
        `Failed to increment updated: ${response.status} - ${text}`,
        response.status
      );
    }
  }

  async complete(syncRunId: string): Promise<void> {
    const response = await this.post(`/sdk/sync/${syncRunId}/complete`);
    if (!response.ok) {
      const text = await response.text();
      throw new SdkClientError(
        `Failed to complete: ${response.status} - ${text}`,
        response.status
      );
    }
  }

  async fail(syncRunId: string, error: string): Promise<void> {
    const response = await this.post(`/sdk/sync/${syncRunId}/fail`, { error });
    if (!response.ok) {
      const text = await response.text();
      throw new SdkClientError(
        `Failed to mark as failed: ${response.status} - ${text}`,
        response.status
      );
    }
  }

  async register(manifest: ConnectorManifest): Promise<void> {
    const response = await this.post('/sdk/register', manifest);
    if (!response.ok) {
      const text = await response.text();
      throw new SdkClientError(
        `Failed to register: ${response.status} - ${text}`,
        response.status
      );
    }
  }

  async fetchSourceConfig(sourceId: string): Promise<SdkSourceSyncData> {
    const response = await this.get(`/sdk/source/${sourceId}/sync-config`);
    if (!response.ok) {
      const text = await response.text();
      throw new SdkClientError(
        `Failed to fetch source config: ${response.status} - ${text}`,
        response.status
      );
    }
    const raw = (await response.json()) as unknown;
    return SdkSourceSyncDataSchema.parse(raw);
  }

  /// Fetch the admin-managed connector config for a provider (stored in the
  /// `connector_configs` table). Returns an empty object when the provider
  /// has no config row yet — that's a valid "not configured" state, not an
  /// error.
  async getConnectorConfig(provider: string): Promise<Record<string, unknown>> {
    const response = await this.get(`/sdk/connector-configs/${provider}`);
    if (!response.ok) {
      if (response.status === 404) return {};
      const text = await response.text();
      throw new SdkClientError(
        `Failed to fetch connector config: ${response.status} - ${text}`,
        response.status
      );
    }
    const raw = (await response.json()) as unknown;
    if (typeof raw !== 'object' || raw === null || Array.isArray(raw)) {
      throw new SdkClientError(`Invalid connector config response for provider: ${provider}`);
    }
    return raw as Record<string, unknown>;
  }

  async getUserEmailForSource(sourceId: string): Promise<string> {
    const response = await this.get(`/sdk/source/${sourceId}/user-email`);
    if (!response.ok) {
      const text = await response.text();
      throw new SdkClientError(
        `Failed to get user email for source: ${response.status} - ${text}`,
        response.status
      );
    }
    const result = (await response.json()) as { email?: unknown };
    if (typeof result.email !== 'string' || result.email.length === 0) {
      throw new SdkClientError('Failed to get user email for source: invalid response');
    }
    return result.email;
  }

  private async get(path: string): Promise<Response> {
    const url = `${this.baseUrl}${path}`;
    return fetch(url, {
      method: 'GET',
      headers: this.callerHeaders,
      signal: AbortSignal.timeout(this.timeout),
    });
  }

  private async put(path: string, body?: unknown): Promise<Response> {
    const url = `${this.baseUrl}${path}`;
    const options: RequestInit = {
      method: 'PUT',
      headers: {
        ...this.callerHeaders,
        'Content-Type': 'application/json',
      },
      signal: AbortSignal.timeout(this.timeout),
    };
    if (body !== undefined) {
      options.body = JSON.stringify(body);
    }
    return fetch(url, options);
  }

  private async post(path: string, body?: unknown): Promise<Response> {
    const url = `${this.baseUrl}${path}`;
    const options: RequestInit = {
      method: 'POST',
      headers: {
        ...this.callerHeaders,
        'Content-Type': 'application/json',
      },
      signal: AbortSignal.timeout(this.timeout),
    };
    if (body !== undefined) {
      options.body = JSON.stringify(body);
    }
    return fetch(url, options);
  }
}
