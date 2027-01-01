use std::collections::{HashMap, HashSet};
use std::path::PathBuf;
use std::time::Duration;

use anyhow::{Context, Result};
use rmcp::ServiceExt;
use rmcp::model::{
    CallToolRequestParams, ContentBlock, GetPromptRequestParams, PaginatedRequestParams,
    ReadResourceRequestParams, ResourceContents,
};
use rmcp::service::{ClientInitializeError, RunningService};
use rmcp::transport::streamable_http_client::{
    StreamableHttpClient, StreamableHttpClientTransportConfig, StreamableHttpError,
};
use rmcp::transport::{StreamableHttpClientTransport, TokioChildProcess};
use serde_json::Value as JsonValue;
use shared::models::{
    ActionCredentialScope, ActionDefinition, ActionMode, ActionOrigin, McpPromptArgument,
    McpPromptDefinition, McpResourceDefinition,
};
use tokio::process::Command;
use tokio::sync::RwLock;
use tracing::{debug, info, warn};

use crate::models::ActionResponse;

/// Env var a stdio MCP launcher can set to point at a per-attempt status file.
/// When a session fails, the adapter checks the file: content
/// `needs_user_auth` means the provider rejected the credential and the
/// failure is normalized into [`MCP_AUTH_REQUIRED_MESSAGE`] so the HTTP
/// server can return the standard 412 response.
pub const MCP_AUTH_STATUS_FILE_ENV: &str = "OMNI_MCP_AUTH_STATUS_FILE";
/// Canonical failure message produced when the auth-status marker is present.
pub const MCP_AUTH_REQUIRED_MESSAGE: &str = "MCP authentication required";

/// Configuration for an MCP server reached via stdio (subprocess).
#[derive(Debug, Clone)]
pub struct StdioMcpServer {
    pub command: String,
    pub args: Vec<String>,
    pub env: HashMap<String, String>,
    pub cwd: Option<PathBuf>,
}

impl StdioMcpServer {
    pub fn new(command: impl Into<String>) -> Self {
        Self {
            command: command.into(),
            args: Vec::new(),
            env: HashMap::new(),
            cwd: None,
        }
    }

    pub fn with_args<I, S>(mut self, args: I) -> Self
    where
        I: IntoIterator<Item = S>,
        S: Into<String>,
    {
        self.args = args.into_iter().map(Into::into).collect();
        self
    }
}

/// Configuration for a remote MCP server reached via Streamable HTTP.
#[derive(Debug, Clone)]
pub struct HttpMcpServer {
    pub url: String,
    pub headers: HashMap<String, String>,
    pub timeout: Duration,
}

impl HttpMcpServer {
    pub fn new(url: impl Into<String>) -> Self {
        Self {
            url: url.into(),
            headers: HashMap::new(),
            timeout: Duration::from_secs(30),
        }
    }
}

#[derive(Debug, Clone)]
pub enum McpServer {
    Stdio(StdioMcpServer),
    Http(HttpMcpServer),
}

/// Which MCP tools a connector exposes, and with which mode.
///
/// A tool that is not exposed is left out of the manifest and cannot be
/// dispatched. Tools the server marks `destructiveHint=true` are left out
/// unless named in `allowed_tools` or `allowed_destructive_tools`. Tools
/// without `readOnlyHint=true` are write tools (they need approval) unless
/// `mode_overrides` says otherwise, for vendors that mark tools wrong.
#[derive(Debug, Clone, Default)]
pub struct McpToolPolicy {
    /// When set, only these tools are exposed.
    pub allowed_tools: Option<HashSet<String>>,
    pub hidden_tools: HashSet<String>,
    pub allowed_destructive_tools: HashSet<String>,
    pub mode_overrides: HashMap<String, ActionMode>,
    /// Limits a tool to some of the connector's source types, for servers
    /// that serve several products from one tool list. Tools not listed
    /// apply to every source type.
    pub tool_source_types: HashMap<String, Vec<String>>,
    /// Arguments the connector fills in on every call, from
    /// `Connector::mcp_filled_arguments`. They're removed from the tool
    /// schemas the model sees, so it can't get them wrong.
    pub filled_arguments: HashSet<String>,
}

