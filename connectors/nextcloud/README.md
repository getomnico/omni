# Nextcloud Connector

Syncs files and documents from a Nextcloud instance into Omni via WebDAV.

Enabled with the `nextcloud` Docker Compose profile. Configuration is managed through the Omni admin UI at `/admin/settings/integrations`.

## Features

- Full and incremental sync with ETag-based change detection
- Removes documents whose files are gone. If many are gone at once, or all of them, a second sync that starts at least 30 minutes later confirms it first
- Permissions follow Nextcloud sharing (see below)
- Adaptive listing: tries `Depth: infinity` first, falls back to breadth-first `Depth: 1` traversal
- Extension allow/deny lists and max file size filtering

## Authentication

Requires a Nextcloud **username** and **App Password** (Settings → Security → Devices & sessions). Use a separate account for Omni. The connector only reads, but Nextcloud has no read-only password.

## Permissions

A file can be found by the account Omni signs in with, its owner, and the users and groups it or a folder above it is shared with. People are matched by the email address on their Nextcloud account, read from the system address book.

- Share the folders to index with Omni's account and let it reshare them. Without that it can't see who else they are shared with, and only the owner and Omni's account find the files.
- Only administrators and a group's own members and administrators can list its members. A group Omni can't list grants no access.
- Public links, mail shares, federated shares, Team and Talk shares grant no access.
- Sharing changes are picked up by the next sync.

## Source Configuration

| Field | Default | Description |
|---|---|---|
| `server_url` | *required* | Nextcloud server URL |
| `base_path` | `"/"` | Subdirectory to sync |
| `extension_allowlist` | `[]` (all) | Only sync these extensions |
| `extension_denylist` | `[]` | Skip these extensions |
| `max_file_size` | `0` (unlimited) | Max file size in bytes |
| `sync_enabled` | `true` | Enable periodic sync |

## Environment Variables

| Variable | Default | Description |
|---|---|---|
| `NEXTCLOUD_CONNECTOR_PORT` | `4014` | Port exposed by the connector |
| `RUST_LOG` | — | Log level (e.g. `debug`, `info`) |
