use anyhow::{Context, Result, anyhow};
use chrono::Utc;
use omni_connector_sdk::{
    ActionResponse, SdkClient, ServiceCredential, Source, SyncContext, SyncType,
};
use serde::Serialize;
use serde_json::json;
use std::sync::Arc;
use tracing::{debug, info, warn};

use crate::auth::{AuthManager, CredentialValidator};
use crate::client::{AtlassianApi, NotFound, Refused};
use crate::confluence::ConfluenceProcessor;
use crate::jira::JiraProcessor;
use crate::models::{AtlassianSyncCheckpoint, ConfluenceSourceConfig, JiraSourceConfig};
use crate::pending::{PendingChanges, save_reader_count};
use crate::user_resolver::{AtlassianProduct, UserResolver, read_user_directory};

/// Which of the entered credentials Atlassian doesn't accept.
#[derive(Debug, Clone, Copy, Serialize)]
#[serde(rename_all = "snake_case")]
enum RejectedCredential {
    ServiceAccountToken,
    OrganizationKey,
    /// The service account isn't a Jira administrator.
    JiraAdministration,
}

fn is_rejection(error: &anyhow::Error) -> bool {
    error.is::<Refused>() || error.is::<NotFound>()
}

fn rejected(credential: RejectedCredential) -> ActionResponse {
    warn!("Atlassian didn't accept the {:?}", credential);
    ActionResponse::success(json!({"authenticated": false, "rejected": credential}))
}

pub struct SyncManager {
    pub sdk_client: SdkClient,
    validator: Arc<dyn CredentialValidator>,
    client: Arc<dyn AtlassianApi>,
}

impl SyncManager {
    pub fn new(sdk_client: SdkClient) -> Self {
        let client: Arc<dyn AtlassianApi> = Arc::new(crate::client::AtlassianClient::new());
        Self::with_client(client, sdk_client)
    }

    pub fn with_client(client: Arc<dyn AtlassianApi>, sdk_client: SdkClient) -> Self {
        Self {
            sdk_client,
            validator: Arc::new(AuthManager::new()),
            client,
        }
    }

    pub fn with_validator(mut self, validator: Arc<dyn CredentialValidator>) -> Self {
        self.validator = validator;
        self
    }

    /// Execute a sync driven by the SDK. Delegates lifecycle (complete / fail
    /// / cancel) to the SDK's `SyncContext`: return `Ok(())` for success and
    /// `Err` for failure — the SDK auto-fails on `Err` and the cancel path
    /// below reports `cancelled` explicitly.
    pub async fn run_sync(
        &self,
        _source: Source,
        _credentials: Option<ServiceCredential>,
        state: Option<AtlassianSyncCheckpoint>,
        ctx: SyncContext,
    ) -> Result<()> {
        let sync_run_id = ctx.sync_run_id().to_string();
        let source_id = ctx.source_id().to_string();

        info!(
            "Starting sync for source: {} (sync_run_id: {})",
            source_id, sync_run_id
        );

        let outcome = self.run_sync_inner(&source_id, &ctx, state).await;

        match outcome {
            Ok(Some(_total_processed)) => {
                ctx.complete().await?;
                Ok(())
            }
            // Cancelled mid-flight: report `cancelled` rather than `failed`.
            Ok(None) => {
                info!("Sync {} was cancelled", sync_run_id);
                ctx.cancel().await?;
                Ok(())
            }
            Err(e) => Err(e),
        }
    }