impl McpToolPolicy {
    /// The tool's mode, or `None` when the tool is not exposed.
    pub fn tool_mode(
        &self,
        name: &str,
        read_only_hint: Option<bool>,
        destructive_hint: Option<bool>,
    ) -> Option<ActionMode> {
        if self.hidden_tools.contains(name) {
            return None;
        }
        let in_allowlist = match &self.allowed_tools {
            Some(allowed) if !allowed.contains(name) => return None,
            Some(_) => true,
            None => false,
        };
        let read_only = read_only_hint == Some(true);
        let explicitly_allowed = in_allowlist || self.allowed_destructive_tools.contains(name);
        if destructive_hint == Some(true) && !read_only && !explicitly_allowed {
            return None;
        }
        if let Some(mode) = self.mode_overrides.get(name) {
            return Some(*mode);
        }
        Some(if read_only {
            ActionMode::Read
        } else {
            ActionMode::Write
        })
    }
}

/// Bridges an external MCP server into Omni's connector protocol.
///
/// Each operation opens a fresh client/transport pair and tears it down
/// afterwards. Tool/resource/prompt definitions are cached after the first
/// successful discovery so manifest builds don't require live auth.
pub struct McpAdapter {
    server: McpServer,
    tool_policy: McpToolPolicy,
    cached_actions: RwLock<Option<Vec<ActionDefinition>>>,
    /// For each tool, the filled arguments its server-side schema has.
    filled_by_tool: RwLock<HashMap<String, Vec<String>>>,
    cached_resources: RwLock<Option<Vec<McpResourceDefinition>>>,
    cached_prompts: RwLock<Option<Vec<McpPromptDefinition>>>,
}

type RmcpClient = RunningService<rmcp::RoleClient, ()>;

impl McpAdapter {
    pub fn has_cached_catalog(&self) -> bool {
        self.cached_actions
            .try_read()
            .map(|catalog| catalog.is_some())
            .unwrap_or(false)
            || self
                .cached_resources
                .try_read()
                .map(|catalog| catalog.is_some())
                .unwrap_or(false)
            || self
                .cached_prompts
                .try_read()
                .map(|catalog| catalog.is_some())
                .unwrap_or(false)
    }

    pub async fn clear_cached_catalog(&self) {
        *self.cached_actions.write().await = None;
        *self.cached_resources.write().await = None;
        *self.cached_prompts.write().await = None;
    }

    /// Servers such as Atlassian Rovo list only the tools a credential's
    /// scopes allow, and one connector serves several sources with different
    /// credentials. Replacing the catalog on each discovery would leave only
    /// the last credential's tools, so each discovery adds to it instead.
    async fn merge_cached_actions(&self, discovered: Vec<ActionDefinition>) {
        let mut cached = self.cached_actions.write().await;
        let mut merged = cached.take().unwrap_or_default();
        for action in discovered {
            match merged
                .iter_mut()
                .find(|existing| existing.name == action.name)
            {
                Some(existing) => *existing = action,
                None => merged.push(action),
            }
        }
        *cached = Some(merged);
    }

    pub async fn has_cached_action(&self, name: &str) -> bool {
        self.cached_actions
            .read()
            .await
            .as_ref()
            .is_some_and(|actions| actions.iter().any(|action| action.name == name))
    }

    async fn cache_actions(&self, fetched: FetchedTools) {
        self.filled_by_tool.write().await.extend(fetched.filled);
        self.merge_cached_actions(fetched.actions).await;
    }

    /// Whether the tool's schema has any argument the connector fills.
    pub async fn fills_arguments(&self, name: &str) -> bool {
        self.filled_by_tool
            .read()
            .await
            .get(name)
            .is_some_and(|filled| !filled.is_empty())
    }

