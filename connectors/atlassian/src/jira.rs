use anyhow::{Context, Result, anyhow};
use chrono::{DateTime, Utc};
use omni_connector_sdk::{ConnectorEvent, SdkClient, SyncContext};
use std::collections::{BTreeMap, BTreeSet, HashMap};
use std::sync::Arc;
use tracing::{debug, error, info, warn};

use crate::auth::AtlassianCredentials;
use crate::client::{AtlassianApi, NotFound};
use crate::groups::{send_atlassian_groups, send_viewer_groups};
use crate::jira_access::{JiraAccessReader, ProjectAccess};
use crate::models::{
    IndexedProject, JiraFoundIssue, JiraIssue, JiraListedProject, jira_document_id,
};
use crate::pending::PendingChanges;
use crate::user_resolver::UserResolver;

const PAGE_SIZE: u32 = 50;
const MAX_KEYS_PER_SEARCH: usize = 100;

const DEFAULT_JIRA_FIELDS: &[&str] = &[
    "summary",
    "description",
    "issuetype",
    "status",
    "priority",
    "assignee",
    "reporter",
    "creator",
    "project",
    "created",
    "updated",
    "labels",
    "comment",
    "components",
    "security",
    "issuerestriction",
];

pub struct JiraProcessor {
    client: Arc<dyn AtlassianApi>,
    sdk_client: SdkClient,
    user_resolver: Arc<UserResolver>,
}

#[derive(Debug, Default)]
pub struct JiraSyncResult {
    pub issues_processed: u32,
    /// By project key.
    pub indexed_projects: HashMap<String, IndexedProject>,
}

#[derive(Debug, Default)]
struct SearchOutcome {
    issues_processed: u32,
    /// Keys of the issues that were sent, by project.
    sent: HashMap<String, BTreeSet<String>>,
    /// Keys of the issues that couldn't be indexed, or not for everyone who can
    /// see them, by project.
    failed: HashMap<String, BTreeSet<String>>,
}

fn add_issues(
    issue_keys: &mut HashMap<String, BTreeSet<String>>,
    added: HashMap<String, BTreeSet<String>>,
) {
    for (project_key, issues) in added {
        issue_keys.entry(project_key).or_default().extend(issues);
    }
}

fn apply_outcome(
    outcome: SearchOutcome,
    result: &mut JiraSyncResult,
    up_to_date: &mut HashMap<String, IndexedProject>,
    issue_keys: &mut HashMap<String, BTreeSet<String>>,
) {
    result.issues_processed += outcome.issues_processed;
    for (key, sent) in &outcome.sent {
        if let Some(project) = up_to_date.get_mut(key) {
            project.retry.retain(|issue| !sent.contains(issue));
        }
    }
    for (key, failed) in &outcome.failed {
        if let Some(project) = up_to_date.get_mut(key) {
            project.retry.extend(failed.iter().cloned());
        }
    }
    add_issues(issue_keys, outcome.sent);
    add_issues(issue_keys, outcome.failed);
}

fn finished_projects(
    up_to_date: &HashMap<String, IndexedProject>,
    readable: &HashMap<String, ProjectAccess>,
    issue_keys: &HashMap<String, BTreeSet<String>>,
    indexed_projects: &HashMap<String, IndexedProject>,
    unchanged_projects: &[&str],
) -> HashMap<String, IndexedProject> {
    up_to_date
        .iter()
        .map(|(key, project)| {
            let mut issues = issue_keys.get(key).cloned().unwrap_or_default();
            if unchanged_projects.contains(&key.as_str()) {
                // Issues that weren't visible before are only sent later.
                issues.retain(|issue| indexed_projects[key].issues.contains(issue));
            }
            let finished = IndexedProject {
                role_restrictions: readable[key].role_restrictions.clone(),
                people: readable[key].people.clone(),
                issues,
                ..project.clone()
            };
            (key.clone(), finished)
        })
        .collect()
}

fn quoted_project_key(key: &str) -> String {
    format!("\"{}\"", key)
}

