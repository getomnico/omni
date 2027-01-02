//! Finds out how users sign in to a remote MCP server.

use crate::remote_mcp::gateway::{
    GatewayError, REMOTE_MCP_CONNECTOR_ID_PREFIX, pinned_http_client_for_url,
    read_limited_response_text, validate_endpoint_for_gateway,
};
use reqwest::{StatusCode, Url, header::WWW_AUTHENTICATE};
use serde_json::{Value as JsonValue, json};
use tracing::debug;

/// The requests that discovery makes. Every address comes from the server, so each one is checked.
pub(super) trait DiscoveryHttp {
    /// The metadata address that the server names when a request has no sign-in.
    async fn challenge(&self, endpoint_url: &str) -> Result<Option<String>, GatewayError>;

    /// The JSON document at an address. `None` means that the server has none there.
    async fn document(&self, url: &str) -> Result<Option<JsonValue>, GatewayError>;

    async fn check_address(&self, url: &str) -> Result<(), GatewayError>;
}

pub(super) struct PinnedHttp;

impl DiscoveryHttp for PinnedHttp {
    async fn challenge(&self, endpoint_url: &str) -> Result<Option<String>, GatewayError> {
        let response = pinned_http_client_for_url(endpoint_url)
            .await?
            .post(endpoint_url)
            .header("accept", "application/json, text/event-stream")
            .json(&json!({
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {
                    "protocolVersion": "2024-11-05",
                    "capabilities": {},
                    "clientInfo": { "name": "omni-connector-manager", "version": env!("CARGO_PKG_VERSION") }
                }
            }))
            .send()
            .await?;
        let status = response.status();
        if status.is_server_error() || status == StatusCode::TOO_MANY_REQUESTS {
            return Err(GatewayError::Protocol(format!(
                "MCP HTTP request failed with status {status}"
            )));
        }
        if !matches!(status, StatusCode::UNAUTHORIZED | StatusCode::FORBIDDEN) {
            return Ok(None);
        }
        Ok(response
            .headers()
            .get_all(WWW_AUTHENTICATE)
            .iter()
            .filter_map(|value| value.to_str().ok())
            .find_map(resource_metadata_url)
            .map(str::to_owned))
    }

    async fn document(&self, url: &str) -> Result<Option<JsonValue>, GatewayError> {
        let response = pinned_http_client_for_url(url)
            .await?
            .get(url)
            .header("accept", "application/json")
            .send()
            .await?;
        let status = response.status();
        if matches!(
            status,
            StatusCode::BAD_REQUEST
                | StatusCode::NOT_FOUND
                | StatusCode::METHOD_NOT_ALLOWED
                | StatusCode::GONE
        ) {
            return Ok(None);
        }
        if !status.is_success() {
            return Err(GatewayError::Protocol(format!(
                "OAuth metadata request failed with status {status}"
            )));
        }
        // Some servers answer every path with a web page.
        Ok(serde_json::from_str(&read_limited_response_text(response).await?).ok())
    }

    async fn check_address(&self, url: &str) -> Result<(), GatewayError> {
        validate_endpoint_for_gateway(url).await
    }
}

/// The `resource_metadata` parameter of a `WWW-Authenticate` header.
fn resource_metadata_url(challenge: &str) -> Option<&str> {
    const NAME: &str = "resource_metadata";
    let (start, _) = challenge.match_indices(NAME).find(|(start, _)| {
        !challenge[..*start].ends_with(|c: char| c.is_ascii_alphanumeric() || "-_".contains(c))
    })?;
    let value = challenge[start + NAME.len()..]
        .trim_start()
        .strip_prefix('=')?
        .trim_start();
    let url = match value.strip_prefix('"') {
        Some(quoted) => quoted.split('"').next()?,
        None => value.split([',', ' ']).next()?,
    };
    (!url.is_empty()).then_some(url)
}