    /// Sets each filled argument the tool's schema has, replacing any value
    /// the caller passed.
    pub async fn fill_arguments(
        &self,
        name: &str,
        mut arguments: JsonValue,
        values: &HashMap<String, JsonValue>,
    ) -> Result<JsonValue> {
        let filled_by_tool = self.filled_by_tool.read().await;
        let Some(filled) = filled_by_tool.get(name) else {
            return Ok(arguments);
        };
        if arguments.is_null() {
            arguments = JsonValue::Object(serde_json::Map::new());
        }
        let Some(object) = arguments.as_object_mut() else {
            anyhow::bail!(
                "tool arguments must be an object, got {}",
                type_of(&arguments)
            );
        };
        for argument in filled {
            let value = values.get(argument).ok_or_else(|| {
                anyhow::anyhow!("The connector has no value for the '{argument}' argument")
            })?;
            object.insert(argument.clone(), value.clone());
        }
        Ok(arguments)
    }

    pub fn with_tool_policy(mut self, tool_policy: McpToolPolicy) -> Self {
        self.tool_policy = tool_policy;
        self
    }

    pub fn new(server: McpServer) -> Self {
        Self {
            server,
            tool_policy: McpToolPolicy::default(),
            cached_actions: RwLock::new(None),
            filled_by_tool: RwLock::new(HashMap::new()),
            cached_resources: RwLock::new(None),
            cached_prompts: RwLock::new(None),
        }
    }

    async fn connect(
        &self,
        env: Option<HashMap<String, String>>,
        headers: Option<HashMap<String, String>>,
    ) -> Result<RmcpClient> {
        // Capture the marker path before env is consumed by the transport.
        let status_file = env
            .as_ref()
            .and_then(|extra| extra.get(MCP_AUTH_STATUS_FILE_ENV))
            .cloned();
        let result = match &self.server {
            McpServer::Stdio(stdio) => connect_stdio(stdio, env).await,
            McpServer::Http(http) => connect_http(http, headers).await,
        };
        match result {
            Ok(client) => Ok(client),
            Err(error) => {
                if auth_status_file_requires_auth(&status_file) {
                    return Err(anyhow::anyhow!(MCP_AUTH_REQUIRED_MESSAGE));
                }
                Err(error)
            }
        }
    }

    pub async fn discover(
        &self,
        env: Option<HashMap<String, String>>,
        headers: Option<HashMap<String, String>>,
    ) -> Result<()> {
        let client = self.connect(env, headers).await?;
        let fetched = fetch_actions(&client, &self.tool_policy).await?;
        let tool_count = fetched.actions.len();

        // Tools are the required part of an MCP catalog. Some servers, such
        // as Atlassian Rovo, implement tools but return Method not found for
        // optional resources and prompts methods. Do not discard a valid tool
        // catalog because those optional capabilities are unavailable.
        let resources = match fetch_resources(&client).await {
            Ok(resources) => resources,
            Err(error) => {
                warn!("MCP resource discovery unavailable; continuing with tools: {error:#}");
                Vec::new()
            }
        };
        let prompts = match fetch_prompts(&client).await {
            Ok(prompts) => prompts,
            Err(error) => {
                warn!("MCP prompt discovery unavailable; continuing with tools: {error:#}");
                Vec::new()
            }
        };
        let _ = client.cancel().await;
        info!(
            "MCP discovery complete: {} tools, {} resources, {} prompts",
            tool_count,
            resources.len(),
            prompts.len()
        );
        self.cache_actions(fetched).await;
        *self.cached_resources.write().await = Some(resources);
        *self.cached_prompts.write().await = Some(prompts);
        Ok(())
    }

    pub async fn get_action_definitions_live(
        &self,
        env: Option<HashMap<String, String>>,
        headers: Option<HashMap<String, String>>,
    ) -> Result<Vec<ActionDefinition>> {
        let client = self.connect(env, headers).await?;
        let fetched = fetch_actions(&client, &self.tool_policy).await?;
        let _ = client.cancel().await;
        let actions = fetched.actions.clone();
        self.cache_actions(fetched).await;
        Ok(actions)
    }

    pub async fn get_action_definitions(
        &self,
        env: Option<HashMap<String, String>>,
        headers: Option<HashMap<String, String>>,
    ) -> Result<Vec<ActionDefinition>> {
        if env.is_none() && headers.is_none() {
            return Ok(self.cached_actions.read().await.clone().unwrap_or_default());
        }
        match self.connect(env, headers).await {
            Ok(client) => {
                let fetched = fetch_actions(&client, &self.tool_policy).await?;
                let _ = client.cancel().await;
                let actions = fetched.actions.clone();
                self.cache_actions(fetched).await;
                Ok(actions)
            }
            Err(err) => {
                if let Some(cached) = self.cached_actions.read().await.clone() {
                    warn!(
                        "Live MCP fetch failed, returning {} cached actions: {}",
                        cached.len(),
                        err
                    );
                    Ok(cached)
                } else {
                    Err(err)
                }
            }
        }
    }