fn wanted_projects(
    listed: Vec<serde_json::Value>,
    project_filters: Option<&[String]>,
) -> Result<Vec<JiraListedProject>> {
    let mut wanted = Vec::new();
    for project in listed {
        let project: JiraListedProject =
            serde_json::from_value(project).context("Unexpected project in Jira response")?;
        let included = match project_filters {
            Some(filters) => filters.iter().any(|f| f.eq_ignore_ascii_case(&project.key)),
            None => true,
        };
        if included {
            wanted.push(project);
        }
    }
    Ok(wanted)
}

impl JiraProcessor {
    pub fn new(
        client: Arc<dyn AtlassianApi>,
        sdk_client: SdkClient,
        user_resolver: Arc<UserResolver>,
    ) -> Self {
        Self {
            client,
            sdk_client,
            user_resolver,
        }
    }

    /// Brings every project up to date. Each sync reads who can see each
    /// project, because Jira doesn't report permission changes as issue
    /// updates. A project is read in full if that changed, if it isn't
    /// completely indexed or if `reindex` is set; otherwise only its issues
    /// updated since `updated_since` are, and those the connector couldn't see
    /// before.
    ///
    /// Returns None if the sync was cancelled.
    pub async fn sync_projects(
        &self,
        creds: &AtlassianCredentials,
        ctx: &SyncContext,
        pending: &PendingChanges<'_>,
        project_filters: Option<&[String]>,
        mut indexed_projects: HashMap<String, IndexedProject>,
        updated_since: DateTime<Utc>,
        reindex: bool,
    ) -> Result<Option<JiraSyncResult>> {
        self.user_resolver.app_users(creds).await?;
        let listed = self.client.get_jira_projects(creds, &["lead"]).await?;
        debug!("Found {} accessible JIRA projects", listed.len());
        if listed.is_empty() && !indexed_projects.is_empty() {
            return Err(anyhow!("Jira returned no projects"));
        }
        let projects = wanted_projects(listed, project_filters)?;
        for (key, project) in &mut indexed_projects {
            if pending.is_left_over(key) {
                project.access = None;
            }
        }
        let mut issue_keys = self
            .remove_missing_issues(creds, ctx, pending, &projects, &indexed_projects)
            .await;
        let mut reader = JiraAccessReader::new(
            self.client.as_ref(),
            creds,
            &self.user_resolver,
            ctx.source_id(),
        );

        // Leaves out projects that can't be read or are only partly indexed by
        // the end. The next sync reads those in full.
        let mut up_to_date: HashMap<String, IndexedProject> = HashMap::new();
        let mut readable: HashMap<String, ProjectAccess> = HashMap::new();
        for project in &projects {
            if ctx.is_cancelled() {
                return Ok(None);
            }
            let before = indexed_projects.get(&project.key);
            match reader.project_access(project, before).await {
                Ok(access) => {
                    readable.insert(project.key.clone(), access);
                }
                Err(e) => error!(
                    "Skipping project {} until its permissions can be read: {:#}",
                    project.key, e
                ),
            }
        }
        if readable.is_empty() && !projects.is_empty() {
            return Err(anyhow!(
                "The permissions of none of the {} Jira projects can be read. The service account \
                 needs the \"Administer projects\" permission, and \"Administer Jira\" for projects \
                 that are open to everyone with access to a Jira application.",
                projects.len()
            ));
        }

        let groups: BTreeMap<String, Option<String>> = readable
            .values()
            .flat_map(|access| access.groups.clone())
            .collect();
        send_atlassian_groups(creds, ctx, &self.user_resolver, &groups).await;

        let new = readable
            .keys()
            .map(|key| {
                let before = indexed_projects.get(key);
                let listed = issue_keys.get(key).into_iter().flatten();
                let new = listed
                    .filter(|issue| !before.is_some_and(|before| before.issues.contains(*issue)))
                    .cloned()
                    .collect();
                (key.clone(), new)
            })
            .collect();
        pending.add_new(new).await?;

        let fields = self.fields(creds, &readable).await;
        let mut result = JiraSyncResult::default();
        let mut unchanged_projects: Vec<&str> = Vec::new();
        for project in &projects {
            let Some(access) = readable.get(&project.key) else {
                continue;
            };
            let before = indexed_projects.get(&project.key);
            let mut now = IndexedProject {
                access: Some(access.fingerprint()?),
                level_access: reader.level_fingerprint(access).await.unwrap_or_else(|e| {
                    warn!(
                        "Failed to check security levels of project {}: {:#}",
                        project.key, e
                    );
                    before.and_then(|before| before.level_access.clone())
                }),
                ..Default::default()
            };

            let all_issues = format!("project = {}", quoted_project_key(&project.key));
            let jql = match before {
                Some(before)
                    if !reindex && !access.people_changed && before.access == now.access =>
                {
                    unchanged_projects.push(&project.key);
                    now.retry = before.retry.clone();
                    if before.level_access == now.level_access || !access.has_levels() {
                        up_to_date.insert(project.key.clone(), now);
                        continue;
                    }
                    format!("{} AND level IS NOT EMPTY", all_issues)
                }
                _ => all_issues.clone(),
            };
            let reads_all = jql == all_issues;
            if before.is_some_and(|before| before.access.is_some()) {
                pending.add(&project.key).await?;
            }
            info!("Syncing JIRA project: {} ({})", project.name, project.key);
            let outcome = self
                .index_issues(
                    creds,
                    ctx,
                    pending,
                    &jql,
                    &fields,
                    &reader,
                    &mut readable,
                    &indexed_projects,
                )
                .await;
            if ctx.is_cancelled() {
                return Ok(None);
            }
            match outcome {
                Ok(outcome) => {
                    if reads_all {
                        // Jira's search can miss an issue for a while.
                        let found = [&outcome.sent, &outcome.failed]
                            .map(|issues| issues.get(&project.key))
                            .into_iter()
                            .flatten();
                        let mut missed = issue_keys.get(&project.key).cloned().unwrap_or_default();
                        found.flatten().for_each(|key| {
                            missed.remove(key);
                        });
                        now.retry.extend(missed);
                    }
                    up_to_date.insert(project.key.clone(), now);
                    apply_outcome(outcome, &mut result, &mut up_to_date, &mut issue_keys);
                    pending
                        .save_resume_point(|checkpoint| {
                            checkpoint.jira_projects = finished_projects(
                                &up_to_date,
                                &readable,
                                &issue_keys,
                                &indexed_projects,
                                &unchanged_projects,
                            )
                        })
                        .await?;
                }
                Err(e) => error!("Failed to sync project {}: {:#}", project.key, e),
            }
        }

        if !unchanged_projects.is_empty() {
            // A relative time, as Jira reads absolute ones in the time zone of
            // the service account's profile.
            let minutes = (Utc::now() - updated_since).num_minutes() + 2;
            let updated = format!("updated >= \"-{}m\"", minutes);
            let mut jql = updated.clone();
            if project_filters.is_some() {
                let keys: Vec<String> = projects
                    .iter()
                    .map(|project| quoted_project_key(&project.key))
                    .collect();
                jql = format!("project IN ({}) AND {}", keys.join(", "), jql);
            }
            let outcome = self
                .index_issues(
                    creds,
                    ctx,
                    pending,
                    &jql,
                    &fields,
                    &reader,
                    &mut readable,
                    &indexed_projects,
                )
                .await;
            let mut recently_sent = HashMap::new();
            match outcome {
                Ok(outcome) => {
                    recently_sent = outcome.sent.clone();
                    apply_outcome(outcome, &mut result, &mut up_to_date, &mut issue_keys);
                }
                Err(e) => {
                    warn!(
                        "Failed to search all projects for updates, searching them one by one: {:#}",
                        e
                    );
                    let mut failed = 0;
                    for key in &unchanged_projects {
                        let jql = format!("project = {} AND {}", quoted_project_key(key), updated);
                        let outcome = self
                            .index_issues(
                                creds,
                                ctx,
                                pending,
                                &jql,
                                &fields,
                                &reader,
                                &mut readable,
                                &indexed_projects,
                            )
                            .await;
                        match outcome {
                            Ok(outcome) => {
                                add_issues(&mut recently_sent, outcome.sent.clone());
                                apply_outcome(
                                    outcome,
                                    &mut result,
                                    &mut up_to_date,
                                    &mut issue_keys,
                                );
                            }
                            Err(e) => {
                                error!("Failed to search project {} for updates: {:#}", key, e);
                                up_to_date.remove(*key);
                                failed += 1;
                            }
                        }
                    }
                    if failed == unchanged_projects.len() {
                        return Err(e.context("Failed to search Jira for updated issues"));
                    }
                }
            }
            if ctx.is_cancelled() {
                return Ok(None);
            }

            // An issue that the connector couldn't see before doesn't count as
            // updated.
            let mut unsent: BTreeSet<String> = BTreeSet::new();
            for project_key in &unchanged_projects {
                let Some(project) = up_to_date.get_mut(*project_key) else {
                    continue;
                };
                let known = &indexed_projects[*project_key].issues;
                let sent = recently_sent.get(*project_key);
                let issues = issue_keys.get(*project_key).cloned().unwrap_or_default();
                project.retry.retain(|key| issues.contains(key));
                let new: BTreeSet<String> = issues
                    .into_iter()
                    .filter(|key| {
                        !known.contains(key) && !sent.is_some_and(|sent| sent.contains(key))
                    })
                    .collect();
                project.retry.extend(new);
                unsent.extend(project.retry.iter().cloned());
            }
            let unsent: Vec<String> = unsent.iter().map(|key| format!("\"{}\"", key)).collect();
            for keys in unsent.chunks(MAX_KEYS_PER_SEARCH) {
                let jql = format!("key IN ({})", keys.join(", "));
                let outcome = self
                    .index_issues(
                        creds,
                        ctx,
                        pending,
                        &jql,
                        &fields,
                        &reader,
                        &mut readable,
                        &indexed_projects,
                    )
                    .await;
                if ctx.is_cancelled() {
                    return Ok(None);
                }
                match outcome {
                    Ok(outcome) => {
                        apply_outcome(outcome, &mut result, &mut up_to_date, &mut issue_keys)
                    }
                    Err(e) => error!("Failed to index {} issues: {:#}", keys.len(), e),
                }
            }
        }

        for (key, access) in &readable {
            send_viewer_groups(ctx, reader.viewer_groups(access).await).await;
            if let Some(project) = up_to_date.get_mut(key) {
                project.role_restrictions = access.role_restrictions.clone();
                project.people = access.people.clone();
            }
        }
        for project in &projects {
            let mut indexed = up_to_date.remove(&project.key).unwrap_or_else(|| {
                let before = indexed_projects.get(&project.key);
                IndexedProject {
                    role_restrictions: before
                        .map(|before| before.role_restrictions.clone())
                        .unwrap_or_default(),
                    ..Default::default()
                }
            });
            indexed.issues = issue_keys.remove(&project.key).unwrap_or_default();
            result.indexed_projects.insert(project.key.clone(), indexed);
        }
        // What is left couldn't be removed.
        for (key, issues) in issue_keys {
            let indexed = IndexedProject {
                issues,
                ..Default::default()
            };
            result.indexed_projects.insert(key, indexed);
        }
        info!(
            "Completed JIRA sync. Issues processed: {}, projects skipped: {}",
            result.issues_processed,
            projects.len() - readable.len()
        );
        Ok(Some(result))
    }

