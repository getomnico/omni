# @getomnico/connector

TypeScript SDK for building Omni connectors.

## Installation

```bash
npm install @getomnico/connector
```

## Quick Start

```typescript
import {
  Connector,
  SyncContext,
  type Document,
} from '@getomnico/connector';

class MyConnector extends Connector {
  name = 'my-connector';
  version = '1.0.0';
  syncModes = ['full', 'incremental'];

  async sync(
    sourceConfig: Record<string, unknown>,
    credentials: Record<string, unknown>,
    state: Record<string, unknown> | null,
    ctx: SyncContext
  ): Promise<void> {
    const cursor = state?.cursor as string | undefined;

    for (const item of await fetchItems(credentials, cursor)) {
      if (ctx.isCancelled()) {
        await ctx.fail('Cancelled by user');
        return;
      }

      const contentId = await ctx.contentStorage.save(item.content);

      await ctx.emit({
        external_id: item.id,
        title: item.title,
        content_id: contentId,
        metadata: { url: item.url },
      });

      await ctx.incrementScanned();
    }

    await ctx.complete({ cursor: latestCursor });
  }
}

new MyConnector().serve({ port: 8000 });
```

## Environment Variables

- `CONNECTOR_MANAGER_URL` - Required. URL of the connector-manager service
- `CONNECTOR_SECRET` - Required. Proves to the connector manager which connector is calling. See below.
- `PORT` - HTTP server port (default: 8000)

### Getting a connector secret

Omni creates the secrets for its own connectors. For a connector you build, get one with this command. Replace `acme` with your connector's `name`, which can have letters, digits, `_` and `-`:

```bash
docker exec omni-connector-manager omni-connector-manager connector-secret acme
```

Set the value it prints as `CONNECTOR_SECRET` on your connector's container. The secret works only for that name. It gives your connector access to its own sources, and to their logins while a sync is running.

## API Reference

### Connector

Abstract base class for building connectors.

```typescript
abstract class Connector {
  abstract name: string;
  abstract version: string;
  syncModes: string[] = ['full'];
  actions: ActionDefinition[] = [];

  abstract sync(
    sourceConfig: Record<string, unknown>,
    credentials: Record<string, unknown>,
    state: Record<string, unknown> | null,
    ctx: SyncContext
  ): Promise<void>;

  cancel(syncRunId: string): boolean;
  executeAction(action: string, params: Record<string, unknown>, credentials: Record<string, unknown>): Promise<ActionResponse>;
  serve(options?: { port?: number; host?: string }): void;
}
```

### SyncContext

Context object passed to the `sync` method.

```typescript
class SyncContext {
  syncRunId: string;
  sourceId: string;
  state: Record<string, unknown>;
  contentStorage: ContentStorage;
  documentsEmitted: number;
  documentsScanned: number;

  emit(doc: Document): Promise<void>;
  emitUpdated(doc: Document): Promise<void>;
  emitDeleted(externalId: string): Promise<void>;
  markSeen(externalIds: Iterable<string>): void;
  removeUnseen(): Promise<UnseenRemoval>;
  emitError(externalId: string, error: string): void;
  incrementScanned(): Promise<void>;
  saveState(state: Record<string, unknown>): Promise<void>;
  complete(newState?: Record<string, unknown>): Promise<void>;
  fail(error: string): Promise<void>;
  isCancelled(): boolean;
}
```

### Remove documents that are gone

If the app tells you that an item was deleted, emit that, and it is removed at once. If it can't, call `removeUnseen()` at the end of a sync that listed everything. Omni then removes the source's documents that the sync didn't see.

```typescript
const versions: Record<string, string> = {}; // only of items that are in the app now
for (const item of await api.listEverything()) {
  if (item.version === knownVersions[item.id]) {
    ctx.markSeen([item.id]); // unchanged, so not emitted
  } else {
    await ctx.emit(toDocument(item));
  }
  versions[item.id] = item.version;
}

await ctx.removeUnseen();
await ctx.complete({ versions });
```

Call it only if all of these are true:

- The sync listed every item that the source covers. A sync that asked only for changes did not.
- No listing failed or was cut short. If one did, fail the sync or skip the call. A refused sign-in or an expired token is a failure, not an empty listing.
- Every item in the app was emitted or marked as seen. Also mark unchanged items and items you couldn't read.

Forget every item that the sync didn't list, as the example does, also if its document stays for now. Otherwise the item looks unchanged when it comes back, and its document isn't sent again. Removals count even if the sync fails later, but its checkpoint doesn't. So before the call, note the items that are gone in the connector state, and send them again if the sync didn't finish.

Some documents stay for now. `complete` in the result is false then.

- Nothing is removed in a resumed, cancelled or realtime sync.
- If more than 50 documents and more than 20% of the source are missing, or if the sync saw nothing at all, they stay. The next complete sync that starts at least 30 minutes later removes those that are still missing. If such an item comes back but its permissions can't be read, emit `document_deleted` for it.
- A document that a live update just sent stays too. `complete` doesn't count it, so don't delete what is left yourself if your connector also gets live updates.

On an Omni version that is too old for this, the call logs a warning and removes nothing.

### ContentStorage

Helper for storing document content.

```typescript
class ContentStorage {
  save(content: string, contentType?: string): Promise<string>;
  extractAndStoreContent(data: Buffer | Uint8Array, mimeType: string, filename?: string): Promise<string>;
  extractText(data: Buffer | Uint8Array, mimeType: string, filename?: string): Promise<string>;
  saveBinary(content: Buffer, contentType?: string): Promise<string>;
}
```

### Document

Document model for emitting to Omni.

```typescript
interface Document {
  external_id: string;
  title: string;
  content_id: string;
  metadata?: DocumentMetadata;
  permissions?: DocumentPermissions;
  attributes?: Record<string, unknown>;
}

interface DocumentMetadata {
  title?: string;
  author?: string;
  created_at?: string;
  updated_at?: string;
  mime_type?: string;
  size?: string;
  url?: string;
  path?: string;
  extra?: Record<string, unknown>;
}

interface DocumentPermissions {
  public?: boolean;
  users?: string[];
  groups?: string[];
}
```

## HTTP Endpoints

The connector server exposes these endpoints:

- `GET /health` - Health check
- `GET /manifest` - Returns connector manifest
- `POST /sync` - Triggers a sync operation
- `POST /cancel` - Cancels a running sync
- `POST /action` - Executes a connector action

## Examples

See the [examples](./examples) directory for complete examples:

- [RSS Connector](./examples/rss-connector.ts) - Syncs articles from RSS feeds

## Development

```bash
# Install dependencies
npm install

# Build
npm run build

# Run tests
npm test
```

## License

MIT
