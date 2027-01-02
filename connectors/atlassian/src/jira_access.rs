use anyhow::{Context, Result, anyhow};
use serde::Serialize;
use std::collections::{BTreeMap, BTreeSet, HashMap};
use std::sync::Arc;
use tracing::warn;

use crate::access::{Accounts, Principals, ViewerGroup, fingerprint, group_permissions};
use crate::auth::AtlassianCredentials;
use crate::client::{AtlassianApi, NotFound};
use crate::models::{
    IndexedProject, JiraIssue, JiraListedProject, JiraPermissionHolder, JiraUserFieldValue,
};
use crate::user_resolver::UserResolver;
use omni_connector_sdk::DocumentPermissions;

/// A permission holder that stands for different people on each issue.
#[derive(Debug, Clone, PartialEq, Eq, PartialOrd, Ord, Serialize)]
enum IssueHolder {
    Assignee,
    Reporter,
    UserField(String),
}

impl IssueHolder {
    fn principals(&self, issue: &JiraIssue) -> Result<Principals> {
        let mut principals = Principals::default();
        match self {
            Self::Assignee => {
                let assignee = issue.fields.assignee.iter();
                principals.users = assignee.map(|user| user.account_id.clone()).collect();
            }
            Self::Reporter => {
                let reporter = issue.fields.reporter.iter();
                principals.users = reporter.map(|user| user.account_id.clone()).collect();
            }
            Self::UserField(id) => {
                let value = issue.fields.extra_fields.get(id);
                if let Some(value) = value.filter(|value| !value.is_null()) {
                    let users = match serde_json::from_value(value.clone())
                        .with_context(|| format!("Field {} doesn't hold users", id))?
                    {
                        JiraUserFieldValue::One(user) => vec![user],
                        JiraUserFieldValue::Many(users) => users,
                    };
                    principals.users = users.into_iter().map(|user| user.account_id).collect();
                }
            }
        }
        Ok(principals)
    }
}

/// Everyone a permission or a security level lets in.
#[derive(Debug, Clone, Default)]
struct Rule {
    same_for_all_issues: Principals,
    per_issue: BTreeSet<IssueHolder>,
}

impl Rule {
    fn issue_principals(&self, issue: &JiraIssue) -> Result<Principals> {
        let mut principals = Principals::default();
        for holder in &self.per_issue {
            principals.extend(holder.principals(issue)?);
        }
        Ok(principals)
    }
}

/// What narrows an issue's readers below those of its project.
enum Restriction {
    SecurityLevel(String),
    /// Role ids, any of which is enough.
    Roles(BTreeSet<String>),
    Unsupported,
}

impl Restriction {
    fn of(issue: &JiraIssue, project_has_levels: bool) -> Result<Option<Self>> {
        match &issue.fields.security {
            Some(Some(level)) => return Ok(Some(Self::SecurityLevel(level.id.clone()))),
            Some(None) => {}
            None if project_has_levels => {
                return Err(anyhow!("Jira didn't return the issue's security level"));
            }
            None => {}
        }
        let Some(restriction) = &issue.fields.issuerestriction else {
            return Ok(None);
        };
        let holders = &restriction.issuerestrictions;
        if holders.values().all(|holders| holders.is_empty()) {
            return Ok(None);
        }
        Ok(match holders.get("projectrole") {
            Some(roles) if !roles.is_empty() => Some(Self::Roles(
                roles.iter().map(|role| role.id.clone()).collect(),
            )),
            _ => Some(Self::Unsupported),
        })
    }
}

pub struct IssueAccess {
    pub permissions: DocumentPermissions,
    /// False if someone with access was left out because a lookup failed.
    pub complete: bool,
}

/// Who can see the issues of one project.
pub struct ProjectAccess {
    key: String,
    browse: Rule,
    browse_permissions: DocumentPermissions,
    /// Everyone who can use Jira.
    app_users: Arc<BTreeSet<String>>,
    /// See `IndexedProject`.
    pub people: BTreeMap<String, bool>,
    /// Whether someone who may be listed on indexed issues gained or lost the
    /// use of Jira.
    pub people_changed: bool,
    /// Security levels by id.
    levels: BTreeMap<String, Rule>,
    /// Role combinations that issues are restricted to.
    pub role_restrictions: BTreeSet<BTreeSet<String>>,
    /// Groups named in `browse_permissions`, with their names.
    pub groups: BTreeMap<String, Option<String>>,
}