    /// Removes indexed issues that are gone: deleted, moved to another project,
    /// no longer shared with the connector, or in a project that is no longer
    /// synced. Returns the keys of the issues that may be indexed, by project.
    async fn remove_missing_issues(
        &self,
        creds: &AtlassianCredentials,
        ctx: &SyncContext,
        pending: &PendingChanges<'_>,
        projects: &[JiraListedProject],
        indexed_projects: &HashMap<String, IndexedProject>,
    ) -> HashMap<String, BTreeSet<String>> {
        let mut known: HashMap<String, BTreeSet<String>> = indexed_projects
            .iter()
            .map(|(key, project)| (key.clone(), project.issues.clone()))
            .collect();
        add_issues(
            &mut known,
            pending.left_over_documents().clone().into_iter().collect(),
        );

        for project in projects {
            let listed = match self.client.get_jira_issue_keys(creds, &project.key).await {
                Ok(listed) => listed,
                Err(e) => {
                    warn!("Failed to list issues of project {}: {:#}", project.key, e);
                    continue;
                }
            };
            let issues = known.entry(project.key.clone()).or_default();
            let missing: Vec<String> = issues
                .iter()
                .filter(|key| !listed.contains(*key))
                .cloned()
                .collect();
            issues.extend(listed);
            for key in missing {
                if ctx.is_cancelled() {
                    return known;
                }
                match self.is_in_project(creds, &project.key, &key).await {
                    Ok(true) => {}
                    Ok(false) => {
                        self.remove_issue(ctx, pending, &project.key, &key, issues)
                            .await
                    }
                    Err(e) => warn!("Failed to look up missing issue {}: {:#}", key, e),
                }
            }
        }

        for (project_key, issues) in &mut known {
            if projects.iter().any(|project| &project.key == project_key) {
                continue;
            }
            info!(
                "Project {} is no longer synced, removing its {} issues",
                project_key,
                issues.len()
            );
            for key in issues.clone() {
                if ctx.is_cancelled() {
                    break;
                }
                self.remove_issue(ctx, pending, project_key, &key, issues)
                    .await;
            }
        }
        known.retain(|_, issues| !issues.is_empty());
        known
    }