    /// Inner sync body. Returns `Ok(None)` if the sync was cancelled
    /// mid-flight, distinct from a successful completion or a hard failure.
    async fn run_sync_inner(
        &self,
        source_id: &str,
        ctx: &SyncContext,
        state: Option<AtlassianSyncCheckpoint>,
    ) -> Result<Option<u32>> {
        let source = self
            .sdk_client
            .get_source(source_id)
            .await
            .context("Failed to fetch source via SDK")?;

        if !source.is_active {
            return Err(anyhow!("Source is not active: {}", source_id));
        }

        let product = match source.source_type.as_str() {
            "confluence" => AtlassianProduct::Confluence,
            "jira" => AtlassianProduct::Jira,
            other => {
                return Err(anyhow!(
                    "Invalid source type for Atlassian connector: {:?}",
                    other
                ));
            }
        };
        let source_type = source.source_type.clone();
        let config = source.config.clone();
        let filters = match product {
            AtlassianProduct::Confluence => {
                serde_json::from_value::<ConfluenceSourceConfig>(config).map(|c| c.space_filters)
            }
            AtlassianProduct::Jira => {
                serde_json::from_value::<JiraSourceConfig>(config).map(|c| c.project_filters)
            }
        }
        .context("The source's settings have an unknown form")?
        .filter(|filters| !filters.is_empty());

        let service_creds = self.get_service_credentials(source_id).await?;
        let (domain, sa_token, org_id, org_admin_api_key) =
            self.extract_atlassian_credentials(&service_creds)?;

        debug!("Validating Atlassian credentials...");
        let mut credentials = self
            .validator
            .validate_credentials(&domain, &sa_token, Some(source_type.as_str()))
            .await?;
        if let (Some(org), Some(key)) = (org_id, org_admin_api_key) {
            credentials = credentials.with_org_admin(org, key);
        }
        debug!(
            "Successfully validated Atlassian credentials (org_admin configured: {}).",
            credentials.has_org_admin()
        );

        let user_directory = read_user_directory(self.client.as_ref(), &credentials).await?;
        let organization_key_refused = user_directory.is_none();
        let user_resolver = Arc::new(UserResolver::new(
            self.client.clone(),
            product,
            user_directory.unwrap_or_default(),
        ));

        let existing_checkpoint = state.unwrap_or_default();
        let resumed = existing_checkpoint.sync_run_id.as_deref() == Some(ctx.sync_run_id());
        let first_sync = existing_checkpoint.has_nothing_indexed();
        let full_sync = ctx.sync_mode() == SyncType::Full && !resumed;
        let sync_start = Utc::now();
        let last_sync = existing_checkpoint
            .last_successful_sync_at
            .unwrap_or_else(|| sync_start - chrono::Duration::hours(24));

        // The SDK server constructs its own SdkClient for the SyncContext, so
        // emit/flush must go through `ctx.sdk_client()` — using a different
        // SdkClient instance would buffer events on a client whose buffer
        // ctx.complete()/ctx.save_checkpoint() never flush, stranding
        // events at end-of-sync.
        let sync_sdk_client = ctx.sdk_client().clone();

        info!(
            "Performing {} {} sync for source: {}",
            if full_sync { "full" } else { "incremental" },
            source_type,
            source.name
        );
        let mut new_checkpoint = AtlassianSyncCheckpoint {
            last_successful_sync_at: Some(sync_start),
            sync_run_id: Some(ctx.sync_run_id().to_string()),
            ..Default::default()
        };
        let mut pending =
            PendingChanges::load(ctx, existing_checkpoint.sync_run_id.as_deref()).await?;
        // Later syncs send only changes, or everything again in a full sync,
        // where finished spaces can't be told apart from the previous state.
        if first_sync || resumed {
            pending = pending.with_resume_points(AtlassianSyncCheckpoint {
                last_successful_sync_at: existing_checkpoint
                    .last_successful_sync_at
                    .or(Some(sync_start)),
                ..new_checkpoint.clone()
            });
        }
        let total_processed = match product {
            AtlassianProduct::Confluence => {
                let processor = ConfluenceProcessor::new(
                    self.client.clone(),
                    sync_sdk_client.clone(),
                    user_resolver.clone(),
                );
                let Some(result) = processor
                    .sync_spaces(
                        &credentials,
                        ctx,
                        &pending,
                        filters.as_deref(),
                        existing_checkpoint.indexed_pages(),
                        full_sync,
                    )
                    .await?
                else {
                    return Ok(None);
                };
                new_checkpoint.confluence_pages = result.indexed_pages;
                result.pages_processed
            }
            AtlassianProduct::Jira => {
                let processor = JiraProcessor::new(
                    self.client.clone(),
                    sync_sdk_client.clone(),
                    user_resolver.clone(),
                );
                let Some(result) = processor
                    .sync_projects(
                        &credentials,
                        ctx,
                        &pending,
                        filters.as_deref(),
                        existing_checkpoint.jira_projects,
                        last_sync,
                        full_sync,
                    )
                    .await?
                else {
                    return Ok(None);
                };
                new_checkpoint.jira_projects = result.indexed_projects;
                result.issues_processed
            }
        };

        if ctx.is_cancelled() {
            return Ok(None);
        }

        info!(
            "Sync completed for source {}: {} documents processed",
            source.name, total_processed
        );

        let readers = user_resolver.reader_count(organization_key_refused);
        if readers.hidden_emails > 0 {
            warn!(
                "{} of {} people with access can't be matched because Atlassian hides their email",
                readers.hidden_emails, readers.total
            );
        }
        if let Err(e) = save_reader_count(ctx, readers).await {
            warn!("Failed to save how many people were matched: {:#}", e);
        }

        ctx.save_checkpoint(serde_json::to_value(new_checkpoint)?)
            .await?;

        Ok(Some(total_processed))
    }

