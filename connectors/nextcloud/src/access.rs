//! Who can open a file: its owner, the sync account that listed it, and the people and
//! groups it or a folder above it is shared with. Link, mail, federated, Team and Talk
//! shares name nobody Omni can identify, so they grant nothing.

use std::collections::{BTreeSet, HashMap};

use anyhow::Result;
use omni_connector_sdk::{ConnectorEvent, DocumentPermissions, SyncContext};
use tracing::warn;

use crate::client::{NextcloudClient, OcsError, Share};
use crate::models::DavEntry;

const SHARE_TYPE_USER: u32 = 0;
const SHARE_TYPE_GROUP: u32 = 1;
const PERMISSION_READ: u32 = 1;

/// Resolves access for the files of one sync run.
pub struct AccessResolver<'a> {
    client: &'a NextcloudClient,
    ctx: &'a SyncContext,
    server_url: &'a str,
    username: &'a str,
    /// User id to email address, for the users that have one.
    emails: HashMap<String, String>,
    /// Shares of a folder and of everything above it. `None` marks one that could not
    /// be read in this run.
    folders: HashMap<String, Option<Vec<Share>>>,
    /// Shares of the entries inside a folder, by folder.
    entries: HashMap<String, Option<Vec<Share>>>,
    sent_groups: BTreeSet<String>,
    failed_groups: BTreeSet<String>,
}

impl<'a> AccessResolver<'a> {
    pub async fn new(
        client: &'a NextcloudClient,
        ctx: &'a SyncContext,
        server_url: &'a str,
        username: &'a str,
    ) -> Result<Self> {
        let emails = client.user_emails(server_url).await?;
        Ok(Self {
            client,
            ctx,
            server_url,
            username,
            emails,
            folders: HashMap::new(),
            entries: HashMap::new(),
            sent_groups: BTreeSet::new(),
            failed_groups: BTreeSet::new(),
        })
    }

    /// `None` when the access of the file can't be read for now. The caller then leaves
    /// the file as it is and tries again in the next sync.
    pub async fn permissions(&mut self, entry: &DavEntry) -> Option<DocumentPermissions> {
        let path = entry.relative_path(self.username);
        let folder = match path.rsplit_once('/') {
            Some(("", _)) | None => "/".to_string(),
            Some((folder, _)) => folder.to_string(),
        };
        // Without the share permission ("R") the account can't see who else has the file:
        // Nextcloud lists only the account's own shares and fails to name those above.
        let may_see_shares = entry
            .permissions
            .as_deref()
            .is_none_or(|permissions| permissions.contains('R'));
        let shares = if may_see_shares {
            self.shares_of(entry, &path).await?
        } else {
            warn!(
                "The sync account may not reshare '{}', so sharing adds nobody",
                path
            );
            Vec::new()
        };

        let mut users = BTreeSet::new();
        let mut groups = BTreeSet::new();
        users.extend(self.email(self.username));
        users.extend(entry.owner_id.as_deref().and_then(|id| self.email(id)));
        for share in shares {
            if share.permissions & PERMISSION_READ == 0 {
                continue;
            }
            let Some(share_with) = share.share_with else {
                continue;
            };
            match share.share_type {
                SHARE_TYPE_USER => users.extend(self.email(&share_with)),
                SHARE_TYPE_GROUP => {
                    groups.insert(self.group(&share_with).await?);
                }
                _ => {}
            }
        }

        Some(DocumentPermissions {
            public: false,
            users: users.into_iter().collect(),
            groups: groups.into_iter().collect(),
        })
    }

    fn email(&self, user_id: &str) -> Option<String> {
        self.emails.get(user_id).cloned()
    }

    async fn shares_of(&mut self, entry: &DavEntry, path: &str) -> Option<Vec<Share>> {
        let folder = match path.rsplit_once('/') {
            Some(("", _)) | None => "/".to_string(),
            Some((folder, _)) => folder.to_string(),
        };
        let mut shares: Vec<Share> = self
            .entry_shares(&folder)
            .await?
            .into_iter()
            .filter(|share| share.path.as_deref() == Some(path))
            .collect();
        if entry.is_mount_root {
            // A file shared on its own keeps the access its owner gave it, wherever the
            // account has put it. The folder around it in the account adds nobody.
            let above = self.client.inherited_shares(self.server_url, path).await;
            shares.extend(visible_shares(path, above)?);
        } else {
            shares.extend(self.folder_shares(&folder).await?);
        }
        Some(shares)
    }

    async fn entry_shares(&mut self, folder: &str) -> Option<Vec<Share>> {
        if let Some(shares) = self.entries.get(folder) {
            return shares.clone();
        }
        let read = self.client.shares(self.server_url, folder, true).await;
        let shares = visible_shares(folder, read);
        self.entries.insert(folder.to_string(), shares.clone());
        shares
    }

    async fn folder_shares(&mut self, folder: &str) -> Option<Vec<Share>> {
        // The account's own root can't be shared.
        if folder == "/" {
            return Some(Vec::new());
        }
        if let Some(shares) = self.folders.get(folder) {
            return shares.clone();
        }
        let read = async {
            let mut shares = self.client.shares(self.server_url, folder, false).await?;
            shares.extend(
                self.client
                    .inherited_shares(self.server_url, folder)
                    .await?,
            );
            Ok(shares)
        }
        .await;
        let shares = visible_shares(folder, read);
        self.folders.insert(folder.to_string(), shares.clone());
        shares
    }

    /// Returns the group's name in Omni, and sends its members the first time. `None`
    /// when they can't be brought up to date: Omni would apply an older member list.
    async fn group(&mut self, group_id: &str) -> Option<String> {
        let name = format!("nextcloud-group:{}:{}", self.ctx.source_id(), group_id);
        if self.sent_groups.contains(&name) {
            return Some(name);
        }
        if self.failed_groups.contains(&name) {
            return None;
        }

        let members = match self.client.group_members(self.server_url, group_id).await {
            Ok(members) => members,
            // Only administrators and the group's own members and administrators may list
            // members. Nobody gets access through a group Omni isn't allowed to read.
            Err(e) if e.is_denied() => {
                warn!(
                    "The sync account may not list the members of group '{}', so the group \
                     grants no access",
                    group_id
                );
                Vec::new()
            }
            Err(e) => {
                warn!("Failed to list members of group '{}': {:#}", group_id, e);
                self.failed_groups.insert(name);
                return None;
            }
        };

        let event = ConnectorEvent::GroupMembershipSync {
            sync_run_id: self.ctx.sync_run_id().to_string(),
            source_id: self.ctx.source_id().to_string(),
            group_email: name.clone(),
            group_name: Some(group_id.to_string()),
            member_emails: members.iter().filter_map(|id| self.email(id)).collect(),
        };
        if let Err(e) = self.ctx.emit_event(event).await {
            warn!("Failed to send members of group '{}': {}", group_id, e);
            self.failed_groups.insert(name);
            return None;
        }
        self.sent_groups.insert(name.clone());
        Some(name)
    }
}

/// Nextcloud refuses the shares of an item the account may not reshare. That doesn't change
/// by retrying, so such shares count as none: only the owner and the account keep access.
fn visible_shares(path: &str, read: Result<Vec<Share>, OcsError>) -> Option<Vec<Share>> {
    match read {
        Ok(shares) => Some(shares),
        Err(e) if e.is_denied() => {
            warn!(
                "The sync account may not see who '{}' is shared with, so sharing adds nobody",
                path
            );
            Some(Vec::new())
        }
        Err(e) => {
            warn!("Failed to read the shares of '{}': {:#}", path, e);
            None
        }
    }
}