impl ProjectAccess {
    /// Changes whenever all issues need their permissions updated.
    pub fn fingerprint(&self) -> Result<String> {
        // Issues of a level that was removed fall back to the project's readers,
        // and Jira doesn't count that as an update of the issue.
        let levels: Vec<&String> = self.levels.keys().collect();
        fingerprint(&(&self.browse_permissions, &self.browse.per_issue, levels))
    }

    pub fn has_levels(&self) -> bool {
        !self.levels.is_empty()
    }

    /// Custom fields that decide who can see an issue.
    pub fn permission_fields(&self) -> impl Iterator<Item = &str> {
        std::iter::once(&self.browse)
            .chain(self.levels.values())
            .flat_map(|rule| &rule.per_issue)
            .filter_map(|holder| match holder {
                IssueHolder::UserField(id) => Some(id.as_str()),
                IssueHolder::Assignee | IssueHolder::Reporter => None,
            })
    }

    fn note_people(&mut self, principals: &Principals) {
        for id in &principals.users {
            let can_use_jira = self.app_users.contains(id);
            self.people.insert(id.clone(), can_use_jira);
        }
    }

    fn viewer_group_name(&self, source_id: &str, restriction: &str) -> String {
        format!(
            "jira-issue-viewers:{}:{}:{}",
            source_id, self.key, restriction
        )
    }

    fn level_group_name(&self, source_id: &str, level_id: &str) -> String {
        self.viewer_group_name(source_id, &format!("level-{}", level_id))
    }

    fn roles_group_name(&self, source_id: &str, role_ids: &BTreeSet<String>) -> String {
        let ids: Vec<&str> = role_ids.iter().map(String::as_str).collect();
        self.viewer_group_name(source_id, &format!("roles-{}", ids.join("-")))
    }
}

/// Reads Jira's permission setup. One instance per sync, so what projects share
/// is fetched once.
pub struct JiraAccessReader<'a> {
    client: &'a dyn AtlassianApi,
    creds: &'a AtlassianCredentials,
    resolver: &'a UserResolver,
    source_id: &'a str,
    /// Role members by project key and role id.
    roles: HashMap<(String, String), Principals>,
    /// Security level members by level id. None if they can't be read.
    level_holders: HashMap<String, Option<Arc<Vec<JiraPermissionHolder>>>>,
    group_names: HashMap<String, String>,
}

impl<'a> JiraAccessReader<'a> {
    pub fn new(
        client: &'a dyn AtlassianApi,
        creds: &'a AtlassianCredentials,
        resolver: &'a UserResolver,
        source_id: &'a str,
    ) -> Self {
        Self {
            client,
            creds,
            resolver,
            source_id,
            roles: HashMap::new(),
            level_holders: HashMap::new(),
            group_names: HashMap::new(),
        }
    }

    pub async fn project_access(
        &mut self,
        project: &JiraListedProject,
        before: Option<&IndexedProject>,
    ) -> Result<ProjectAccess> {
        let scheme = self
            .client
            .get_project_permission_scheme(self.creds, &project.key)
            .await
            .context("Failed to read the permission scheme")?;

        let holders: Vec<JiraPermissionHolder> = scheme
            .permissions
            .into_iter()
            .filter(|grant| grant.permission == "BROWSE_PROJECTS")
            .map(|grant| grant.holder)
            .collect();
        if holders.is_empty() {
            warn!("Nobody can browse project {}", project.key);
        }
        let mut browse = Rule::default();
        for holder in &holders {
            self.add_holder(project, holder, &mut browse).await?;
        }
        let browse_permissions = browse
            .same_for_all_issues
            .to_permissions(self.creds, self.resolver, self.source_id)
            .await?;
        let groups = browse
            .same_for_all_issues
            .groups
            .iter()
            .map(|id| (id.clone(), self.group_names.get(id).cloned()))
            .collect();

        let app_users = self.resolver.app_users(self.creds).await?;
        let (role_restrictions, people) = before
            .map(|before| (before.role_restrictions.clone(), before.people.clone()))
            .unwrap_or_default();
        let people_changed = people
            .iter()
            .any(|(id, could_use_jira)| app_users.contains(id) != *could_use_jira);

        Ok(ProjectAccess {
            key: project.key.clone(),
            app_users,
            // All issues are read again if someone changed.
            people: if people_changed {
                BTreeMap::new()
            } else {
                people
            },
            people_changed,
            browse,
            browse_permissions,
            levels: self.security_levels(project).await?,
            role_restrictions,
            groups,
        })
    }

