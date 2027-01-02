use anyhow::{Result, anyhow};
use chrono::DateTime;
use omni_connector_sdk::DocumentAttributes;
use omni_connector_sdk::{ConnectorEvent, DocumentMetadata, DocumentPermissions};
use serde::{Deserialize, Deserializer, Serialize};
use serde_json::json;
use std::collections::{BTreeMap, BTreeSet, HashMap};
use time::OffsetDateTime;

// ============================================================================
// Atlassian Models
// ============================================================================

#[derive(Debug, Clone, Serialize, Deserialize, Default)]
pub struct ConfluenceSourceConfig {
    #[serde(default)]
    pub space_filters: Option<Vec<String>>,
}

#[derive(Debug, Clone, Serialize, Deserialize, Default)]
pub struct JiraSourceConfig {
    #[serde(default)]
    pub project_filters: Option<Vec<String>>,
}

#[derive(Debug, Clone, Copy, Serialize, Deserialize, PartialEq, Hash)]
#[serde(rename_all = "snake_case")]
pub enum ConfluencePageStatus {
    Current,
    Draft,
    Archived,
    Historical,
    Trashed,
    Deleted,
    Any,
    #[serde(other)]
    Unknown,
}

#[derive(Debug, Clone, Copy, Serialize, Deserialize, PartialEq, Eq, Hash)]
#[serde(rename_all = "snake_case")]
pub enum ConfluenceContentType {
    Page,
    Whiteboard,
    Database,
    Embed,
    Folder,
}

impl ConfluenceContentType {
    /// Path segment of this content type in the v2 API.
    pub fn api_path(&self) -> &'static str {
        match self {
            Self::Page => "pages",
            Self::Whiteboard => "whiteboards",
            Self::Database => "databases",
            Self::Embed => "embeds",
            Self::Folder => "folders",
        }
    }
}

/// An item in a space's content tree. Ids are unique across content types.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct ConfluenceContentRef {
    pub content_type: ConfluenceContentType,
    pub id: String,
}

/// The tree position of any v2 content item (page, folder, whiteboard...).
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct ConfluenceContentParent {
    #[serde(rename = "parentId")]
    pub parent_id: Option<String>,
    #[serde(
        rename = "parentType",
        default,
        deserialize_with = "known_content_type"
    )]
    pub parent_type: Option<ConfluenceContentType>,
}

/// Tells a field that is null from one that is missing.
fn present<'de, T: Deserialize<'de>, D: Deserializer<'de>>(
    deserializer: D,
) -> Result<Option<T>, D::Error> {
    T::deserialize(deserializer).map(Some)
}

/// A parent of a type we don't know only affects the content below it, which
/// then has unknown readers. It shouldn't make the whole list unreadable.
fn known_content_type<'de, D: Deserializer<'de>>(
    deserializer: D,
) -> Result<Option<ConfluenceContentType>, D::Error> {
    let name = Option::<serde_json::Value>::deserialize(deserializer)?;
    Ok(name.and_then(|name| serde_json::from_value(name).ok()))
}

