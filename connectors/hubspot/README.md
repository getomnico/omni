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

### Credentials

The connector requires a HubSpot access token (OAuth or Private App):

```json
{
  "access_token": "pat-na1-xxxx-xxxx-xxxx"
}
```

### Source Config (Optional)

```json
{
  "portal_id": "12345678"
}
```

## Required OAuth Scopes

- `crm.objects.contacts.read` (contacts + engagements: calls, emails, meetings, notes, tasks)
- `crm.objects.companies.read`
- `crm.objects.deals.read`
- `tickets`
- `crm.objects.owners.read` and `crm.objects.users.read` (permissions)

## Permissions

A record can be found in Omni by its owner and by the account's super admins. Records without an owner can be found by super admins only.

HubSpot can also let people view all records, or those of their team, but its API doesn't return these settings. If everyone in the account can view all records, turn that on in the source's settings in Omni (`users_view_all_records`). Every active HubSpot user can then find every record.

## Usage

```bash
export CONNECTOR_MANAGER_URL=http://localhost:8080
export CONNECTOR_SECRET="$(docker exec omni-connector-manager omni-connector-manager connector-secret hubspot)"
python main.py
```

## Development

```bash
# Install dependencies
pip install -e ".[dev]"

# Run tests
pytest tests/ -v

# Type check
mypy hubspot_connector/

# Lint
ruff check hubspot_connector/
```
