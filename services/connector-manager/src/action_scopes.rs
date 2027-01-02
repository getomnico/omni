use std::collections::{HashMap, HashSet};

use serde::Deserialize;
use serde_json::Value;
use shared::models::{
    ActionCredentialScope, ActionDefinition, ActionMode, AuthType, ConnectorManifest,
    IntegrationType, ServiceCredential,
};

#[derive(Debug, Deserialize)]
struct OAuthScopes {
    #[serde(default)]
    scopes: HashMap<String, SourceTypeScopes>,
}

#[derive(Debug, Deserialize)]
struct SourceTypeScopes {
    #[serde(default)]
    read: Vec<String>,
    #[serde(default)]
    write: Vec<String>,
}

/// The OAuth scopes a user's own sign-in needs for this action. This is the
/// only place that decides it: `/connectors` publishes the result, so omni-ai
/// asks for the same scopes that `/action` enforces.
///
/// The action's own declaration wins. An explicit empty list means the
/// connector checks scopes itself. A write action without a declaration needs
/// the scopes that the source type asks for to write but not to read. `None`
/// means there is nothing to compare.
pub fn required_action_scopes(
    manifest: &ConnectorManifest,
    source_type: &str,
    action: &ActionDefinition,
) -> Result<Option<Vec<String>>, serde_json::Error> {
    if action.required_scopes.is_some() {
        return Ok(action.required_scopes.clone());
    }
    if action.mode != ActionMode::Write
        || manifest.integration_type != IntegrationType::Connector
        || action.admin_only
        || action.actor_scoped
        || action.credential_scope == ActionCredentialScope::Org
    {
        return Ok(None);
    }
    let Some(oauth) = &manifest.oauth else {
        return Ok(None);
    };
    let OAuthScopes { mut scopes } = serde_json::from_value(oauth.clone())?;
    let Some(SourceTypeScopes { read, write }) = scopes.remove(source_type) else {
        return Ok(None);
    };
    let write_only: Vec<String> = write
        .into_iter()
        .filter(|scope| !read.contains(scope))
        .collect();
    Ok((!write_only.is_empty()).then_some(write_only))
}

/// What a user's sign-in lacks for an action.
#[derive(Debug, Default, PartialEq, Eq)]
pub struct SignInShortfall {
    /// Every scope the action needs. Empty when the connector names none.
    pub required: Vec<String>,
    pub missing: Vec<String>,
}

/// Whether the user signed in to read only. Omni saves this with the sign-in, because some apps
/// use the same scopes for reading and writing. Older sign-ins have nothing saved.
///
/// Only a user's own OAuth sign-in counts. For a key or token that the organization shares, the
/// admin's "Allow write tools" setting decides.
pub fn signed_in_to_read_only(credential: &ServiceCredential) -> bool {
    credential.user_id.is_some()
        && credential.auth_type == AuthType::OAuth
        && credential.config.get("access").and_then(Value::as_str) == Some("read")
}

/// Set when a write action needs more than the user's own OAuth sign-in allows: write access, or
/// scopes. A credential with no recorded scopes has none.
pub fn write_access_shortfall(
    manifest: &ConnectorManifest,
    source_type: &str,
    action: &ActionDefinition,
    credential: &ServiceCredential,
) -> Result<Option<SignInShortfall>, serde_json::Error> {
    if action.mode != ActionMode::Write
        || credential.user_id.is_none()
        || credential.auth_type != AuthType::OAuth
    {
        return Ok(None);
    }
    let required = required_action_scopes(manifest, source_type, action)?.unwrap_or_default();
    let granted: HashSet<&str> = credential
        .config
        .get("granted_scopes")
        .and_then(|scopes| scopes.as_array())
        .into_iter()
        .flatten()
        .filter_map(|scope| scope.as_str())
        .collect();
    let missing: Vec<String> = required
        .iter()
        .filter(|scope| !granted.contains(scope.as_str()))
        .cloned()
        .collect();
    Ok((signed_in_to_read_only(credential) || !missing.is_empty())
        .then_some(SignInShortfall { required, missing }))
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;
    use time::OffsetDateTime;

    fn read_only(user_id: Option<&str>, auth_type: AuthType, config: Value) -> bool {
        signed_in_to_read_only(&ServiceCredential {
            id: "credential".to_string(),
            source_id: "source".to_string(),
            user_id: user_id.map(str::to_string),
            provider: "remote_mcp".to_string(),
            auth_type,
            principal_email: None,
            credentials: json!({}),
            config,
            expires_at: None,
            last_validated_at: None,
            created_at: OffsetDateTime::now_utc(),
            updated_at: OffsetDateTime::now_utc(),
        })
    }

    #[test]
    fn only_a_users_own_sign_in_can_be_read_only() {
        let read = json!({"access": "read"});
        assert!(read_only(Some("user"), AuthType::OAuth, read.clone()));
        assert!(!read_only(None, AuthType::OAuth, read.clone()));
        assert!(!read_only(Some("user"), AuthType::BearerToken, read));
        assert!(!read_only(
            Some("user"),
            AuthType::OAuth,
            json!({"access": "write"})
        ));
        assert!(!read_only(Some("user"), AuthType::OAuth, json!({})));
    }
}