impl ConfluenceContentParent {
    pub fn to_ref(&self) -> Result<Option<ConfluenceContentRef>> {
        match (&self.parent_id, self.parent_type) {
            (None, _) => Ok(None),
            (Some(id), Some(content_type)) => Ok(Some(ConfluenceContentRef {
                content_type,
                id: id.clone(),
            })),
            (Some(id), None) => Err(anyhow!("Parent {} has no content type", id)),
        }
    }
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Hash)]
pub struct ConfluencePageLinks {
    pub webui: String,
    pub editui: String,
    pub tinyui: String,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct ConfluencePage {
    pub id: String,
    pub status: ConfluencePageStatus,
    pub title: String,
    #[serde(rename = "spaceId")]
    pub space_id: String,
    #[serde(rename = "parentId")]
    pub parent_id: Option<String>,
    #[serde(
        rename = "parentType",
        default,
        deserialize_with = "known_content_type"
    )]
    pub parent_type: Option<ConfluenceContentType>,
    pub position: Option<i32>,
    #[serde(rename = "authorId")]
    pub author_id: String,
    #[serde(rename = "ownerId")]
    pub owner_id: Option<String>,
    #[serde(rename = "lastOwnerId")]
    pub last_owner_id: Option<String>,
    pub subtype: Option<String>,
    #[serde(rename = "createdAt", with = "time::serde::rfc3339")]
    pub created_at: OffsetDateTime,
    pub version: ConfluenceVersion,
    pub body: Option<ConfluencePageBody>,
    #[serde(rename = "_links")]
    pub links: ConfluencePageLinks,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct ConfluenceSpace {
    pub id: String,
    pub key: String,
    pub name: String,
    pub r#type: String, // global, personal
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct ConfluenceVersion {
    #[serde(rename = "createdAt", with = "time::serde::rfc3339")]
    pub created_at: OffsetDateTime,
    pub message: String,
    pub number: i32,
    #[serde(rename = "minorEdit")]
    pub minor_edit: bool,
    #[serde(rename = "authorId")]
    pub author_id: String,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct ConfluenceUser {
    #[serde(rename = "type")]
    pub user_type: String,
    #[serde(rename = "accountId")]
    pub account_id: String,
    #[serde(rename = "displayName")]
    pub display_name: String,
    pub email: Option<String>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct ConfluencePageBody {
    pub storage: Option<ConfluenceContent>,
    pub atlas_doc_format: Option<ConfluenceContent>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct ConfluenceContent {
    pub value: String,
    pub representation: String, // storage, view, export_view
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct ConfluenceAncestor {
    pub id: String,
    pub title: String,
    pub r#type: String,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct ConfluenceLinks {
    #[serde(rename = "webui")]
    pub web_ui: String,
    #[serde(rename = "self")]
    pub self_link: String,
}

#[derive(Debug, Serialize, Deserialize)]
pub struct ConfluenceGetPagesResponse {
    pub results: Vec<ConfluencePage>,
    #[serde(rename = "_links")]
    pub links: Option<ConfluenceResponseLinks>,
}

#[derive(Debug, Serialize, Deserialize)]
pub struct ConfluenceGetSpacesResponse {
    pub results: Vec<ConfluenceSpace>,
    #[serde(rename = "_links")]
    pub links: Option<ConfluenceResponseLinks>,
}

#[derive(Debug, Serialize, Deserialize)]
pub struct ConfluenceResponseLinks {
    pub next: Option<String>,
}

impl ConfluenceResponseLinks {
    /// The cursor inside the `next` link. The link itself is relative to the
    /// site, which service account tokens can't call; only the API gateway
    /// accepts them.
    pub fn next_cursor(&self) -> Result<Option<String>> {
        let Some(next) = &self.next else {
            return Ok(None);
        };
        let query = next.split_once('?').map(|(_, query)| query);
        let cursor = query
            .into_iter()
            .flat_map(|query| query.split('&'))
            .find_map(|pair| pair.strip_prefix("cursor="))
            .ok_or_else(|| anyhow!("Next page link has no cursor: {}", next))?;
        Ok(Some(urlencoding::decode(cursor)?.into_owned()))
    }
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct JiraIssue {
    pub id: String,
    pub key: String,
    #[serde(rename = "self")]
    pub self_url: String,
    pub fields: JiraFields,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct JiraFields {
    pub summary: String,
    pub description: Option<JiraDescription>,
    pub issuetype: JiraIssueType,
    pub status: JiraStatus,
    pub priority: Option<JiraPriority>,
    pub assignee: Option<JiraUser>,
    pub reporter: Option<JiraUser>,
    pub creator: Option<JiraUser>,
    pub project: JiraProject,
    pub created: String,
    pub updated: String,
    pub labels: Option<Vec<String>>,
    pub comment: Option<JiraComments>,
    pub components: Option<Vec<JiraComponent>>,
    /// Issue-level security: when set, restricts the issue's read access to
    /// the holders of the named security level, narrowing the project's
    /// permission scheme grants. None if Jira left the field out, which says
    /// nothing about the level.
    #[serde(default, deserialize_with = "present")]
    pub security: Option<Option<JiraSecurityLevel>>,
    /// Team-managed projects restrict an issue to project roles here instead
    /// of through a security level.
    #[serde(default)]
    pub issuerestriction: Option<JiraIssueRestriction>,
    /// Captures custom fields (customfield_XXXXX) and any other unknown fields
    #[serde(flatten)]
    pub extra_fields: HashMap<String, serde_json::Value>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct JiraSecurityLevel {
    pub id: String,
    #[serde(default)]
    pub name: Option<String>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct JiraIssueRestriction {
    /// Holder kind (`projectrole`) → the holders the issue is restricted to.
    #[serde(default)]
    pub issuerestrictions: HashMap<String, Vec<JiraIssueRestrictionHolder>>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct JiraIssueRestrictionHolder {
    pub id: String,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct JiraDescription {
    pub content: Vec<JiraContent>,
    #[serde(rename = "type")]
    pub content_type: String,
    pub version: i32,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct JiraContent {
    #[serde(rename = "type")]
    pub content_type: String,
    pub content: Option<Vec<JiraContent>>,
    pub text: Option<String>,
    pub attrs: Option<serde_json::Value>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct JiraIssueType {
    pub id: String,
    pub name: String,
    #[serde(rename = "iconUrl")]
    pub icon_url: Option<String>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct JiraStatus {
    pub id: String,
    pub name: String,
    #[serde(rename = "statusCategory")]
    pub status_category: JiraStatusCategory,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct JiraStatusCategory {
    pub id: i32,
    pub name: String,
    pub key: String,
    #[serde(rename = "colorName")]
    pub color_name: String,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct JiraPriority {
    pub id: String,
    pub name: String,
    #[serde(rename = "iconUrl")]
    pub icon_url: Option<String>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct JiraUser {
    #[serde(rename = "accountId")]
    pub account_id: String,
    #[serde(rename = "displayName")]
    pub display_name: String,
    #[serde(rename = "emailAddress")]
    pub email_address: Option<String>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct JiraProject {
    pub id: String,
    pub key: String,
    pub name: String,
    #[serde(rename = "avatarUrls")]
    pub avatar_urls: Option<serde_json::Value>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct JiraComments {
    pub comments: Vec<JiraComment>,
    pub total: i32,
}

/// Jira's issue search returns no more comments than this for an issue.
const MAX_COMMENTS_IN_SEARCH: usize = 20;

impl JiraComments {
    /// Whether the issue can have more comments than the search returned.
    pub fn may_be_cut(&self) -> bool {
        let found = self.comments.len();
        found >= MAX_COMMENTS_IN_SEARCH || self.total as usize > found
    }
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct JiraComment {
    pub id: String,
    /// Missing if the account was deleted.
    #[serde(default)]
    pub author: Option<JiraUser>,
    pub body: JiraDescription,
    pub created: String,
    pub updated: String,
    /// Set when only one group or project role may read the comment.
    #[serde(default)]
    pub visibility: Option<JiraCommentVisibility>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct JiraCommentVisibility {
    #[serde(rename = "type")]
    pub visibility_type: String,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct JiraComponent {
    pub id: String,
    pub name: String,
    pub description: Option<String>,
}

/// Structured attributes for JIRA issues, used for filtering and faceting.
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct JiraIssueAttributes {
    pub issue_key: String,
    pub issue_type: String,
    pub status: String,
    pub status_category: String,
    pub project_key: String,
    pub project_name: String,
    pub priority: Option<String>,
    pub assignee: Option<String>,
    pub assignee_email: Option<String>,
    pub reporter: Option<String>,
    pub reporter_email: Option<String>,
    pub labels: Vec<String>,
    pub components: Vec<String>,
    #[serde(flatten)]
    pub custom_fields: HashMap<String, serde_json::Value>,
}

impl JiraIssueAttributes {
    pub fn into_attributes(self) -> DocumentAttributes {
        let mut attrs = HashMap::new();
        attrs.insert("issue_key".into(), json!(self.issue_key));
        attrs.insert("issue_type".into(), json!(self.issue_type));
        attrs.insert("status".into(), json!(self.status));
        attrs.insert("status_category".into(), json!(self.status_category));
        attrs.insert("project_key".into(), json!(self.project_key));
        attrs.insert("project_name".into(), json!(self.project_name));
        if let Some(priority) = self.priority {
            attrs.insert("priority".into(), json!(priority));
        }
        if let Some(assignee) = self.assignee {
            attrs.insert("assignee".into(), json!(assignee));
        }
        if let Some(email) = self.assignee_email {
            attrs.insert("assignee_email".into(), json!(email));
        }
        if let Some(reporter) = self.reporter {
            attrs.insert("reporter".into(), json!(reporter));
        }
        if let Some(email) = self.reporter_email {
            attrs.insert("reporter_email".into(), json!(email));
        }
        if !self.labels.is_empty() {
            attrs.insert("labels".into(), json!(self.labels));
        }
        if !self.components.is_empty() {
            attrs.insert("components".into(), json!(self.components));
        }
        for (key, value) in self.custom_fields {
            if !value.is_null() {
                attrs.insert(key, value);
            }
        }
        attrs
    }
}

/// Structured attributes for Confluence pages, used for filtering and faceting.
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct ConfluencePageAttributes {
    pub space_id: String,
    /// The space's key and name, so that a search can use either.
    pub space: [String; 2],
    pub status: String,
}

impl ConfluencePageAttributes {
    pub fn into_attributes(self) -> DocumentAttributes {
        let mut attrs = HashMap::new();
        attrs.insert("space_id".into(), json!(self.space_id));
        attrs.insert("space".into(), json!(self.space));
        attrs.insert("status".into(), json!(self.status));
        attrs
    }
}

/// An entry of /rest/api/3/project?expand=lead
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct JiraListedProject {
    pub key: String,
    pub name: String,
    #[serde(default)]
    pub lead: Option<JiraActorUser>,
}

/// Value of a user picker field, which holds one user or several.
#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(untagged)]
pub enum JiraUserFieldValue {
    One(JiraActorUser),
    Many(Vec<JiraActorUser>),
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct JiraField {
    pub id: String,
    pub name: String,
    pub custom: bool,
}

// ============================================================================
// Permission Models
// ============================================================================

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct ConfluenceSpacePermission {
    pub id: String,
    pub principal: ConfluencePermissionPrincipal,
    pub operation: ConfluencePermissionOperation,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct ConfluencePermissionPrincipal {
    #[serde(rename = "type")]
    pub principal_type: String, // "user", "group", "access-class" or "anonymous"
    pub id: String,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct ConfluencePermissionOperation {
    pub key: String, // "read", "write", "administer", etc.
    #[serde(rename = "targetType")]
    pub target_type: String, // "space", "page", etc.
}

#[derive(Debug, Serialize, Deserialize)]
pub struct ConfluenceSpacePermissionsResponse {
    pub results: Vec<ConfluenceSpacePermission>,
    #[serde(rename = "_links")]
    pub links: Option<ConfluenceResponseLinks>,
}

// ============================================================================
// Jira Issue Security Schemes
// /rest/api/3/project/{key}/issuesecuritylevelscheme returns the scheme and its levels
// /rest/api/3/issuesecurityschemes/{schemeId}/members returns who each level lets in.
// ============================================================================

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct JiraSecurityScheme {
    pub id: i64,
    pub levels: Vec<JiraSecurityLevel>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct JiraSecurityLevelMembersResponse {
    pub values: Vec<JiraSecurityLevelMember>,
    #[serde(rename = "isLast", default)]
    pub is_last: bool,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct JiraSecurityLevelMember {
    pub holder: JiraPermissionHolder,
}

// ============================================================================
// Jira Permission Scheme (project-level)
// /rest/api/3/project/{key}/permissionscheme?expand=permissions
// ============================================================================

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct JiraPermissionSchemeResponse {
    pub id: i64,
    #[serde(default)]
    pub name: Option<String>,
    #[serde(default)]
    pub permissions: Vec<JiraPermissionGrant>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct JiraPermissionGrant {
    pub id: i64,
    /// Permission key, e.g. `BROWSE_PROJECTS`, `EDIT_ISSUES`.
    pub permission: String,
    pub holder: JiraPermissionHolder,
}

/// Holder of a permission grant or a member of an issue security level.
/// `holder_type` is one of `user`, `group`, `projectRole`, `anyone`,
/// `applicationRole`, `assignee`, `reporter`, `projectLead`,
/// `userCustomField`, `groupCustomField`, `sd.customer.portal.only`.
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct JiraPermissionHolder {
    #[serde(rename = "type")]
    pub holder_type: String,
    /// The group name for groups, otherwise the same as `value`.
    #[serde(default)]
    pub parameter: Option<String>,
    /// groupId, accountId, role id, custom field id or application name.
    #[serde(default)]
    pub value: Option<String>,
    /// Security level members name the user here instead of in `value`.
    #[serde(default)]
    pub user: Option<JiraActorUser>,
}

impl JiraPermissionHolder {
    pub fn identifier(&self) -> Option<&str> {
        self.value.as_deref().or(self.parameter.as_deref())
    }
}

/// /rest/api/3/applicationrole: the groups whose members can use a Jira product.
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct JiraApplicationRole {
    pub key: String,
    pub name: String,
    #[serde(rename = "groupDetails")]
    pub group_details: Vec<JiraGroupRef>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct JiraGroupRef {
    #[serde(rename = "groupId")]
    pub group_id: String,
    pub name: String,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct JiraRoleActorsResponse {
    pub name: String,
    pub actors: Vec<JiraRoleActor>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct JiraRoleActor {
    #[serde(rename = "displayName")]
    pub display_name: String,
    #[serde(rename = "type")]
    pub actor_type: String, // "atlassian-user-role-actor" or "atlassian-group-role-actor"
    pub name: Option<String>,
    #[serde(rename = "actorUser")]
    pub actor_user: Option<JiraActorUser>,
    #[serde(rename = "actorGroup")]
    pub actor_group: Option<JiraActorGroup>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct JiraActorUser {
    #[serde(rename = "accountId")]
    pub account_id: String,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct JiraActorGroup {
    pub name: String,
    #[serde(rename = "displayName")]
    pub display_name: String,
    #[serde(rename = "groupId")]
    pub group_id: Option<String>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct AtlassianUserBulkResponse {
    pub values: Vec<AtlassianUserBulkItem>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct AtlassianUserBulkItem {
    #[serde(rename = "accountId")]
    pub account_id: String,
    #[serde(rename = "emailAddress")]
    pub email_address: Option<String>,
    #[serde(rename = "displayName")]
    pub display_name: Option<String>,
    /// "atlassian" for people, "app" for apps and service accounts.
    #[serde(rename = "accountType")]
    pub account_type: Option<String>,
    pub active: Option<bool>,
}

#[derive(Debug, Clone, Deserialize)]
pub struct ConfluenceUserBulkResponse {
    pub results: Vec<ConfluenceUserBulkItem>,
}

#[derive(Debug, Clone, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct ConfluenceUserBulkItem {
    pub account_id: String,
    /// Empty if the person hides it.
    pub email: Option<String>,
    pub display_name: Option<String>,
    pub account_type: Option<String>,
    pub account_status: Option<String>,
}

impl From<ConfluenceUserBulkItem> for AtlassianUserBulkItem {
    fn from(user: ConfluenceUserBulkItem) -> Self {
        Self {
            account_id: user.account_id,
            email_address: user.email.filter(|email| !email.is_empty()),
            display_name: user.display_name,
            account_type: user.account_type,
            active: user.account_status.map(|status| status == "active"),
        }
    }
}

impl AtlassianUserBulkItem {
    pub fn is_person(&self) -> bool {
        self.account_type.as_deref() == Some("atlassian")
    }
}

#[derive(Debug, Serialize, Deserialize)]
pub struct ConfluenceGroupMembersResponse {
    pub results: Vec<ConfluenceGroupMember>,
    pub limit: i64,
}

/// Everyone with a given level of access to Confluence, whichever groups they
/// have it through. Spaces name these as principals of type "access-class".
#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash)]
pub enum ConfluenceAccessClass {
    LicensedUsers,
    ProductAdmins,
}

impl ConfluenceAccessClass {
    pub fn from_principal_id(id: &str) -> Option<Self> {
        match id {
            "ALL_LICENSED_USERS" => Some(Self::LicensedUsers),
            "ALL_PRODUCT_ADMINS" => Some(Self::ProductAdmins),
            _ => None,
        }
    }

    /// The `accessType` that lists the groups giving this access.
    pub fn access_type(self) -> &'static str {
        match self {
            Self::LicensedUsers => "user",
            Self::ProductAdmins => "admin",
        }
    }
}

#[derive(Debug, Serialize, Deserialize)]
pub struct ConfluenceGroupsResponse {
    pub results: Vec<ConfluenceGroup>,
    pub limit: i64,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct ConfluenceGroup {
    pub id: String,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct ConfluenceGroupMember {
    #[serde(rename = "accountId")]
    pub account_id: String,
}

#[derive(Debug, Serialize, Deserialize)]
pub struct JiraGroupMembersResponse {
    pub values: Vec<JiraGroupMember>,
    #[serde(rename = "isLast", default)]
    pub is_last: bool,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct JiraGroupMember {
    #[serde(rename = "accountId")]
    pub account_id: String,
}

// ============================================================================
// Confluence Content Restrictions
// /api/v2/{pages|folders|...}/{id}/restriction-state and /permissions describe one item
// /rest/api/content/search?expand=restrictions.read... describes many pages at once
// ============================================================================

#[derive(Debug, Clone, Copy, Serialize, Deserialize, PartialEq, Eq)]
#[serde(rename_all = "SCREAMING_SNAKE_CASE")]
pub enum ConfluenceRestrictionState {
    Open,
    EditRestricted,
    ViewRestricted,
}

#[derive(Debug, Serialize, Deserialize)]
pub struct ConfluenceRestrictionStateResponse {
    pub state: ConfluenceRestrictionState,
}

#[derive(Debug, Clone, Copy, Serialize, Deserialize, PartialEq, Eq)]
#[serde(rename_all = "lowercase")]
pub enum ConfluenceContentPrincipalType {
    User,
    Group,
}

#[derive(Debug, Serialize, Deserialize)]
pub struct ConfluenceContentPrincipal {
    #[serde(rename = "principalType")]
    pub principal_type: ConfluenceContentPrincipalType,
    #[serde(rename = "principalId")]
    pub principal_id: String,
}

#[derive(Debug, Serialize, Deserialize)]
pub struct ConfluenceContentPermission {
    pub principal: ConfluenceContentPrincipal,
}

#[derive(Debug, Serialize, Deserialize)]
pub struct ConfluenceContentPermissionsResponse {
    pub results: Vec<ConfluenceContentPermission>,
    #[serde(rename = "_links")]
    pub links: Option<ConfluenceResponseLinks>,
}

#[derive(Debug, Serialize, Deserialize)]
pub struct ConfluenceRestrictionSearchResponse {
    pub results: Vec<ConfluenceSearchedPage>,
    #[serde(rename = "_links")]
    pub links: Option<ConfluenceResponseLinks>,
}

#[derive(Debug, Serialize, Deserialize)]
pub struct ConfluenceSearchedPage {
    pub id: String,
    pub restrictions: ConfluenceSearchedRestrictions,
}

#[derive(Debug, Serialize, Deserialize)]
pub struct ConfluenceSearchedRestrictions {
    pub read: ConfluenceReadRestriction,
}

#[derive(Debug, Serialize, Deserialize)]
pub struct ConfluenceReadRestriction {
    pub restrictions: ConfluenceRestrictionPrincipals,
}

#[derive(Debug, Serialize, Deserialize)]
pub struct ConfluenceRestrictionPrincipals {
    pub user: ConfluenceRestrictionList<ConfluenceRestrictionUser>,
    pub group: ConfluenceRestrictionList<ConfluenceRestrictionGroup>,
}

#[derive(Debug, Serialize, Deserialize)]
pub struct ConfluenceRestrictionList<T> {
    pub results: Vec<T>,
    pub limit: usize,
}

impl<T> ConfluenceRestrictionList<T> {
    /// A full list may have been cut off at its limit.
    pub fn may_be_cut_off(&self) -> bool {
        self.results.len() >= self.limit
    }
}

#[derive(Debug, Serialize, Deserialize)]
pub struct ConfluenceRestrictionUser {
    #[serde(rename = "accountId")]
    pub account_id: String,
}

#[derive(Debug, Serialize, Deserialize)]
pub struct ConfluenceRestrictionGroup {
    pub id: String,
}

// ============================================================================
// Atlassian Organization Admin API
// api.atlassian.com/admin/v2/orgs/{orgId}/directories/-/users/search
// ============================================================================

#[derive(Debug, Serialize)]
pub struct OrgUserSearch {
    pub limit: u32,
    pub status: [OrgUserStatus; 1],
    #[serde(skip_serializing_if = "Option::is_none")]
    pub cursor: Option<String>,
}

#[derive(Debug, Clone, Copy, Serialize, Deserialize, PartialEq, Eq)]
#[serde(rename_all = "snake_case")]
pub enum OrgUserStatus {
    Active,
    #[serde(other)]
    Inactive,
}

#[derive(Debug, Deserialize)]
pub struct OrgUserSearchResponse {
    pub data: Vec<OrgUser>,
    pub links: Option<OrgPageLinks>,
}

#[derive(Debug, Deserialize)]
pub struct OrgPageLinks {
    /// A cursor, not a URL.
    pub next: Option<String>,
}

#[derive(Debug, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct OrgUser {
    pub account_id: String,
    pub email: Option<String>,
    pub status: OrgUserStatus,
}

impl OrgUserSearchResponse {
    pub fn active_emails(&self) -> impl Iterator<Item = (String, String)> + '_ {
        self.data
            .iter()
            .filter(|user| user.status == OrgUserStatus::Active)
            .filter_map(|user| Some((user.account_id.clone(), user.email.clone()?)))
    }
}

// ============================================================================
// Sync State
// ============================================================================

#[derive(Debug, Clone, Serialize, Deserialize, Default)]
pub struct AtlassianConnectorState {
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub pending: Option<PendingScopes>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub readers: Option<ReaderCount>,
}

/// How many of the people with access in Atlassian the last sync couldn't
/// match to Omni users. Shown on the source's page.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
pub struct ReaderCount {
    pub total: usize,
    pub hidden_emails: usize,
    /// Atlassian didn't accept the organization key.
    #[serde(default)]
    pub organization_key_refused: bool,
}

/// See `PendingChanges`.
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct PendingScopes {
    pub sync_run_id: String,
    /// Confluence space ids or Jira project keys.
    pub scopes: BTreeSet<String>,
    /// Page ids or issue keys that the sync may have added, by scope.
    #[serde(default, skip_serializing_if = "BTreeMap::is_empty")]
    pub new_documents: BTreeMap<String, BTreeSet<String>>,
}

#[derive(Debug, Clone, Serialize, Deserialize, Default)]
pub struct AtlassianSyncCheckpoint {
    #[serde(skip_serializing_if = "Option::is_none")]
    pub last_successful_sync_at: Option<chrono::DateTime<chrono::Utc>>,
    /// The sync that saved this checkpoint.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub sync_run_id: Option<String>,
    /// Confluence page versions by "{space_id}:{page_id}", as older releases
    /// saved them. Read once to learn which pages are indexed.
    #[serde(default, skip_serializing)]
    pub confluence_page_versions: HashMap<String, i32>,
    /// Indexed Confluence pages by "{space_id}:{page_id}".
    #[serde(default, skip_serializing_if = "HashMap::is_empty")]
    pub confluence_pages: HashMap<String, IndexedPage>,
    /// Jira projects with indexed issues, by project key.
    #[serde(default, skip_serializing_if = "HashMap::is_empty")]
    pub jira_projects: HashMap<String, IndexedProject>,
}

impl AtlassianSyncCheckpoint {
    pub fn has_nothing_indexed(&self) -> bool {
        self.confluence_page_versions.is_empty()
            && self.confluence_pages.is_empty()
            && self.jira_projects.is_empty()
    }

    pub fn indexed_pages(&self) -> HashMap<String, IndexedPage> {
        let mut pages: HashMap<String, IndexedPage> = self
            .confluence_page_versions
            .iter()
            .map(|(key, version)| {
                let page = IndexedPage {
                    version: *version,
                    access: None,
                };
                (key.clone(), page)
            })
            .collect();
        pages.extend(self.confluence_pages.clone());
        pages
    }
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
pub struct IndexedPage {
    pub version: i32,
    /// Fingerprint of the permissions the page was indexed with. Changing who
    /// can open a page or its parents doesn't change the page's version.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub access: Option<String>,
}

#[derive(Debug, Clone, Default, Serialize, Deserialize, PartialEq)]
pub struct IndexedProject {
    /// Fingerprint of the project permissions the issues were indexed with.
    /// Changing them doesn't update the issues. None until all issues are
    /// indexed.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub access: Option<String>,
    /// Keys of the issues that may be indexed, to notice when one is gone.
    #[serde(default)]
    pub issues: BTreeSet<String>,
    /// Same for the security levels that depend on the issue, such as one that
    /// lets in the reporter.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub level_access: Option<String>,
    /// Role id combinations that issues of a team-managed project are
    /// restricted to, so their viewers stay current.
    #[serde(default, skip_serializing_if = "BTreeSet::is_empty")]
    pub role_restrictions: BTreeSet<BTreeSet<String>>,
    /// People that issues may list by name, such as an assignee, and whether they
    /// could use Jira. Jira doesn't count a change of that as an update of the
    /// issue.
    #[serde(default, skip_serializing_if = "BTreeMap::is_empty")]
    pub people: BTreeMap<String, bool>,
    /// Keys of issues that couldn't be indexed, or not for everyone who can see
    /// them.
    #[serde(default, skip_serializing_if = "BTreeSet::is_empty")]
    pub retry: BTreeSet<String>,
}

/// Keeps one issue of an unknown form from making the whole search unreadable.
#[derive(Debug, Clone, Deserialize)]
#[serde(try_from = "serde_json::Value")]
pub enum JiraFoundIssue {
    Readable(Box<JiraIssue>),
    Unreadable {
        key: String,
        project_key: String,
        error: String,
    },
}

#[derive(Deserialize)]
struct JiraIssueRef {
    key: String,
    fields: JiraIssueRefFields,
}

#[derive(Deserialize)]
struct JiraIssueRefFields {
    project: JiraProjectRef,
}

#[derive(Deserialize)]
struct JiraProjectRef {
    key: String,
}

impl TryFrom<serde_json::Value> for JiraFoundIssue {
    type Error = serde_json::Error;

    fn try_from(value: serde_json::Value) -> Result<Self, Self::Error> {
        let JiraIssueRef { key, fields } = JiraIssueRef::deserialize(&value)?;
        Ok(match serde_json::from_value(value) {
            Ok(issue) => Self::Readable(Box::new(issue)),
            Err(e) => Self::Unreadable {
                key,
                project_key: fields.project.key,
                error: e.to_string(),
            },
        })
    }
}

#[derive(Debug, Clone, Deserialize)]
pub struct JiraSearchResponse {
    pub issues: Vec<JiraFoundIssue>,
    #[serde(rename = "isLast", default)]
    pub is_last: bool,
    #[serde(rename = "nextPageToken")]
    pub next_page_token: Option<String>,
}

#[derive(Debug, Clone, Deserialize)]
pub struct JiraIssueKeysResponse {
    pub issues: Vec<JiraIssueKey>,
    #[serde(rename = "nextPageToken")]
    pub next_page_token: Option<String>,
}

#[derive(Debug, Clone, Deserialize)]
pub struct JiraIssueKey {
    pub key: String,
}

pub fn jira_document_id(project_key: &str, issue_key: &str) -> String {
    format!("jira_issue_{}_{}", project_key, issue_key)
}

impl ConfluencePage {
    pub fn extract_plain_text(&self) -> String {
        let mut content = String::new();

        if let Some(body) = &self.body {
            if let Some(storage) = &body.storage {
                content = self.strip_html_tags(&storage.value);
            } else if let Some(doc) = &body.atlas_doc_format {
                content = self.strip_html_tags(&doc.value);
            }
        }

        content.trim().to_string()
    }

    fn strip_html_tags(&self, html: &str) -> String {
        let re = regex::Regex::new(r"<[^>]*>").unwrap();
        re.replace_all(html, " ")
            .into_owned()
            .split_whitespace()
            .collect::<Vec<&str>>()
            .join(" ")
    }

    pub fn to_attributes(&self, space: &ConfluenceSpace) -> ConfluencePageAttributes {
        ConfluencePageAttributes {
            space_id: self.space_id.clone(),
            space: [space.key.clone(), space.name.clone()],
            status: format!("{:?}", self.status).to_lowercase(),
        }
    }

    pub fn to_connector_event(
        &self,
        sync_run_id: String,
        source_id: String,
        base_url: &str,
        content_id: String,
        permissions: DocumentPermissions,
        space: &ConfluenceSpace,
        author: Option<String>,
    ) -> ConnectorEvent {
        let document_id = format!("confluence_page_{}_{}", self.space_id, self.id);
        let url = format!("{}/wiki{}", base_url, self.links.webui.clone());
        let path = self.title.clone();

        let mut extra = HashMap::new();
        let mut confluence_extra = HashMap::new();
        confluence_extra.insert("parent_id".to_string(), json!(self.parent_id));
        confluence_extra.insert("version".to_string(), json!(self.version.number));
        extra.insert("confluence".to_string(), json!(confluence_extra));

        let metadata = DocumentMetadata {
            title: Some(self.title.clone()),
            author,
            created_at: Some(self.created_at),
            updated_at: Some(self.version.created_at),
            content_type: Some("page".to_string()),
            mime_type: Some("text/html".to_string()),
            size: Some(self.extract_plain_text().len().to_string()),
            url: Some(url),
            path: Some(path),
            extra: Some(extra),
        };

        let attributes = self.to_attributes(space).into_attributes();

        ConnectorEvent::DocumentCreated {
            sync_run_id,
            source_id,
            document_id,
            content_id,
            metadata,
            permissions,
            attributes: Some(attributes),
        }
    }
}

impl JiraIssue {
    pub fn extract_description_text(&self) -> String {
        self.fields
            .description
            .as_ref()
            .map(|desc| self.extract_text_from_content(&desc.content))
            .unwrap_or_default()
    }

    pub fn extract_comments_text(&self) -> String {
        if let Some(comments) = &self.fields.comment {
            comments
                .comments
                .iter()
                // A document has one audience, so a comment with a narrower one
                // can't be part of it.
                .filter(|comment| comment.visibility.is_none())
                .map(|comment| {
                    let text = self.extract_text_from_content(&comment.body.content);
                    let author = comment.author.as_ref().map(|author| &author.display_name);
                    match author {
                        Some(author) => format!("{} ({}): {}", author, comment.created, text),
                        None => format!("({}): {}", comment.created, text),
                    }
                })
                .collect::<Vec<String>>()
                .join("\n\n")
        } else {
            String::new()
        }
    }

    fn extract_text_from_content(&self, content: &[JiraContent]) -> String {
        let mut text = String::new();

        for item in content {
            if let Some(item_text) = &item.text {
                text.push_str(item_text);
                text.push(' ');
            }

            if let Some(nested_content) = &item.content {
                text.push_str(&self.extract_text_from_content(nested_content));
            }
        }

        text.trim().to_string()
    }

    /// Generate textual content for FTS indexing and embeddings.
    /// Only includes human-written text, NOT structured fields.
    /// Structured fields go in `to_attributes()` for filtering.
    pub fn to_document_content(&self) -> String {
        let mut content = String::new();

        // Summary is the issue title - include it
        content.push_str(&self.fields.summary);
        content.push_str("\n\n");

        // Description is the main textual content
        let description = self.extract_description_text();
        if !description.is_empty() {
            content.push_str(&description);
            content.push_str("\n\n");
        }

        // Comments are user-written text content
        let comments = self.extract_comments_text();
        if !comments.is_empty() {
            content.push_str(&comments);
        }

        content.trim().to_string()
    }

    /// Generate structured attributes for filtering and faceting.
    pub fn to_attributes(&self) -> JiraIssueAttributes {
        JiraIssueAttributes {
            issue_key: self.key.clone(),
            issue_type: self.fields.issuetype.name.clone(),
            status: self.fields.status.name.clone(),
            status_category: self.fields.status.status_category.name.clone(),
            project_key: self.fields.project.key.clone(),
            project_name: self.fields.project.name.clone(),
            priority: self.fields.priority.as_ref().map(|p| p.name.clone()),
            assignee: self
                .fields
                .assignee
                .as_ref()
                .map(|a| a.display_name.clone()),
            assignee_email: self
                .fields
                .assignee
                .as_ref()
                .and_then(|a| a.email_address.clone()),
            reporter: self
                .fields
                .reporter
                .as_ref()
                .map(|r| r.display_name.clone()),
            reporter_email: self
                .fields
                .reporter
                .as_ref()
                .and_then(|r| r.email_address.clone()),
            labels: self.fields.labels.clone().unwrap_or_default(),
            components: self
                .fields
                .components
                .as_ref()
                .map(|c| c.iter().map(|comp| comp.name.clone()).collect())
                .unwrap_or_default(),
            custom_fields: self
                .fields
                .extra_fields
                .iter()
                .filter(|(_, v)| !v.is_null())
                .map(|(k, v)| (k.clone(), v.clone()))
                .collect(),
        }
    }

    pub fn to_connector_event(
        &self,
        sync_run_id: String,
        source_id: String,
        base_url: &str,
        content_id: String,
        permissions: DocumentPermissions,
    ) -> ConnectorEvent {
        let document_id = jira_document_id(&self.fields.project.key, &self.key);

        let created_at = DateTime::parse_from_rfc3339(&self.fields.created)
            .ok()
            .map(|dt| {
                OffsetDateTime::from_unix_timestamp(dt.timestamp())
                    .unwrap_or(OffsetDateTime::UNIX_EPOCH)
            });

        let updated_at = DateTime::parse_from_rfc3339(&self.fields.updated)
            .ok()
            .map(|dt| {
                OffsetDateTime::from_unix_timestamp(dt.timestamp())
                    .unwrap_or(OffsetDateTime::UNIX_EPOCH)
            });

        let mut extra = HashMap::new();
        let mut jira_extra = HashMap::new();
        jira_extra.insert("project_id".to_string(), json!(self.fields.project.id));
        extra.insert("jira".to_string(), json!(jira_extra));

        let url = Some(format!("{}/browse/{}", base_url, self.key));

        let metadata = DocumentMetadata {
            title: Some(format!("{} - {}", self.key, self.fields.summary)),
            author: self.fields.creator.as_ref().map(|c| c.display_name.clone()),
            created_at,
            updated_at,
            content_type: Some("issue".to_string()),
            mime_type: Some("text/plain".to_string()),
            size: Some(self.to_document_content().len().to_string()),
            url,
            path: Some(format!("{}/{}", self.fields.project.name, self.key)),
            extra: Some(extra),
        };

        let attributes = self.to_attributes().into_attributes();

        ConnectorEvent::DocumentCreated {
            sync_run_id,
            source_id,
            document_id,
            content_id,
            metadata,
            permissions,
            attributes: Some(attributes),
        }
    }
}