    /// Search results can lag behind, so an issue missing there may still exist.
    async fn is_in_project(
        &self,
        creds: &AtlassianCredentials,
        project_key: &str,
        issue_key: &str,
    ) -> Result<bool> {
        let fields: Vec<String> = DEFAULT_JIRA_FIELDS.iter().map(|f| f.to_string()).collect();
        match self
            .client
            .get_jira_issue_by_key(creds, issue_key, &fields)
            .await
        {
            Ok(issue) => Ok(issue.key == issue_key && issue.fields.project.key == project_key),
            Err(e) if e.is::<NotFound>() => Ok(false),
            Err(e) => Err(e),
        }
    }

    async fn remove_issue(
        &self,
        ctx: &SyncContext,
        pending: &PendingChanges<'_>,
        project_key: &str,
        issue_key: &str,
        issues: &mut BTreeSet<String>,
    ) {
        let event = ConnectorEvent::DocumentDeleted {
            sync_run_id: ctx.sync_run_id().to_string(),
            source_id: ctx.source_id().to_string(),
            document_id: jira_document_id(project_key, issue_key),
        };
        let removed = match pending.add(project_key).await {
            Ok(()) => self
                .sdk_client
                .emit_event(ctx.sync_run_id(), ctx.source_id(), event)
                .await
                .map_err(Into::into),
            Err(e) => Err(e),
        };
        match removed {
            Ok(()) => {
                issues.remove(issue_key);
            }
            Err(e) => error!("Failed to remove issue {}: {:#}", issue_key, e),
        }
    }