    pub async fn get_resource_definitions(
        &self,
        env: Option<HashMap<String, String>>,
        headers: Option<HashMap<String, String>>,
    ) -> Result<Vec<McpResourceDefinition>> {
        if env.is_none() && headers.is_none() {
            return Ok(self
                .cached_resources
                .read()
                .await
                .clone()
                .unwrap_or_default());
        }
        match self.connect(env, headers).await {
            Ok(client) => {
                let resources = fetch_resources(&client).await?;
                let _ = client.cancel().await;
                *self.cached_resources.write().await = Some(resources.clone());
                Ok(resources)
            }
            Err(err) => {
                if let Some(cached) = self.cached_resources.read().await.clone() {
                    Ok(cached)
                } else {
                    Err(err)
                }
            }
        }
    }

    pub async fn get_prompt_definitions(
        &self,
        env: Option<HashMap<String, String>>,
        headers: Option<HashMap<String, String>>,
    ) -> Result<Vec<McpPromptDefinition>> {
        if env.is_none() && headers.is_none() {
            return Ok(self.cached_prompts.read().await.clone().unwrap_or_default());
        }
        match self.connect(env, headers).await {
            Ok(client) => {
                let prompts = fetch_prompts(&client).await?;
                let _ = client.cancel().await;
                *self.cached_prompts.write().await = Some(prompts.clone());
                Ok(prompts)
            }
            Err(err) => {
                if let Some(cached) = self.cached_prompts.read().await.clone() {
                    Ok(cached)
                } else {
                    Err(err)
                }
            }
        }
    }

    pub async fn execute_tool(
        &self,
        name: &str,
        arguments: JsonValue,
        env: Option<HashMap<String, String>>,
        headers: Option<HashMap<String, String>>,
    ) -> ActionResponse {
        let client = match self.connect(env, headers).await {
            Ok(c) => c,
            Err(e) => return ActionResponse::failure(e.to_string()),
        };
        let args_obj = match arguments {
            JsonValue::Object(map) => Some(map),
            JsonValue::Null => None,
            other => {
                let _ = client.cancel().await;
                return ActionResponse::failure(format!(
                    "tool arguments must be an object, got {}",
                    type_of(&other)
                ));
            }
        };
        let mut params = CallToolRequestParams::new(name.to_string());
        if let Some(args) = args_obj {
            params = params.with_arguments(args);
        }
        let result = client.call_tool(params).await;
        let _ = client.cancel().await;
        match result {
            Ok(call_result) => {
                let mut text_parts = Vec::new();
                for block in &call_result.content {
                    match block {
                        ContentBlock::Text(text) => text_parts.push(text.text.clone()),
                        ContentBlock::Image(image) => {
                            text_parts.push(format!("[binary: {}]", image.mime_type));
                        }
                        _ => {}
                    }
                }
                let content = text_parts.join("\n");
                if call_result.is_error.unwrap_or(false) {
                    ActionResponse::failure(content)
                } else {
                    ActionResponse::success(serde_json::json!({ "content": content }))
                }
            }
            Err(e) => ActionResponse::failure(e.to_string()),
        }
    }