/// Returns `None` when the server doesn't offer OAuth, and an error when that isn't known because
/// a request failed.
pub(super) async fn discover_oauth_metadata(
    http: &impl DiscoveryHttp,
    endpoint_url: &str,
    source_type: &str,
) -> Result<Option<JsonValue>, GatewayError> {
    let endpoint = Url::parse(endpoint_url)
        .map_err(|e| GatewayError::Protocol(format!("invalid endpoint URL: {e}")))?;
    let origin = endpoint.origin().ascii_serialization();
    let mut failure;
    let mut candidates = Vec::new();
    match http.challenge(endpoint_url).await {
        Ok(url) => {
            // The server has OAuth metadata, so not finding it is no answer either.
            failure = url
                .as_ref()
                .map(|url| GatewayError::Protocol(format!("no usable OAuth metadata at {url}")));
            candidates.extend(url);
        }
        Err(e) => failure = Some(e),
    }
    if endpoint.path() != "/" {
        candidates.push(format!(
            "{origin}/.well-known/oauth-protected-resource{}",
            endpoint.path()
        ));
    }
    candidates.push(format!("{origin}/.well-known/oauth-protected-resource"));
    candidates.dedup();

    for candidate in candidates {
        match read_metadata(http, &candidate, &endpoint, source_type).await {
            Ok(Some(metadata)) => return Ok(Some(metadata)),
            Ok(None) => {}
            Err(e) => {
                debug!(url = %candidate, error = %e, "remote MCP OAuth metadata not usable");
                failure = Some(e);
            }
        }
    }
    failure.map_or(Ok(None), Err)
}

