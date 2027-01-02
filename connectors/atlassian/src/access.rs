use anyhow::Result;
use omni_connector_sdk::DocumentPermissions;
use serde::Serialize;
use sha2::{Digest, Sha256};
use std::collections::BTreeSet;

use crate::auth::AtlassianCredentials;
use crate::user_resolver::UserResolver;

/// People an Atlassian permission rule lets in, by accountId and groupId.
#[derive(Debug, Clone, Default, PartialEq, Eq, Serialize)]
pub struct Principals {
    /// Anonymous access: everyone, signed in to Atlassian or not.
    pub anyone: bool,
    pub users: BTreeSet<String>,
    pub groups: BTreeSet<String>,
}

impl Principals {
    pub fn is_empty(&self) -> bool {
        !self.anyone && self.users.is_empty() && self.groups.is_empty()
    }

    pub fn extend(&mut self, other: Principals) {
        self.anyone |= other.anyone;
        self.users.extend(other.users);
        self.groups.extend(other.groups);
    }

    pub async fn to_permissions(
        &self,
        creds: &AtlassianCredentials,
        resolver: &UserResolver,
        source_id: &str,
    ) -> Result<DocumentPermissions> {
        Ok(DocumentPermissions {
            public: self.anyone,
            users: resolver.emails(creds, &self.users).await?,
            groups: self
                .groups
                .iter()
                .map(|id| atlassian_group_name(source_id, id))
                .collect(),
        })
    }
}

/// Groups match by name across sources, and each source updates only its own
/// copy of the members. So a Jira and a Confluence source of one site need
/// separate names for the same group.
pub fn atlassian_group_name(source_id: &str, group_id: &str) -> String {
    format!("atlassian-group:{}:{}", source_id, group_id)
}

/// The accounts behind a set of principals, or everyone.
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum Accounts {
    Everyone,
    Only(BTreeSet<String>),
}

impl Accounts {
    pub fn intersect(self, other: Accounts) -> Accounts {
        match (self, other) {
            (Self::Everyone, other) => other,
            (this, Self::Everyone) => this,
            (Self::Only(a), Self::Only(b)) => Self::Only(a.intersection(&b).cloned().collect()),
        }
    }
}

/// Atlassian lets someone open a restricted item when they pass several rules
/// at once, but a document lists people of whom any one is enough. Such a
/// document is given to a group that holds the people who pass all the rules.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct ViewerGroup {
    pub name: String,
    pub display_name: String,
    pub member_emails: Vec<String>,
}

pub fn group_permissions(name: String) -> DocumentPermissions {
    DocumentPermissions {
        public: false,
        users: vec![],
        groups: vec![name],
    }
}

pub fn fingerprint<T: Serialize>(value: &T) -> Result<String> {
    let digest = Sha256::digest(serde_json::to_vec(value)?);
    Ok(digest[..8].iter().map(|b| format!("{:02x}", b)).collect())
}