    async fn security_levels(
        &mut self,
        project: &JiraListedProject,
    ) -> Result<BTreeMap<String, Rule>> {
        let scheme = self
            .client
            .get_project_issue_security_scheme(self.creds, &project.key)
            .await
            .context("Failed to read the security levels")?;
        let mut levels = BTreeMap::new();
        for level in scheme.into_iter().flat_map(|scheme| {
            let id = scheme.id;
            scheme.levels.into_iter().map(move |level| (id, level.id))
        }) {
            let (scheme_id, level_id) = level;
            let rule = self
                .security_level(project, scheme_id, &level_id)
                .await
                .with_context(|| format!("Failed to read who level {} lets in", level_id))?;
            levels.insert(level_id, rule);
        }
        Ok(levels)
    }

    async fn security_level(
        &mut self,
        project: &JiraListedProject,
        scheme_id: i64,
        level_id: &str,
    ) -> Result<Rule> {
        if !self.level_holders.contains_key(level_id) {
            let holders = self
                .client
                .get_issue_security_level_members(self.creds, scheme_id, level_id)
                .await
                // Jira's answer for a level without members.
                .or_else(|e| {
                    if e.is::<NotFound>() {
                        Ok(vec![])
                    } else {
                        Err(e)
                    }
                })
                .inspect_err(|e| warn!("Failed to read security level {}: {}", level_id, e))
                .map(|members| Arc::new(members.into_iter().map(|m| m.holder).collect()))
                .ok();
            self.level_holders.insert(level_id.to_string(), holders);
        }
        let holders = self.level_holders[level_id]
            .clone()
            .ok_or_else(|| anyhow!("Its members can't be read"))?;

        let mut rule = Rule::default();
        for holder in holders.iter() {
            self.add_holder(project, holder, &mut rule).await?;
        }
        Ok(rule)
    }

    /// Adds the people behind a holder to a rule. Holders we can't express are
    /// left out, which hides issues from them.
    async fn add_holder(
        &mut self,
        project: &JiraListedProject,
        holder: &JiraPermissionHolder,
        rule: &mut Rule,
    ) -> Result<()> {
        let id = holder.identifier().map(str::to_string);
        // Atlassian's docs and responses don't agree on the case.
        match (holder.holder_type.to_lowercase().as_str(), id) {
            ("anyone", _) => rule.same_for_all_issues.anyone = true,
            ("assignee", _) => {
                rule.per_issue.insert(IssueHolder::Assignee);
            }
            ("reporter", _) => {
                rule.per_issue.insert(IssueHolder::Reporter);
            }
            ("user", id) => {
                let user = holder.user.as_ref().map(|user| user.account_id.clone());
                let account_id = user.or(id).ok_or_else(|| anyhow!("A user has no id"))?;
                rule.same_for_all_issues.users.insert(account_id);
            }
            ("group", _) => match &holder.value {
                Some(group_id) => {
                    if let Some(name) = &holder.parameter {
                        self.group_names.insert(group_id.clone(), name.clone());
                    }
                    rule.same_for_all_issues.groups.insert(group_id.clone());
                }
                None => warn!(
                    "Skipping a group without id in the permissions of project {}: {:?}",
                    project.key, holder.parameter
                ),
            },
            ("projectrole", Some(role_id)) => {
                let members = self.role_members(&project.key, &role_id).await?;
                rule.same_for_all_issues.extend(members);
            }
            ("projectlead", _) => match &project.lead {
                Some(lead) => {
                    rule.same_for_all_issues
                        .users
                        .insert(lead.account_id.clone());
                }
                None => warn!("Project {} has no lead", project.key),
            },
            ("applicationrole", application) => {
                let members = self.application_members(application.as_deref()).await?;
                rule.same_for_all_issues.extend(members);
            }
            ("usercustomfield", Some(field_id)) => {
                rule.per_issue.insert(IssueHolder::UserField(field_id));
            }
            (other, _) => warn!(
                "Ignoring unsupported holder '{}' in the permissions of project {}",
                other, project.key
            ),
        }
        Ok(())
    }

