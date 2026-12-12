# GitHub connector

Syncs repositories (README and metadata), issues, pull requests (with comments) and
Discussions from github.com or GitHub Enterprise Server (GHES) into Omni. Chat can also
read and change GitHub through GitHub's official `github-mcp-server`.

## Setup

There are two ways to connect the source. The first is better if you want chat to make
changes as each person.

**Sign in with GitHub (OAuth)**

1. Register an OAuth app in GitHub (Settings → Developer settings → OAuth Apps). Use the
   callback URL shown under Admin → Settings → Integrations → OAuth app clients.
2. Enter its client ID and secret in that tab, under GitHub.
3. Under Integrations → GitHub → Connect, choose "Continue with GitHub".
4. Each person then connects their own account from their Integrations page, or from the
   connect card chat shows the first time it needs one.

**Personal access token**

1. Create a token with the `repo` and `read:org` scopes.
2. Under Integrations → GitHub → Connect, paste it.

Sync runs on the source's own credential. Chat never uses it. A person who has not
connected their account gets the connect card instead.

## What chat can do

The server starts with these toolsets only: `context`, `repos`, `git`, `issues`, `labels`,
`pull_requests`, `discussions`, `actions`, `users`. The connector then exposes a fixed
list of tools (`MCP_ALLOWED_TOOLS` in `github_connector/config.py`):

- **Read, no approval:** search, read issues, pull requests, files, commits, releases,
  discussions and workflow runs and logs.
- **Write, asks for approval first:** comment on issues and pull requests, create and
  update issues and sub-issues, create and update pull requests, review pull requests and
  comment on their lines, create branches, create or update files and push files.
- **Hidden:** deleting files, labels and discussion comments, triggering or cancelling
  workflows, merging, creating or forking repositories, and everything outside the toolsets
  above.

Every write runs as the signed-in person, so GitHub shows their name and applies their
permissions. A source set to read-only refuses all writes.

With OAuth, the token needs the `repo` scope. GitHub OAuth apps cannot limit a token to
chosen repositories, so use the source's repository scope below to narrow what chat can reach.

### Limiting chat to some repositories

The `repos`, `orgs` and `users` lists decide what sync indexes. Chat tools follow the same
lists. Set them on the source's page under Admin → Settings → Integrations.

- A call on a repository outside the lists is refused with a message that names it.
- Everything under a listed org or user is in scope, as it is for sync.
- With only `repos` set, a call that names an owner but no repository is refused.
- Search tools must name where to look. Add `repo:owner/name`, `org:name` or `user:name`
  to the query. A search with none is refused.
- With all three lists empty, nothing is limited beyond what the token can reach.

## Source configuration

| Field                | Description                                                             |
| -------------------- | ----------------------------------------------------------------------- |
| `api_url`            | GHES API URL. Blank or `https://api.github.com` means github.com.       |
| `api_version`        | Optional REST API version (`YYYY-MM-DD`) override. Only used with `api_url`. |
| `include_discussions`| Index Discussions (default `true`).                                     |
| `include_forks`      | Include forked repositories (default `false`).                          |
| `repos` / `orgs` / `users` | Restrict the sync to these `owner/name` repos, organizations or users. |
| `read_only`          | Disable write actions (default `false`).                                |

## GitHub Enterprise Server

- **API URL**: `https://<host>`, `https://<host>/` and `https://<host>/api/v3` are all
  accepted and stored as `https://<host>/api/v3`.
- **Token**: create it at `https://<host>/settings/tokens` with `repo` and `read:org`.
- **REST API version**: on github.com the connector uses githubkit's latest version.
  With an API URL it sends `2022-11-28`, the version every supported GHES release
  accepts. GHES 3.21+ can opt into `2026-03-10` via `api_version`.
- **Discussions** use GraphQL at `https://<host>/api/graphql` (GHES 3.6+). If the server
  rejects the query, the connector logs a warning and skips discussions.
- **GitHub Enterprise Cloud with data residency** (`*.ghe.com`): enter
  `https://api.<subdomain>.ghe.com`; it is kept as typed. AI actions are not supported
  for GHE.com yet.
- **AI actions** start `github-mcp-server` with `GITHUB_HOST=https://<host>`; the tool
  catalog is discovered during sync with the same host.
- **Limitation**: per-user OAuth (the OAuth Apps tab) targets github.com only, because the
  connector manifest cannot declare per-source OAuth endpoints. GHES sources use the PAT.

## Development

```bash
uv sync
uv run pytest tests/test_ghes.py   # unit tests, no Docker
uv run pytest                      # full suite, integration tests need Docker
```