    pub async fn read_resource(
        &self,
        uri: &str,
        env: Option<HashMap<String, String>>,
        headers: Option<HashMap<String, String>>,
    ) -> Result<JsonValue> {
        let client = self.connect(env, headers).await?;
        let result = client
            .read_resource(ReadResourceRequestParams::new(uri.to_string()))
            .await;
        let _ = client.cancel().await;
        let result = result?;
        let mut items = Vec::new();
        for c in result.contents {
            let mut entry = serde_json::Map::new();
            match c {
                ResourceContents::TextResourceContents {
                    uri,
                    mime_type,
                    text,
                    ..
                } => {
                    entry.insert("uri".into(), JsonValue::String(uri));
                    entry.insert("text".into(), JsonValue::String(text));
                    if let Some(mt) = mime_type {
                        entry.insert("mime_type".into(), JsonValue::String(mt));
                    }
                }
                ResourceContents::BlobResourceContents {
                    uri,
                    mime_type,
                    blob,
                    ..
                } => {
                    entry.insert("uri".into(), JsonValue::String(uri));
                    entry.insert("blob".into(), JsonValue::String(blob));
                    if let Some(mt) = mime_type {
                        entry.insert("mime_type".into(), JsonValue::String(mt));
                    }
                }
                _ => {}
            }
            items.push(JsonValue::Object(entry));
        }
        Ok(serde_json::json!({ "contents": items }))
    }

    pub async fn get_prompt(
        &self,
        name: &str,
        arguments: Option<JsonValue>,
        env: Option<HashMap<String, String>>,
        headers: Option<HashMap<String, String>>,
    ) -> Result<JsonValue> {
        let client = self.connect(env, headers).await?;
        let mut params = GetPromptRequestParams::new(name.to_string());
        if let Some(JsonValue::Object(map)) = arguments {
            params.arguments = Some(map);
        }
        let result = client.get_prompt(params).await;
        let _ = client.cancel().await;
        let result = result?;
        let mut messages = Vec::new();
        for msg in result.messages {
            let role = format!("{:?}", msg.role).to_lowercase();
            let content = match msg.content {
                ContentBlock::Text(text) => {
                    serde_json::json!({ "type": "text", "text": text.text })
                }
                ContentBlock::Image(image) => {
                    serde_json::json!({
                        "type": "image",
                        "mime_type": image.mime_type,
                    })
                }
                _ => serde_json::json!({ "type": "unknown" }),
            };
            messages.push(serde_json::json!({ "role": role, "content": content }));
        }
        Ok(serde_json::json!({
            "description": result.description,
            "messages": messages,
        }))
    }
}

/// Consume the per-attempt auth-status marker file, returning whether the
/// launcher recorded a terminal OAuth rejection. Marker IO is best effort: a
/// missing or unreadable file simply means the failure was not an auth
/// failure and must not mask the original error.
fn auth_status_file_requires_auth(status_file: &Option<String>) -> bool {
    let Some(path) = status_file else {
        return false;
    };
    let requires_auth = std::fs::read_to_string(path)
        .map(|content| content.trim() == "needs_user_auth")
        .unwrap_or(false);
    // The marker is a short-lived per-attempt temp file; consume it after
    // reading so failed authentications do not accumulate in the container.
    let _ = std::fs::remove_file(path);
    requires_auth
}

async fn connect_stdio(
    stdio: &StdioMcpServer,
    env: Option<HashMap<String, String>>,
) -> Result<RmcpClient> {
    let mut cmd = Command::new(&stdio.command);
    cmd.args(&stdio.args);
    for (k, v) in &stdio.env {
        cmd.env(k, v);
    }
    if let Some(extra) = env {
        for (k, v) in extra {
            cmd.env(k, v);
        }
    }
    if let Some(cwd) = &stdio.cwd {
        cmd.current_dir(cwd);
    }
    debug!(
        "Spawning MCP subprocess: {} {}",
        stdio.command,
        stdio.args.join(" ")
    );
    let transport = TokioChildProcess::new(cmd).context("failed to spawn MCP child process")?;
    ().serve(transport)
        .await
        .context("MCP stdio handshake failed")
}

