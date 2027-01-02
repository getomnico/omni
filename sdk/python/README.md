# Omni Connector SDK for Python

Python SDK for building custom connectors for [Omni](https://github.com/getomnico/omni), an open-source enterprise search platform.

## Installation

```bash
pip install omni-connector
```

## Quick Start

Create a custom connector by inheriting from the `Connector` base class:

```python
from omni_connector import (
    Connector,
    Document,
    DocumentMetadata,
    DocumentPermissions,
    SyncContext,
)

class MyConnector(Connector):
    @property
    def name(self) -> str:
        return "my-connector"

    @property
    def version(self) -> str:
        return "1.0.0"

    @property
    def sync_modes(self) -> list[str]:
        return ["full", "incremental"]

    async def sync(
        self,
        source_config: dict,
        credentials: dict,
        checkpoint: dict | None,
        ctx: SyncContext,
    ) -> None:
        cursor = checkpoint.get("cursor") if checkpoint else None

        async for item in fetch_items(credentials, cursor):
            if ctx.is_cancelled():
                await ctx.fail("Cancelled by user")
                return

            # Store content
            content_id = await ctx.content_storage.save(item["content"])

            # Emit document
            await ctx.emit(Document(
                external_id=item["id"],
                title=item["title"],
                content_id=content_id,
                metadata=DocumentMetadata(url=item["url"]),
                permissions=DocumentPermissions(public=True),
            ))

            await ctx.increment_scanned()
            cursor = item["cursor"]

        await ctx.complete(checkpoint={"cursor": cursor})

if __name__ == "__main__":
    MyConnector().serve(port=8000)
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

## SyncContext API

The `SyncContext` object is passed to your `sync()` method and provides:

- `ctx.emit(doc)` - Emit a new document
- `ctx.emit_updated(doc)` - Emit a document update
- `ctx.emit_deleted(external_id)` - Mark a document as deleted
- `ctx.mark_seen(external_ids)` - Note documents that are in the app but that this sync doesn't emit
- `ctx.remove_unseen()` - Remove documents that are no longer in the app, see below
- `ctx.increment_scanned()` - Increment the scanned counter
- `ctx.checkpoint` - Current sync checkpoint for resumability
- `ctx.connector_state` - Durable source-level metadata outside the checkpoint
- `ctx.save_checkpoint(checkpoint)` - Persist a resumability checkpoint
- `ctx.save_connector_state(connector_state)` - Persist non-checkpoint source metadata
- `ctx.complete(checkpoint)` - Mark sync as completed, optionally saving a final checkpoint
- `ctx.fail(error)` - Mark sync as failed
- `ctx.is_cancelled()` - Check if sync was cancelled
- `ctx.content_storage.save(content)` - Store content and get content_id
- `ctx.content_storage.extract_and_store_content(data, mime_type, filename)` - Extract text from binary files (PDF, DOCX, etc.) and store, returns content_id
- `ctx.content_storage.extract_text(data, mime_type, filename)` - Extract text from binary files without storing, returns text

### Remove documents that are gone

If the app tells you that an item was deleted, emit that, and it is removed at once. If it can't, call `remove_unseen()` at the end of a sync that listed everything. Omni then removes the source's documents that the sync didn't see.

```python
versions = {}  # only of items that are in the app now
for item in await api.list_everything():
    if item.version == known_versions.get(item.id):
        ctx.mark_seen([item.id])  # unchanged, so not emitted
    else:
        await ctx.emit(to_document(item))
    versions[item.id] = item.version

await ctx.remove_unseen()
await ctx.complete({"versions": versions})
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

## Connector Protocol (HTTP)

The SDK automatically exposes these HTTP endpoints:

- `GET /health` - Health check
- `GET /manifest` - Connector capabilities
- `POST /sync` - Trigger a sync
- `POST /cancel` - Cancel a running sync
- `POST /action` - Execute an action

## Examples

See the `examples/` directory for complete examples:

- `rss_connector.py` - RSS feed connector

## Development

```bash
# Install with dev dependencies
pip install -e ".[dev]"

# Run tests
pytest

# Type check
mypy omni_connector

# Lint
ruff check omni_connector
```

## License

MIT