    async fn role_members(&mut self, project_key: &str, role_id: &str) -> Result<Principals> {
        let cache_key = (project_key.to_string(), role_id.to_string());
        if let Some(members) = self.roles.get(&cache_key) {
            return Ok(members.clone());
        }

        let role = self
            .client
            .get_jira_project_role_actors(self.creds, project_key, role_id)
            .await;
        let actors = match role {
            Ok(role) => role.actors,
            // Issues and security levels can keep naming a role after it was
            // deleted.
            Err(e) if e.is::<NotFound>() => vec![],
            Err(e) => {
                return Err(e.context(format!("Failed to read the members of role {}", role_id)));
            }
        };
        let mut members = Principals::default();
        for actor in actors {
            if let Some(user) = actor.actor_user {
                members.users.insert(user.account_id);
            }
            if let Some(group) = actor.actor_group {
                match group.group_id {
                    Some(id) => {
                        self.group_names.insert(id.clone(), group.display_name);
                        members.groups.insert(id);
                    }
                    None => warn!(
                        "Skipping group {} without id in role {} of project {}",
                        group.name, role_id, project_key
                    ),
                }
            }
        }
        self.roles.insert(cache_key, members.clone());
        Ok(members)
    }

    /// People who can use the given Jira application, or any of them.
    async fn application_members(&mut self, application: Option<&str>) -> Result<Principals> {
        let roles = self.resolver.application_roles(self.creds).await?;
        let application = application.filter(|name| !name.is_empty());
        let mut members = Principals::default();
        for role in roles.iter().filter(|role| match application {
            Some(name) => {
                role.key.eq_ignore_ascii_case(name) || role.name.eq_ignore_ascii_case(name)
            }
            None => true,
        }) {
            for group in &role.group_details {
                self.group_names
                    .insert(group.group_id.clone(), group.name.clone());
                members.groups.insert(group.group_id.clone());
            }
        }
        if members.is_empty() {
            warn!("No groups found for Jira application {:?}", application);
        }
        Ok(members)
    }

    /// Issues restricted by a level that depends on the issue list people by
    /// name, so they need an update when those people gain or lose access to
    /// the project. Returns None if no level is like that.
    pub async fn level_fingerprint(&self, access: &ProjectAccess) -> Result<Option<String>> {
        if !access.has_levels()
            || access.browse.per_issue.is_empty()
                && access.levels.values().all(|rule| rule.per_issue.is_empty())
        {
            return Ok(None);
        }

        let mut members = Vec::new();
        for (level_id, rule) in &access.levels {
            let emails = self
                .account_emails(&rule.same_for_all_issues)
                .await
                .with_context(|| format!("Failed to read the members of level {}", level_id))?;
            members.push((level_id, &rule.per_issue, emails));
        }
        let browsers = self
            .account_emails(&access.browse.same_for_all_issues)
            .await?;
        Ok(Some(fingerprint(&(
            browsers,
            &access.browse.per_issue,
            members,
        ))?))
    }

    /// None stands for everyone.
    async fn account_emails(&self, principals: &Principals) -> Result<Option<Vec<String>>> {
        match self.resolver.accounts(self.creds, principals).await? {
            Accounts::Everyone => Ok(None),
            Accounts::Only(ids) => Ok(Some(self.resolver.emails(self.creds, &ids).await?)),
        }
    }

    pub async fn issue_access(
        &self,
        access: &mut ProjectAccess,
        issue: &JiraIssue,
    ) -> Result<IssueAccess> {
        let (group_name, rule) = match Restriction::of(issue, access.has_levels())? {
            None => {
                let mut permissions = access.browse_permissions.clone();
                let on_issue = access.browse.issue_principals(issue)?;
                access.note_people(&on_issue);
                let people = on_issue
                    .to_permissions(self.creds, self.resolver, self.source_id)
                    .await?;
                permissions.users.extend(people.users);
                permissions.users.sort();
                permissions.users.dedup();
                return Ok(IssueAccess {
                    permissions,
                    complete: true,
                });
            }
            Some(Restriction::SecurityLevel(id)) => (
                access.level_group_name(self.source_id, &id),
                access.levels.get(&id),
            ),
            Some(Restriction::Roles(role_ids)) => {
                let name = access.roles_group_name(self.source_id, &role_ids);
                access.role_restrictions.insert(role_ids);
                (name, None)
            }
            Some(Restriction::Unsupported) => {
                warn!("Issue {} has an unsupported restriction", issue.key);
                (access.viewer_group_name(self.source_id, "other"), None)
            }
        };

        // The group fills up once its members can be read, so naming it is safe
        // even if they can't be now.
        let mut permissions = group_permissions(group_name);
        let mut complete = true;
        let mut on_issue = Principals::default();
        if let Some(level) = rule {
            on_issue.extend(access.browse.issue_principals(issue)?);
            on_issue.extend(level.issue_principals(issue)?);
            match self.people_on_issue(&access.browse, level, issue).await {
                Ok(emails) => permissions.users = emails,
                Err(e) => {
                    warn!(
                        "Failed to work out who on issue {} can see it: {:#}",
                        issue.key, e
                    );
                    complete = false;
                }
            }
        }
        access.note_people(&on_issue);
        Ok(IssueAccess {
            permissions,
            complete,
        })
    }