async fn connect_http(
    http: &HttpMcpServer,
    headers: Option<HashMap<String, String>>,
) -> Result<RmcpClient> {
    let mut header_map: HashMap<http::HeaderName, http::HeaderValue> = HashMap::new();
    for (k, v) in &http.headers {
        header_map.insert(
            http::HeaderName::from_bytes(k.as_bytes())
                .with_context(|| format!("invalid header name '{}'", k))?,
            http::HeaderValue::from_str(v)
                .with_context(|| format!("invalid header value for '{}'", k))?,
        );
    }
    if let Some(extra) = headers {
        for (k, v) in extra {
            header_map.insert(
                http::HeaderName::from_bytes(k.as_bytes())
                    .with_context(|| format!("invalid header name '{}'", k))?,
                http::HeaderValue::from_str(&v)
                    .with_context(|| format!("invalid header value for '{}'", k))?,
            );
        }
    }
    let config =
        StreamableHttpClientTransportConfig::with_uri(http.url.clone()).custom_headers(header_map);
    debug!("Opening MCP HTTP session: {}", http.url);
    let transport = StreamableHttpClientTransport::from_config(config);
    let is_auth_rejection = auth_rejection_check(&transport);
    match ().serve(transport).await {
        Ok(client) => Ok(client),
        // A 401 means the user's token was revoked, expired or issued for
        // another resource. Report it as the standard auth failure so the
        // user is asked to reconnect instead of seeing a server error.
        Err(error) if is_auth_rejection(&error) => Err(anyhow::anyhow!(MCP_AUTH_REQUIRED_MESSAGE)),
        Err(error) => Err(error).context("MCP streamable-http handshake failed"),
    }
}

/// Builds the 401 check for a transport's HTTP client type. Taking the
/// transport lets the compiler infer rmcp's client error type, which comes
/// from a different reqwest version than the one this crate uses.
fn auth_rejection_check<C: StreamableHttpClient>(
    _transport: &StreamableHttpClientTransport<C>,
) -> impl Fn(&ClientInitializeError) -> bool + use<C> {
    |error| match error {
        ClientInitializeError::TransportError { error, .. } => matches!(
            error.error.downcast_ref::<StreamableHttpError<C::Error>>(),
            Some(StreamableHttpError::AuthRequired(_))
        ),
        _ => false,
    }
}

fn type_of(v: &JsonValue) -> &'static str {
    match v {
        JsonValue::Null => "null",
        JsonValue::Bool(_) => "bool",
        JsonValue::Number(_) => "number",
        JsonValue::String(_) => "string",
        JsonValue::Array(_) => "array",
        JsonValue::Object(_) => "object",
    }
}

struct FetchedTools {
    actions: Vec<ActionDefinition>,
    filled: HashMap<String, Vec<String>>,
}

async fn fetch_actions(client: &RmcpClient, tool_policy: &McpToolPolicy) -> Result<FetchedTools> {
    let mut fetched = FetchedTools {
        actions: Vec::new(),
        filled: HashMap::new(),
    };
    for tool in client.list_all_tools().await? {
        let name = tool.name.to_string();
        if let Some((action, filled)) = tool_to_action(tool, tool_policy) {
            if !filled.is_empty() {
                fetched.filled.insert(name, filled);
            }
            fetched.actions.push(action);
        }
    }
    Ok(fetched)
}

/// Removes the filled arguments from a tool's input schema and returns the
/// ones it had.
fn strip_filled_arguments(
    schema: &mut JsonValue,
    filled_arguments: &HashSet<String>,
) -> Vec<String> {
    let mut stripped = Vec::new();
    if let Some(properties) = schema
        .get_mut("properties")
        .and_then(JsonValue::as_object_mut)
    {
        for argument in filled_arguments {
            if properties.remove(argument).is_some() {
                stripped.push(argument.clone());
            }
        }
    }
    if let Some(required) = schema.get_mut("required").and_then(JsonValue::as_array_mut) {
        required.retain(|name| {
            name.as_str()
                .is_none_or(|name| !filled_arguments.contains(name))
        });
    }
    stripped.sort();
    stripped
}

fn tool_to_action(
    tool: rmcp::model::Tool,
    tool_policy: &McpToolPolicy,
) -> Option<(ActionDefinition, Vec<String>)> {
    let annotations = tool.annotations.as_ref();
    let mode = tool_policy.tool_mode(
        &tool.name,
        annotations.and_then(|a| a.read_only_hint),
        annotations.and_then(|a| a.destructive_hint),
    )?;
    let mut input_schema: JsonValue = serde_json::to_value(tool.input_schema.as_ref())
        .unwrap_or_else(|_| serde_json::json!({ "type": "object", "properties": {} }));
    let filled = strip_filled_arguments(&mut input_schema, &tool_policy.filled_arguments);
    let action = ActionDefinition {
        name: tool.name.to_string(),
        description: tool.description.map(|c| c.to_string()).unwrap_or_default(),
        input_schema,
        mode,
        credential_scope: ActionCredentialScope::User,
        // Rust MCP adapter does not extract tool-level scope metadata yet.
        required_scopes: None,
        source_types: tool_policy
            .tool_source_types
            .get(tool.name.as_ref())
            .cloned()
            .unwrap_or_default(),
        admin_only: false,
        actor_scoped: false,
        hidden: false,
        origin: ActionOrigin::Mcp,
    };
    Some((action, filled))
}

