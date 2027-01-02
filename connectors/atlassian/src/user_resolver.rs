use anyhow::{Context, Result, anyhow};
use dashmap::DashMap;
use std::collections::{BTreeSet, HashMap};
use std::sync::Arc;
use tokio::sync::OnceCell;
use tracing::{error, warn};

use crate::access::{Accounts, Principals};
use crate::auth::AtlassianCredentials;
use crate::client::{AtlassianApi, NotFound, Refused};
use crate::models::{
    AtlassianUserBulkItem, ConfluenceAccessClass, JiraApplicationRole, ReaderCount,
};

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum AtlassianProduct {
    Confluence,
    Jira,
}

/// None if Atlassian refuses the key. Then people who hide their email go
/// unmatched.
/// Any other error fails the sync: it may be over soon, and syncing without
/// the directory would take away access that people already have.
pub async fn read_user_directory(
    client: &dyn AtlassianApi,
    creds: &AtlassianCredentials,
) -> Result<Option<HashMap<String, String>>> {
    match client.get_org_user_directory(creds).await {
        Err(e) if e.is::<Refused>() || e.is::<NotFound>() => {
            warn!(
                "Atlassian refused to show the organization's directory, using the site's emails: {:#}",
                e
            );
            Ok(None)
        }
        result => result
            .map(Some)
            .context("Failed to read the Atlassian organization's directory"),
    }
}

/// Resolves Atlassian accounts to email addresses and groups to accounts. It
/// prefers the organization's directory, which has the emails that people hide
/// from the site, and asks the site for everyone who isn't in it.
///
/// One instance per sync, so everything is looked up at most once per sync.
pub struct UserResolver {
    client: Arc<dyn AtlassianApi>,
    product: AtlassianProduct,
    user_directory: HashMap<String, String>,
    /// None when the site doesn't return the account.
    site_users: DashMap<String, Option<AtlassianUserBulkItem>>,
    /// Whether each person who was looked up as a reader has a known email.
    readers: DashMap<String, bool>,
    /// None when the members couldn't be read.
    site_groups: DashMap<String, Option<Arc<BTreeSet<String>>>>,
    access_groups: DashMap<ConfluenceAccessClass, Vec<String>>,
    /// None when they couldn't be read.
    application_roles: OnceCell<Option<Arc<Vec<JiraApplicationRole>>>>,
    app_users: OnceCell<Option<Arc<BTreeSet<String>>>>,
}

impl UserResolver {
    pub fn new(
        client: Arc<dyn AtlassianApi>,
        product: AtlassianProduct,
        user_directory: HashMap<String, String>,
    ) -> Self {
        Self {
            client,
            product,
            user_directory,
            site_users: DashMap::new(),
            readers: DashMap::new(),
            site_groups: DashMap::new(),
            access_groups: DashMap::new(),
            application_roles: OnceCell::new(),
            app_users: OnceCell::new(),
        }
    }

    /// Returns sorted emails for as many of the accounts as we can resolve.
    /// Accounts without one (apps, or people who hide their email and aren't in
    /// the organization's directory) are left out, as Omni matches readers by
    /// email. So are people without access to the app, whom projects and spaces
    /// can keep naming, and the service account, which Atlassian adds to
    /// restrictions itself.
    pub async fn emails(
        &self,
        creds: &AtlassianCredentials,
        account_ids: &BTreeSet<String>,
    ) -> Result<Vec<String>> {
        if account_ids.is_empty() {
            return Ok(vec![]);
        }
        let app_users = self.app_users(creds).await?;
        let wanted: Vec<&String> = account_ids
            .intersection(&app_users)
            .filter(|id| Some(*id) != creds.sa_account_id.as_ref())
            .collect();
        let outside_directory = wanted
            .iter()
            .filter(|id| !self.user_directory.contains_key(**id));
        self.load_site_users(creds, outside_directory.copied())
            .await?;

        let mut emails = BTreeSet::new();
        for id in wanted {
            let email = match self.user_directory.get(id) {
                Some(email) => Some(email.clone()),
                None => {
                    let user = self.site_users.get(id).and_then(|user| user.clone());
                    let Some(user) = user.filter(|user| user.active != Some(false)) else {
                        continue;
                    };
                    if user.email_address.is_none() && !user.is_person() {
                        continue;
                    }
                    user.email_address
                }
            };
            self.readers.insert(id.clone(), email.is_some());
            // Omni stores addresses in lowercase and compares them as they are.
            emails.extend(email.map(|email| email.to_lowercase()));
        }
        Ok(emails.into_iter().collect())
    }

    async fn load_site_users(
        &self,
        creds: &AtlassianCredentials,
        account_ids: impl Iterator<Item = &String>,
    ) -> Result<()> {
        let unknown: Vec<String> = account_ids
            .filter(|id| !self.site_users.contains_key(*id))
            .cloned()
            .collect();
        if unknown.is_empty() {
            return Ok(());
        }
        let mut found: HashMap<String, AtlassianUserBulkItem> = self
            .read_site_users(creds, &unknown)
            .await?
            .into_iter()
            .map(|user| (user.account_id.clone(), user))
            .collect();
        for id in unknown {
            let user = found.remove(&id);
            self.site_users.insert(id, user);
        }
        Ok(())
    }