    /// People who can see a restricted issue because of their place on it, such
    /// as its reporter. They must pass both the project's permissions and the
    /// security level.
    async fn people_on_issue(
        &self,
        browse: &Rule,
        level: &Rule,
        issue: &JiraIssue,
    ) -> Result<Vec<String>> {
        let browse_on_issue = browse.issue_principals(issue)?;
        let level_on_issue = level.issue_principals(issue)?;
        if browse_on_issue.is_empty() && level_on_issue.is_empty() {
            return Ok(vec![]);
        }

        let mut candidates = browse_on_issue.clone();
        candidates.extend(level_on_issue.clone());
        let mut all_browse = browse.same_for_all_issues.clone();
        all_browse.extend(browse_on_issue);
        let mut all_level = level.same_for_all_issues.clone();
        all_level.extend(level_on_issue);

        let viewers = self
            .resolver
            .accounts(self.creds, &candidates)
            .await?
            .intersect(self.resolver.accounts(self.creds, &all_browse).await?)
            .intersect(self.resolver.accounts(self.creds, &all_level).await?);
        match viewers {
            Accounts::Only(ids) => self.resolver.emails(self.creds, &ids).await,
            Accounts::Everyone => Err(anyhow!("People on an issue can't be everyone")),
        }
    }

    /// Groups for the restrictions in use in a project, leaving out those whose
    /// members can't be read.
    pub async fn viewer_groups(&mut self, access: &ProjectAccess) -> Vec<ViewerGroup> {
        let mut rules: Vec<(String, String, Principals)> = Vec::new();
        for (level_id, rule) in &access.levels {
            rules.push((
                access.level_group_name(self.source_id, level_id),
                format!("{}: security level {}", access.key, level_id),
                rule.same_for_all_issues.clone(),
            ));
        }
        for role_ids in &access.role_restrictions {
            match self.members_of_roles(&access.key, role_ids).await {
                Ok(members) => rules.push((
                    access.roles_group_name(self.source_id, role_ids),
                    format!("{}: restricted to roles", access.key),
                    members,
                )),
                Err(e) => warn!("Failed to read roles of project {}: {:#}", access.key, e),
            }
        }

        let mut groups = Vec::new();
        for (name, display_name, rule) in rules {
            match self
                .viewer_emails(&access.browse.same_for_all_issues, &rule)
                .await
            {
                Ok(member_emails) => groups.push(ViewerGroup {
                    name,
                    display_name,
                    member_emails,
                }),
                Err(e) => warn!(
                    "Failed to work out the members of {}, will try again next sync: {:#}",
                    name, e
                ),
            }
        }
        groups
    }

    async fn members_of_roles(
        &mut self,
        project_key: &str,
        role_ids: &BTreeSet<String>,
    ) -> Result<Principals> {
        let mut members = Principals::default();
        for role_id in role_ids {
            members.extend(self.role_members(project_key, role_id).await?);
        }
        Ok(members)
    }

    async fn viewer_emails(&self, browse: &Principals, rule: &Principals) -> Result<Vec<String>> {
        let viewers = self
            .resolver
            .accounts(self.creds, browse)
            .await?
            .intersect(self.resolver.accounts(self.creds, rule).await?);
        match viewers {
            Accounts::Only(ids) => self.resolver.emails(self.creds, &ids).await,
            Accounts::Everyone => Err(anyhow!("The restriction lets everyone in")),
        }
    }
}
