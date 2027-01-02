# HubSpot Connector for Omni

A connector that syncs HubSpot CRM data into Omni.

## Supported Objects

### CRM Core
- Contacts
- Companies
- Deals
- Tickets

### CRM Activities
- Calls
- Emails
- Meetings
- Notes
- Tasks

## Configuration

### Service key

Omni syncs with a [service key](https://developers.hubspot.com/docs/apps/developer-platform/build-apps/authentication/account-service-keys). In HubSpot, open Development, then Keys, then Service keys, and create a key with these read-only scopes:

- `crm.objects.contacts.read` (contacts, calls, meetings, notes, tasks)
- `crm.objects.companies.read`
- `crm.objects.deals.read`
- `crm.objects.tickets.read`
- `sales-email-read` (emails)
- `crm.objects.owners.read`, `crm.objects.users.read` and `settings.users.read` (permissions)

Paste the key when you add the source. It is only used to sync.

### HubSpot tools in chat

To let people work with HubSpot from chat, Omni uses [HubSpot's MCP server](https://developers.hubspot.com/docs/apps/developer-platform/build-apps/integrate-with-the-remote-hubspot-mcp-server). Each person signs in to HubSpot and acts with their own access.

1. In HubSpot, open Development, then MCP Connectors, and create an MCP connector. Set its redirect URL to `<your Omni address>/api/oauth/callback`.
2. In Omni, add the client ID and secret for HubSpot under Settings, Integrations, OAuth apps.
3. Open the HubSpot source and select **Sign in to HubSpot**. The tools appear in chat after the first person signs in.

## Syncing

After the first full sync, Omni reads only the records that changed, and removes the ones deleted in HubSpot. HubSpot can't list deleted meetings, so those stay in Omni. If a record owner is added, removed or changes their email, the next sync reads everything again.

## Search filters

`owner:`, `stage:`, `priority:` and `status:` (tasks).

## Permissions

A record can be found in Omni by its owner and by the account's super admins. Records without an owner can be found by super admins only.

HubSpot can also let people view all records, or those of their team, but its API doesn't return these settings.

## Usage

```bash
export CONNECTOR_MANAGER_URL=http://localhost:8080
export CONNECTOR_SECRET="$(docker exec omni-connector-manager omni-connector-manager connector-secret hubspot)"
python main.py
```

## Development

```bash
# Install dependencies
uv sync --all-extras

# Run tests
uv run pytest -v

# Type check
uv run mypy hubspot_connector/

# Lint
uv run ruff check hubspot_connector/
```
