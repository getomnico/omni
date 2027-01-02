# Paperless-ngx Connector for Omni

Syncs documents from a [paperless-ngx](https://docs.paperless-ngx.com/) instance into Omni via its REST API. **Read-only** — the connector never modifies data in paperless-ngx.

## What Gets Synced

Each paperless-ngx document is ingested with:

- **OCR content** — full text extracted by paperless-ngx
- **Classification** — correspondent, document type, and tags
- **Storage path** and **archive serial number** (ASN)
- **Custom fields** — resolved to human-readable field names
- **Notes** — user annotations with author and timestamp
- **Dates** — created, added, and modified timestamps

## Search

Use `in:paperless doctype:Invoice` to filter by the document type assigned in Paperless. Omni's `type:` operator filters by content type across connectors.

## Sync Modes

| Mode | Behaviour |
|------|-----------|
| **Full** | Fetches all documents from the instance |
| **Incremental** | Fetches documents modified since the last sync, and those whose permissions changed |

Incremental state is checkpointed periodically so large syncs can resume.

Every sync also reads the users and the permissions of all documents, and removes documents that are gone.

## Permissions

A document can be found in Omni by the people who can open it in paperless-ngx:

- its owner, and the users and groups it's shared with
- superusers
- every paperless-ngx user, if it has no owner

People are matched by the email address on their paperless-ngx account. Accounts without one, inactive accounts and accounts without the permission to view documents are left out.

## Configuration

Configured through the Omni settings page when adding a paperless-ngx source.

| Field | Description |
|-------|-------------|
| **Base URL** | URL of your paperless-ngx instance (e.g. `https://paperless.example.com`) |
| **API Key** | Paperless-ngx API token ([how to create one](https://docs.paperless-ngx.com/api/#authorization)) |

The API token must have read access to documents, tags, correspondents, document types, storage paths, custom fields, and users. Documents that its user can't open aren't synced.
