# ClickUp Connector for Omni

Syncs tasks and docs from ClickUp into Omni. **Sync is read-only**: the connector never changes data in ClickUp.

## What gets synced

- **Tasks**, including closed tasks and subtasks, with their description, custom fields and up to 50 comments
- **Docs**, with all their pages. Docs can be left out at setup.

You can limit a source to selected spaces on its settings page. Archived tasks and docs aren't synced.

## Sync modes

A full sync reads everything. An incremental sync reads what changed since the last one, and reads all tasks and docs again once a day. A sync that stops resumes where it left off.

ClickUp doesn't report some changes: a deleted task, a task made private and an edited doc page. Omni picks these up within a day, or on the next full sync.

## Permissions

A task can be found by the people who can open its list in ClickUp. A private task can be found by the people who can open the task. Every sync updates who that is. A task shared with one person who can't open its list, without being private, is found only by those who can open the list.

ClickUp's API doesn't say who a doc is shared with. A doc can be found by the owner of the API token, and by its creator if the creator can still open the place it's in.

People are matched by the email address on their ClickUp account.

## Setup

1. In ClickUp, go to **Settings**, then **Apps**, and copy your personal API token.
2. In Omni, go to **Settings**, then **Integrations**, add ClickUp and paste the token.

ClickUp has no read-only tokens: a token can do everything its user can. For the least access, use a separate ClickUp user with view-only access to the spaces Omni should sync. Tasks and docs that this user can't open aren't synced.

## Actions

Each person signs in to ClickUp themselves to use its tools, through ClickUp's official MCP server. The sync token is never used for changes.
