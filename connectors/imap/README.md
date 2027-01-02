# IMAP Connector for Omni

Indexes the mail of one mailbox over IMAP with TLS. **Read-only**: folders are opened with `EXAMINE` and messages fetched with `BODY.PEEK`, so syncing never marks mail as read or changes it.

## What Gets Synced

- One document for each email thread in each folder, with the subject, sender, recipients, dates, flags and body
- Text from attachments
- Every folder except those you exclude. Excluding a folder also excludes the folders inside it. The usual English names of the Trash and Spam folders are excluded by default. Add others, such as `[Gmail]/Bin`, to the list.

## Search

`from:`, `folder:` and `subject:` filter by sender, folder and subject.

## Sync Modes

| Mode | Behaviour |
|------|-----------|
| **Full** | Fetches every message again |
| **Incremental** | Fetches new messages and updates changed flags |

Both remove mail that was deleted or marked for deletion, and mail in folders that were deleted, renamed or excluded. A moved message is removed from its old folder and added to the new one. A checkpoint is saved during a sync, so a run that continues after a restart doesn't start over.

## Permissions

Only the Omni user who added the source can find its mail, whoever else the messages were sent to. To give people search over their own mail, today an admin adds a source for each of them, and only that admin can find it.

## Configuration

Add the source from the integrations page in Omni's admin settings.

| Field | Description |
|-------|-------------|
| **IMAP server**, **Port** | The server's host name and TLS port, usually 993. The certificate has to be one the connector trusts. |
| **Username**, **Password** | The mailbox's sign-in. Use an app password where the provider offers one. |
| **Only sync these folders** | Optional. Blank means all folders. |
| **Never sync these folders** | Folder names as your mail client shows them |
| **Skip messages larger than** | Optional size limit |

IMAP has no read-only passwords, so the stored one can do whatever the account can. Omni only reads with it.

Microsoft 365 and Outlook.com don't accept a password over IMAP. Use the Microsoft 365 connector for them.

There is no official MCP server for IMAP, and the connector has no agent tools. Agents use search and read the indexed threads.