    async fn get_service_credentials(&self, source_id: &str) -> Result<ServiceCredential> {
        let creds = self
            .sdk_client
            .get_credentials(source_id)
            .await
            .context("Failed to fetch credentials via SDK")?;

        if creds.provider != "atlassian" {
            return Err(anyhow::anyhow!(
                "Expected Atlassian credentials for source {}, found {:?}",
                source_id,
                creds.provider
            ));
        }

        Ok(creds)
    }

    fn extract_atlassian_credentials(
        &self,
        creds: &ServiceCredential,
    ) -> Result<(String, String, Option<String>, Option<String>)> {
        let domain = creds
            .config
            .get("domain")
            .and_then(|v| v.as_str())
            .ok_or_else(|| anyhow::anyhow!("Missing domain in service credentials config"))?
            .to_string();

        let sa_token = creds
            .credentials
            .get("sa_token")
            .and_then(|v| v.as_str())
            .ok_or_else(|| anyhow::anyhow!("Missing sa_token in service credentials"))?
            .to_string();

        // Optional: organization-admin credentials enable the org-admin
        // identity-resolution path. When absent the connector falls back to
        // the per-site bulk-user API for accountId → email resolution.
        let org_id = creds
            .config
            .get("org_id")
            .and_then(|v| v.as_str())
            .map(|s| s.to_string());
        let org_admin_api_key = creds
            .credentials
            .get("org_admin_api_key")
            .and_then(|v| v.as_str())
            .map(|s| s.to_string());

        Ok((domain, sa_token, org_id, org_admin_api_key))
    }

    /// Whether Atlassian accepts the credentials. The token only has to open Jira
    /// or Confluence: setup adds both apps, but a site may have only one. Fails
    /// if Atlassian can't tell right now.
    pub async fn check_credentials(&self, creds: &ServiceCredential) -> Result<ActionResponse> {
        let (domain, sa_token, org_id, org_admin_api_key) =
            self.extract_atlassian_credentials(creds)?;
        let mut accepted = None;
        let mut errors = Vec::new();
        for app in ["jira", "confluence"] {
            match self
                .validator
                .validate_credentials(&domain, &sa_token, Some(app))
                .await
            {
                Ok(credentials) => {
                    accepted = Some((app, credentials));
                    break;
                }
                Err(e) => errors.push(e),
            }
        }
        let Some((app, mut credentials)) = accepted else {
            if let Some(unclear) = errors.iter().position(|e| !is_rejection(e)) {
                return Err(errors.swap_remove(unclear));
            }
            return Ok(rejected(RejectedCredential::ServiceAccountToken));
        };
        if let (Some(org), Some(key)) = (org_id, org_admin_api_key) {
            credentials = credentials.with_org_admin(org, key);
        }
        if app == "jira" {
            match self.client.get_jira_application_roles(&credentials).await {
                Ok(_) => {}
                Err(e) if is_rejection(&e) => {
                    return Ok(rejected(RejectedCredential::JiraAdministration));
                }
                Err(e) => return Err(e),
            }
        }
        match self.client.check_org_user_directory(&credentials).await {
            Ok(()) => Ok(ActionResponse::success(json!({"authenticated": true}))),
            Err(e) if is_rejection(&e) => Ok(rejected(RejectedCredential::OrganizationKey)),
            Err(e) => Err(e),
        }
    }
}