async fn read_metadata(
    http: &impl DiscoveryHttp,
    metadata_url: &str,
    endpoint: &Url,
    source_type: &str,
) -> Result<Option<JsonValue>, GatewayError> {
    let Some(prm) = http.document(metadata_url).await? else {
        return Ok(None);
    };
    let auth_server = prm
        .get("authorization_servers")
        .and_then(|v| v.as_array())
        .and_then(|servers| servers.iter().find_map(|v| v.as_str()))
        .ok_or_else(|| {
            GatewayError::Protocol(
                "OAuth protected resource metadata has no authorization server".to_string(),
            )
        })?;
    let auth_url = Url::parse(auth_server)
        .map_err(|e| GatewayError::Protocol(format!("invalid authorization server URL: {e}")))?;
    let auth_origin = auth_url.origin().ascii_serialization();
    let auth_path = auth_url.path().trim_end_matches('/');
    let mut auth_metadata_urls = vec![
        format!("{auth_origin}/.well-known/oauth-authorization-server{auth_path}"),
        format!("{auth_origin}/.well-known/openid-configuration{auth_path}"),
        format!("{auth_origin}{auth_path}/.well-known/openid-configuration"),
    ];
    auth_metadata_urls.dedup();
    let mut found = None;
    for url in auth_metadata_urls {
        if let Some(document) = http.document(&url).await? {
            found = Some((url, document));
            break;
        }
    }
    let Some((auth_metadata_url, as_metadata)) = found else {
        return Err(GatewayError::Protocol(format!(
            "no metadata for authorization server {auth_server}"
        )));
    };
    let auth_endpoint = as_metadata
        .get("authorization_endpoint")
        .and_then(|v| v.as_str())
        .ok_or_else(|| GatewayError::Protocol("missing authorization_endpoint".to_string()))?;
    http.check_address(auth_endpoint).await?;
    let token_endpoint = as_metadata
        .get("token_endpoint")
        .and_then(|v| v.as_str())
        .ok_or_else(|| GatewayError::Protocol("missing token_endpoint".to_string()))?;
    http.check_address(token_endpoint).await?;
    let userinfo_endpoint = match as_metadata
        .get("userinfo_endpoint")
        .and_then(|v| v.as_str())
    {
        Some(value) => {
            http.check_address(value).await?;
            value.to_string()
        }
        None => endpoint.origin().ascii_serialization(),
    };
    let registration_endpoint = match as_metadata
        .get("registration_endpoint")
        .and_then(|v| v.as_str())
    {
        Some(value) => {
            http.check_address(value).await?;
            Some(value.to_string())
        }
        None => None,
    };
    let resource = match prm.get("resource").and_then(|v| v.as_str()) {
        Some(value) => {
            http.check_address(value).await?;
            value.to_string()
        }
        None => endpoint.to_string(),
    };
    let scopes = as_metadata
        .get("scopes_supported")
        .and_then(|v| v.as_array())
        .map(|values| values.iter().filter_map(|v| v.as_str()).collect::<Vec<_>>())
        .unwrap_or_default();
    let token_auth_method = as_metadata
        .get("token_endpoint_auth_methods_supported")
        .and_then(|v| v.as_array())
        .and_then(|values| {
            values
                .iter()
                .find_map(|v| (v.as_str() == Some("none")).then_some("none"))
        })
        .unwrap_or("client_secret_post");
    Ok(Some(json!({
        "provider": format!("{REMOTE_MCP_CONNECTOR_ID_PREFIX}{source_type}"),
        "credential_provider": "remote_mcp",
        "auth_endpoint": auth_endpoint,
        "token_endpoint": token_endpoint,
        "userinfo_endpoint": userinfo_endpoint,
        "userinfo_email_field": "email",
        "identity_scopes": [],
        "scopes": { source_type: { "read": scopes, "write": scopes } },
        "extra_auth_params": {},
        "scope_separator": " ",
        "registration_endpoint": registration_endpoint,
        "token_endpoint_auth_method": token_auth_method,
        "resource": resource,
        "protected_resource_metadata_url": metadata_url,
        "authorization_server_metadata_url": auth_metadata_url,
    })))
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::collections::HashMap;

    const ENDPOINT: &str = "https://mcp.example.com/mcp";
    const WELL_KNOWN: &str = "https://mcp.example.com/.well-known/oauth-protected-resource";
    const AUTH_SERVER: &str = "https://auth.example.com/.well-known/oauth-authorization-server";

    #[derive(Default)]
    struct FakeServer {
        challenge: Option<&'static str>,
        documents: HashMap<String, JsonValue>,
        unreachable: Vec<String>,
        disallowed: Vec<&'static str>,
    }

    impl FakeServer {
        fn with_oauth_at(metadata_url: &str) -> Self {
            Self {
                documents: HashMap::from([
                    (
                        metadata_url.to_string(),
                        json!({"authorization_servers": ["https://auth.example.com"]}),
                    ),
                    (
                        AUTH_SERVER.to_string(),
                        json!({
                            "authorization_endpoint": "https://auth.example.com/authorize",
                            "token_endpoint": "https://auth.example.com/token",
                        }),
                    ),
                ]),
                ..Self::default()
            }
        }
    }

    impl DiscoveryHttp for FakeServer {
        async fn challenge(&self, endpoint_url: &str) -> Result<Option<String>, GatewayError> {
            self.check_address(endpoint_url).await?;
            Ok(self.challenge.map(str::to_owned))
        }

        async fn document(&self, url: &str) -> Result<Option<JsonValue>, GatewayError> {
            self.check_address(url).await?;
            if self
                .unreachable
                .iter()
                .any(|unreachable| unreachable == url)
            {
                return Err(GatewayError::Protocol("unreachable".to_string()));
            }
            Ok(self.documents.get(url).cloned())
        }

        async fn check_address(&self, url: &str) -> Result<(), GatewayError> {
            if self.disallowed.iter().any(|origin| url.starts_with(origin)) {
                return Err(GatewayError::DisallowedAddress(url.to_string()));
            }
            Ok(())
        }
    }

    async fn metadata_url(server: &FakeServer) -> Result<Option<String>, GatewayError> {
        Ok(discover_oauth_metadata(server, ENDPOINT, "acme")
            .await?
            .map(|oauth| {
                oauth["protected_resource_metadata_url"]
                    .as_str()
                    .unwrap()
                    .to_string()
            }))
    }

    #[tokio::test]
    async fn finds_the_metadata_at_the_well_known_addresses() {
        for url in [WELL_KNOWN.to_string(), format!("{WELL_KNOWN}/mcp")] {
            let server = FakeServer::with_oauth_at(&url);
            assert_eq!(metadata_url(&server).await.unwrap(), Some(url));
        }
    }

    #[tokio::test]
    async fn finds_the_metadata_at_the_address_in_the_challenge() {
        const URL: &str = "https://meta.example.com/tenant/oauth.json";
        let mut server = FakeServer::with_oauth_at(URL);
        assert_eq!(metadata_url(&server).await.unwrap(), None);

        server.challenge = Some(URL);
        assert_eq!(metadata_url(&server).await.unwrap().as_deref(), Some(URL));

        server.disallowed = vec!["https://meta.example.com"];
        assert!(metadata_url(&server).await.is_err());
    }

    #[tokio::test]
    async fn checks_the_sign_in_addresses() {
        let mut server = FakeServer::with_oauth_at(WELL_KNOWN);
        server.disallowed = vec!["https://auth.example.com/token"];
        assert!(metadata_url(&server).await.is_err());
    }

    #[tokio::test]
    async fn reads_openid_metadata() {
        let mut server = FakeServer::with_oauth_at(WELL_KNOWN);
        let document = server.documents.remove(AUTH_SERVER).unwrap();
        server.documents.insert(
            "https://auth.example.com/.well-known/openid-configuration".to_string(),
            document.clone(),
        );
        assert!(metadata_url(&server).await.unwrap().is_some());

        server.documents = HashMap::from([
            (
                WELL_KNOWN.to_string(),
                json!({"authorization_servers": ["https://auth.example.com/realms/acme"]}),
            ),
            (
                "https://auth.example.com/realms/acme/.well-known/openid-configuration".to_string(),
                document,
            ),
        ]);
        assert!(metadata_url(&server).await.unwrap().is_some());
    }

    #[tokio::test]
    async fn a_failed_request_is_no_answer() {
        let mut server = FakeServer {
            unreachable: vec![format!("{WELL_KNOWN}/mcp")],
            ..FakeServer::default()
        };
        assert!(metadata_url(&server).await.is_err());

        server.documents = FakeServer::with_oauth_at(WELL_KNOWN).documents;
        assert_eq!(
            metadata_url(&server).await.unwrap().as_deref(),
            Some(WELL_KNOWN)
        );
    }

    #[tokio::test]
    async fn metadata_that_the_server_names_but_does_not_give_is_no_answer() {
        let mut server = FakeServer {
            challenge: Some(WELL_KNOWN),
            ..FakeServer::default()
        };
        assert!(metadata_url(&server).await.is_err());

        server = FakeServer::with_oauth_at(WELL_KNOWN);
        server.documents.remove(AUTH_SERVER);
        assert!(metadata_url(&server).await.is_err());

        assert_eq!(metadata_url(&FakeServer::default()).await.unwrap(), None);
    }

    #[test]
    fn reads_the_metadata_address_from_a_challenge() {
        let url = Some("https://a.example/meta");
        for challenge in [
            r#"Bearer realm="OAuth", resource_metadata="https://a.example/meta", scope="read""#,
            r#"Bearer resource_metadata = "https://a.example/meta""#,
            "Bearer resource_metadata=https://a.example/meta, scope=read",
            r#"Bearer x_resource_metadata="https://b.example", resource_metadata="https://a.example/meta""#,
        ] {
            assert_eq!(resource_metadata_url(challenge), url, "{challenge}");
        }
        for challenge in [
            "Bearer",
            "Basic realm=\"x\"",
            "Bearer resource_metadata=\"\"",
        ] {
            assert_eq!(resource_metadata_url(challenge), None, "{challenge}");
        }
    }
}
