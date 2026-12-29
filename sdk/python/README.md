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