    async fn fields(
        &self,
        creds: &AtlassianCredentials,
        projects: &HashMap<String, ProjectAccess>,
    ) -> Vec<String> {
        let mut fields: BTreeSet<String> =
            DEFAULT_JIRA_FIELDS.iter().map(|s| s.to_string()).collect();
        for access in projects.values() {
            fields.extend(access.permission_fields().map(str::to_string));
        }
        match self.client.get_jira_fields(creds).await {
            Ok(all) => fields.extend(all.into_iter().filter(|f| f.custom).map(|f| f.id)),
            Err(e) => warn!("Failed to fetch custom fields, using defaults only: {}", e),
        }
        fields.into_iter().collect()
    }

    #[allow(clippy::too_many_arguments)]
    async fn index_issues(
        &self,
        creds: &AtlassianCredentials,
        ctx: &SyncContext,
        pending: &PendingChanges<'_>,
        jql: &str,
        fields: &[String],
        reader: &JiraAccessReader<'_>,
        projects: &mut HashMap<String, ProjectAccess>,
        indexed_projects: &HashMap<String, IndexedProject>,
    ) -> Result<SearchOutcome> {
        let mut outcome = SearchOutcome::default();
        let mut next_page_token: Option<String> = None;

        while !ctx.is_cancelled() {
            let response = self
                .client
                .get_jira_issues(creds, jql, PAGE_SIZE, next_page_token.as_deref(), fields)
                .await?;

            let mut issues = Vec::new();
            let mut new: BTreeMap<String, BTreeSet<String>> = BTreeMap::new();
            for issue in response.issues {
                match issue {
                    JiraFoundIssue::Readable(issue) => {
                        let project_key = &issue.fields.project.key;
                        let known = indexed_projects.get(project_key);
                        if projects.contains_key(project_key)
                            && !known.is_some_and(|known| known.issues.contains(&issue.key))
                        {
                            let new = new.entry(project_key.clone()).or_default();
                            new.insert(issue.key.clone());
                        }
                        issues.push(issue);
                    }
                    JiraFoundIssue::Unreadable {
                        key,
                        project_key,
                        error,
                    } => {
                        error!("Jira issue {} has an unknown form: {}", key, error);
                        outcome.failed.entry(project_key).or_default().insert(key);
                    }
                }
            }
            pending.add_new(new).await?;

            let mut processed = 0;
            for mut issue in issues {
                let project_key = issue.fields.project.key.clone();
                let Some(access) = projects.get_mut(&project_key) else {
                    debug!("Skipping issue {} of an unreadable project", issue.key);
                    continue;
                };
                // Without them the issue is still sent, as its readers may have changed.
                let has_all_comments = match self.read_all_comments(creds, &mut issue).await {
                    Ok(()) => true,
                    Err(e) => {
                        warn!("Failed to read all comments of {}: {:#}", issue.key, e);
                        false
                    }
                };
                match self.index_issue(creds, ctx, &issue, reader, access).await {
                    Ok(complete) => {
                        processed += 1;
                        if !complete || !has_all_comments {
                            let failed = outcome.failed.entry(project_key.clone()).or_default();
                            failed.insert(issue.key.clone());
                        }
                        outcome
                            .sent
                            .entry(project_key)
                            .or_default()
                            .insert(issue.key);
                    }
                    Err(e) => {
                        error!("Failed to index JIRA issue {}: {:#}", issue.key, e);
                        let failed = outcome.failed.entry(project_key).or_default();
                        failed.insert(issue.key);
                    }
                }
            }
            outcome.issues_processed += processed;
            if let Err(e) = self
                .sdk_client
                .increment_scanned(ctx.sync_run_id(), processed as i32)
                .await
            {
                error!("Failed to increment scanned count: {}", e);
            }

            next_page_token = response.next_page_token;
            if response.is_last || next_page_token.is_none() {
                break;
            }
        }
        Ok(outcome)
    }