async fn fetch_resources(client: &RmcpClient) -> Result<Vec<McpResourceDefinition>> {
    let mut definitions = Vec::new();

    let templates = client
        .list_resource_templates(Some(PaginatedRequestParams::default()))
        .await?;
    for tmpl in templates.resource_templates {
        definitions.push(McpResourceDefinition {
            uri_template: tmpl.uri_template.clone(),
            name: tmpl.name.clone(),
            description: tmpl.description.clone(),
            mime_type: tmpl.mime_type.clone(),
        });
    }

    let resources = client
        .list_resources(Some(PaginatedRequestParams::default()))
        .await?;
    for res in resources.resources {
        definitions.push(McpResourceDefinition {
            uri_template: res.uri.clone(),
            name: res.name.clone(),
            description: res.description.clone(),
            mime_type: res.mime_type.clone(),
        });
    }

    Ok(definitions)
}

async fn fetch_prompts(client: &RmcpClient) -> Result<Vec<McpPromptDefinition>> {
    let result = client
        .list_prompts(Some(PaginatedRequestParams::default()))
        .await?;
    let mut definitions = Vec::with_capacity(result.prompts.len());
    for prompt in result.prompts {
        let arguments = prompt
            .arguments
            .unwrap_or_default()
            .into_iter()
            .map(|arg| McpPromptArgument {
                name: arg.name,
                description: arg.description,
                required: arg.required.unwrap_or(false),
            })
            .collect();
        definitions.push(McpPromptDefinition {
            name: prompt.name,
            description: prompt.description,
            arguments,
        });
    }
    Ok(definitions)
}

/// Runs tools on a connector's MCP server with the caller's own login, so a
/// connector can look something up before it fills a tool's arguments.
pub struct McpSession<'a> {
    adapter: &'a McpAdapter,
    env: Option<HashMap<String, String>>,
    headers: Option<HashMap<String, String>>,
}

impl<'a> McpSession<'a> {
    pub fn new(
        adapter: &'a McpAdapter,
        env: Option<HashMap<String, String>>,
        headers: Option<HashMap<String, String>>,
    ) -> Self {
        Self {
            adapter,
            env,
            headers,
        }
    }

    pub async fn call_tool(&self, name: &str, arguments: JsonValue) -> ActionResponse {
        self.adapter
            .execute_tool(name, arguments, self.env.clone(), self.headers.clone())
            .await
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn action(name: &str, description: &str) -> ActionDefinition {
        ActionDefinition {
            name: name.to_string(),
            description: description.to_string(),
            input_schema: serde_json::json!({ "type": "object", "properties": {} }),
            mode: ActionMode::Write,
            credential_scope: ActionCredentialScope::User,
            required_scopes: None,
            source_types: Vec::new(),
            admin_only: false,
            actor_scoped: false,
            hidden: false,
            origin: ActionOrigin::Mcp,
        }
    }

    #[tokio::test]
    async fn discoveries_with_different_credentials_add_to_the_catalog() {
        let adapter = McpAdapter::new(McpServer::Http(HttpMcpServer::new("http://localhost")));

        adapter
            .merge_cached_actions(vec![action("createJiraIssue", "old")])
            .await;
        adapter
            .merge_cached_actions(vec![
                action("createConfluenceContent", "page"),
                action("createJiraIssue", "new"),
            ])
            .await;

        let cached = adapter.cached_actions.read().await.clone().unwrap();
        assert_eq!(cached.len(), 2);
        let jira = cached.iter().find(|a| a.name == "createJiraIssue").unwrap();
        assert_eq!(jira.description, "new");
        assert!(cached.iter().any(|a| a.name == "createConfluenceContent"));
    }
}