    async fn read_site_users(
        &self,
        creds: &AtlassianCredentials,
        account_ids: &[String],
    ) -> Result<Vec<AtlassianUserBulkItem>> {
        match self.product {
            AtlassianProduct::Confluence => {
                self.client
                    .get_confluence_users_bulk(creds, account_ids)
                    .await
            }
            AtlassianProduct::Jira => self.client.get_jira_users_bulk(creds, account_ids).await,
        }
    }

    /// Display names by account id, without the accounts the site doesn't know.
    pub async fn display_names(
        &self,
        creds: &AtlassianCredentials,
        account_ids: &BTreeSet<String>,
    ) -> Result<HashMap<String, String>> {
        self.load_site_users(creds, account_ids.iter()).await?;
        Ok(account_ids
            .iter()
            .filter_map(|id| {
                let user = self.site_users.get(id)?;
                Some((id.clone(), user.as_ref()?.display_name.clone()?))
            })
            .collect())
    }

    /// Everyone who can use the app.
    pub async fn app_users(&self, creds: &AtlassianCredentials) -> Result<Arc<BTreeSet<String>>> {
        self.app_users
            .get_or_init(|| async {
                self.read_app_users(creds)
                    .await
                    .inspect_err(|e| error!("Failed to read who can use the app: {:#}", e))
                    .ok()
            })
            .await
            .clone()
            .ok_or_else(|| match self.product {
                AtlassianProduct::Confluence => anyhow!("Who can use Confluence can't be read"),
                AtlassianProduct::Jira => anyhow!(
                    "Who can use Jira can't be read. The service account needs the \"Administer Jira\" permission"
                ),
            })
    }

    async fn read_app_users(&self, creds: &AtlassianCredentials) -> Result<Arc<BTreeSet<String>>> {
        let groups: BTreeSet<String> = match self.product {
            AtlassianProduct::Confluence => self
                .access_groups(creds, ConfluenceAccessClass::LicensedUsers)
                .await?
                .into_iter()
                .collect(),
            AtlassianProduct::Jira => self
                .application_roles(creds)
                .await?
                .iter()
                .flat_map(|role| &role.group_details)
                .map(|group| group.group_id.clone())
                .collect(),
        };
        let mut users = BTreeSet::new();
        for group_id in &groups {
            users.extend(self.group_members(creds, group_id).await?.iter().cloned());
        }
        Ok(Arc::new(users))
    }

    pub async fn application_roles(
        &self,
        creds: &AtlassianCredentials,
    ) -> Result<Arc<Vec<JiraApplicationRole>>> {
        self.application_roles
            .get_or_init(|| async {
                self.client
                    .get_jira_application_roles(creds)
                    .await
                    .inspect_err(|e| error!("Failed to read the Jira applications: {:#}", e))
                    .ok()
                    .map(Arc::new)
            })
            .await
            .clone()
            .ok_or_else(|| {
                anyhow!("Who can use the Jira applications can't be read. The service account needs the \"Administer Jira\" permission")
            })
    }

    pub fn reader_count(&self, organization_key_refused: bool) -> ReaderCount {
        ReaderCount {
            organization_key_refused,
            total: self.readers.len(),
            hidden_emails: self.readers.iter().filter(|known| !**known).count(),
        }
    }

    pub async fn group_members(
        &self,
        creds: &AtlassianCredentials,
        group_id: &str,
    ) -> Result<Arc<BTreeSet<String>>> {
        if let Some(known) = self.site_groups.get(group_id).map(|entry| entry.clone()) {
            return known.ok_or_else(|| anyhow!("Members of group {} can't be read", group_id));
        }

        let fetched = match self.product {
            AtlassianProduct::Confluence => {
                self.client
                    .get_confluence_group_members(creds, group_id)
                    .await
            }
            AtlassianProduct::Jira => self.client.get_jira_group_members(creds, group_id).await,
        };
        let members = match fetched {
            Ok(ids) => Ok(Arc::new(ids.into_iter().collect::<BTreeSet<String>>())),
            // Rules can keep naming a group after it was deleted.
            Err(e) if e.is::<NotFound>() => Ok(Arc::new(BTreeSet::new())),
            Err(e) => Err(e),
        };
        self.site_groups
            .insert(group_id.to_string(), members.as_ref().ok().cloned());
        members
    }

    pub async fn access_groups(
        &self,
        creds: &AtlassianCredentials,
        class: ConfluenceAccessClass,
    ) -> Result<Vec<String>> {
        if let Some(known) = self.access_groups.get(&class) {
            return Ok(known.clone());
        }
        let groups = self
            .client
            .get_confluence_access_groups(creds, class)
            .await?;
        self.access_groups.insert(class, groups.clone());
        Ok(groups)
    }

    pub async fn accounts(
        &self,
        creds: &AtlassianCredentials,
        principals: &Principals,
    ) -> Result<Accounts> {
        if principals.anyone {
            return Ok(Accounts::Everyone);
        }
        let mut ids = principals.users.clone();
        for group_id in &principals.groups {
            ids.extend(self.group_members(creds, group_id).await?.iter().cloned());
        }
        Ok(Accounts::Only(ids))
    }
}