    async fn read_all_comments(
        &self,
        creds: &AtlassianCredentials,
        issue: &mut JiraIssue,
    ) -> Result<()> {
        let Some(found) = &mut issue.fields.comment else {
            return Ok(());
        };
        if !found.may_be_cut() {
            return Ok(());
        }
        let mut comments = Vec::new();
        loop {
            let page = self
                .client
                .get_jira_comments(creds, &issue.key, comments.len())
                .await?;
            let is_last = page.comments.is_empty();
            comments.extend(page.comments);
            if is_last || comments.len() >= page.total as usize {
                found.comments = comments;
                return Ok(());
            }
        }
    }

    /// Returns whether everyone who can see the issue in Jira was included.
    async fn index_issue(
        &self,
        creds: &AtlassianCredentials,
        ctx: &SyncContext,
        issue: &JiraIssue,
        reader: &JiraAccessReader<'_>,
        access: &mut ProjectAccess,
    ) -> Result<bool> {
        let content = issue.to_document_content();
        if content.is_empty() {
            debug!("Skipping issue {} without content", issue.key);
            return Ok(true);
        }
        let issue_access = reader.issue_access(access, issue).await?;
        let content_id = self
            .sdk_client
            .store_content(ctx.sync_run_id(), &content)
            .await?;
        let event = issue.to_connector_event(
            ctx.sync_run_id().to_string(),
            ctx.source_id().to_string(),
            &creds.site_base(),
            content_id,
            issue_access.permissions,
        );
        self.sdk_client
            .emit_event(ctx.sync_run_id(), ctx.source_id(), event)
            .await?;
        Ok(issue_access.complete)
    }
}
