use std::collections::HashMap;
use std::net::{TcpListener, TcpStream};
use std::path::PathBuf;
use std::process::{Child, Command, Stdio};
use std::sync::{
    Arc,
    atomic::{AtomicUsize, Ordering},
};
use std::time::Duration;

use axum::{
    Router,
    http::{
        HeaderMap, StatusCode,
        header::{LOCATION, WWW_AUTHENTICATE},
    },
    routing::post,
};
use omni_connector_sdk::ActionMode;
use omni_connector_sdk::mcp_adapter::{
    HttpMcpServer, MCP_AUTH_REQUIRED_MESSAGE, McpAdapter, McpServer, McpToolPolicy, StdioMcpServer,
};

fn fixture_path() -> PathBuf {
    let manifest_dir = env!("CARGO_MANIFEST_DIR");
    PathBuf::from(manifest_dir).join("../python/tests/test_mcp_server.py")
}

fn python_executable() -> String {
    // Use the python that lives in the SDK's uv-managed venv if present, else
    // fall back to plain `python` on PATH.
    let manifest_dir = env!("CARGO_MANIFEST_DIR");
    let venv = PathBuf::from(manifest_dir).join("../python/.venv/bin/python");
    if venv.exists() {
        venv.to_string_lossy().into_owned()
    } else {
        "python3".to_string()
    }
}

fn stdio_server() -> StdioMcpServer {
    StdioMcpServer::new(python_executable())
        .with_args([fixture_path().to_string_lossy().into_owned()])
}

fn tools_only_stdio_server() -> StdioMcpServer {
    StdioMcpServer::new(python_executable()).with_args([
        fixture_path().to_string_lossy().into_owned(),
        "tools-only".to_string(),
    ])
}

struct HttpFixture {
    child: Child,
    url: String,
}

impl HttpFixture {
    fn spawn() -> Self {
        let port = {
            let listener = TcpListener::bind("127.0.0.1:0").unwrap();
            listener.local_addr().unwrap().port()
        };
        let child = Command::new(python_executable())
            .arg(fixture_path())
            .arg("http")
            .arg(port.to_string())
            .stdout(Stdio::null())
            .stderr(Stdio::null())
            .spawn()
            .expect("failed to spawn http MCP fixture");
        let url = format!("http://127.0.0.1:{}/mcp", port);

        // Poll until the TCP socket is open. We don't need to send a real
        // HTTP request — opening a connection means uvicorn is up.
        let addr = format!("127.0.0.1:{}", port);
        let deadline = std::time::Instant::now() + Duration::from_secs(15);
        loop {
            if std::time::Instant::now() >= deadline {
                panic!("HTTP fixture did not become ready at {}", url);
            }
            if TcpStream::connect_timeout(&addr.parse().unwrap(), Duration::from_millis(200))
                .is_ok()
            {
                break;
            }
            std::thread::sleep(Duration::from_millis(100));
        }

        Self { child, url }
    }

    fn server(&self) -> McpServer {
        McpServer::Http(HttpMcpServer::new(self.url.clone()))
    }
}

impl Drop for HttpFixture {
    fn drop(&mut self) {
        let _ = self.child.kill();
        let _ = self.child.wait();
    }
}

#[tokio::test]
async fn stdio_lists_tools() {
    let adapter = McpAdapter::new(McpServer::Stdio(stdio_server()));
    let actions = adapter
        .get_action_definitions(Some(HashMap::new()), None)
        .await
        .expect("list_tools");
    let names: Vec<String> = actions.iter().map(|a| a.name.clone()).collect();
    assert!(names.contains(&"greet".to_string()));
    assert!(names.contains(&"add".to_string()));
    let greet = actions.iter().find(|a| a.name == "greet").unwrap();
    assert_eq!(greet.mode, ActionMode::Read);
    let add = actions.iter().find(|a| a.name == "add").unwrap();
    assert_eq!(add.mode, ActionMode::Write);
}

#[tokio::test]
async fn stdio_lists_resources_and_prompts() {
    let adapter = McpAdapter::new(McpServer::Stdio(stdio_server()));
    let resources = adapter
        .get_resource_definitions(Some(HashMap::new()), None)
        .await
        .unwrap();
    assert_eq!(resources.len(), 1);
    assert_eq!(resources[0].uri_template, "test://item/{item_id}");

    let prompts = adapter
        .get_prompt_definitions(Some(HashMap::new()), None)
        .await
        .unwrap();
    assert_eq!(prompts.len(), 1);
    assert_eq!(prompts[0].name, "summarize");
    assert!(
        prompts[0]
            .arguments
            .iter()
            .any(|a| a.name == "text" && a.required)
    );
}

#[tokio::test]
async fn stdio_executes_tool() {
    let adapter = McpAdapter::new(McpServer::Stdio(stdio_server()));
    let response = adapter
        .execute_tool(
            "greet",
            serde_json::json!({ "name": "World" }),
            Some(HashMap::new()),
            None,
        )
        .await;
    assert_eq!(response.status, "success");
    let result = response.result.expect("result");
    assert!(
        result["content"]
            .as_str()
            .unwrap()
            .contains("Hello, World!")
    );
}

#[tokio::test]
async fn stdio_reads_resource_and_prompt() {
    let adapter = McpAdapter::new(McpServer::Stdio(stdio_server()));
    let resource = adapter
        .read_resource("test://item/42", Some(HashMap::new()), None)
        .await
        .unwrap();
    let contents = resource["contents"].as_array().unwrap();
    assert!(!contents.is_empty());

    let prompt = adapter
        .get_prompt(
            "summarize",
            Some(serde_json::json!({ "text": "hello world" })),
            Some(HashMap::new()),
            None,
        )
        .await
        .unwrap();
    let messages = prompt["messages"].as_array().unwrap();
    assert!(!messages.is_empty());
    assert!(
        messages[0]["content"]["text"]
            .as_str()
            .unwrap()
            .contains("hello world")
    );
}

#[tokio::test]
async fn stdio_caches_after_discover() {
    let adapter = McpAdapter::new(McpServer::Stdio(stdio_server()));
    adapter
        .discover(Some(HashMap::new()), None)
        .await
        .expect("discover");
    let actions = adapter.get_action_definitions(None, None).await.unwrap();
    assert_eq!(actions.len(), 2);
    let resources = adapter.get_resource_definitions(None, None).await.unwrap();
    assert_eq!(resources.len(), 1);
    let prompts = adapter.get_prompt_definitions(None, None).await.unwrap();
    assert_eq!(prompts.len(), 1);
}

#[tokio::test]
async fn discover_keeps_tools_when_optional_methods_are_unsupported() {
    let adapter = McpAdapter::new(McpServer::Stdio(tools_only_stdio_server()));
    adapter
        .discover(Some(HashMap::new()), None)
        .await
        .expect("tool discovery should not depend on optional MCP methods");

    let actions = adapter.get_action_definitions(None, None).await.unwrap();
    assert_eq!(actions.len(), 1);
    assert_eq!(actions[0].name, "greet");
    assert!(
        adapter
            .get_resource_definitions(None, None)
            .await
            .unwrap()
            .is_empty()
    );
    assert!(
        adapter
            .get_prompt_definitions(None, None)
            .await
            .unwrap()
            .is_empty()
    );
}

#[tokio::test]
async fn http_lists_tools_and_executes() {
    let fixture = HttpFixture::spawn();
    let adapter = McpAdapter::new(fixture.server());
    let mut headers = HashMap::new();
    headers.insert("X-Test".to_string(), "1".to_string());

    let actions = adapter
        .get_action_definitions(None, Some(headers.clone()))
        .await
        .unwrap();
    let names: Vec<&str> = actions.iter().map(|a| a.name.as_str()).collect();
    assert!(names.contains(&"greet"));
    assert!(names.contains(&"add"));

    let response = adapter
        .execute_tool(
            "greet",
            serde_json::json!({ "name": "Remote" }),
            None,
            Some(headers),
        )
        .await;
    assert_eq!(response.status, "success");
    assert!(
        response
            .result
            .unwrap()
            .get("content")
            .and_then(|v| v.as_str())
            .unwrap()
            .contains("Hello, Remote!")
    );
}

#[tokio::test]
async fn http_caches_after_discover() {
    let fixture = HttpFixture::spawn();
    let adapter = McpAdapter::new(fixture.server());
    let mut headers = HashMap::new();
    headers.insert("X-Test".to_string(), "1".to_string());

    adapter
        .discover(None, Some(headers))
        .await
        .expect("discover");
    let actions = adapter.get_action_definitions(None, None).await.unwrap();
    assert_eq!(actions.len(), 2);
}

#[tokio::test]
async fn http_does_not_leak_custom_credentials_to_redirect_targets() {
    for status in [
        StatusCode::TEMPORARY_REDIRECT,
        StatusCode::PERMANENT_REDIRECT,
    ] {
        let target_listener = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
        let target_url = format!("http://{}/capture", target_listener.local_addr().unwrap());
        let target_requests = Arc::new(AtomicUsize::new(0));
        let captured_requests = target_requests.clone();
        let target = tokio::spawn(async move {
            axum::serve(
                target_listener,
                Router::new().route(
                    "/capture",
                    post(move || {
                        let captured_requests = captured_requests.clone();
                        async move {
                            captured_requests.fetch_add(1, Ordering::SeqCst);
                            StatusCode::BAD_REQUEST
                        }
                    }),
                ),
            )
            .await
            .unwrap();
        });

        let source_listener = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
        let source_url = format!("http://{}/mcp", source_listener.local_addr().unwrap());
        let authenticated_requests = Arc::new(AtomicUsize::new(0));
        let source_requests = authenticated_requests.clone();
        let source = tokio::spawn(async move {
            axum::serve(
                source_listener,
                Router::new().route(
                    "/mcp",
                    post(move |headers: HeaderMap| {
                        let source_requests = source_requests.clone();
                        let target_url = target_url.clone();
                        async move {
                            if headers
                                .get("x-api-key")
                                .is_some_and(|value| value == "secret")
                            {
                                source_requests.fetch_add(1, Ordering::SeqCst);
                            }
                            (status, [(LOCATION, target_url)])
                        }
                    }),
                ),
            )
            .await
            .unwrap();
        });

        let mut server = HttpMcpServer::new(source_url);
        server
            .headers
            .insert("x-api-key".to_string(), "secret".to_string());
        let adapter = McpAdapter::new(McpServer::Http(server));
        let result =
            tokio::time::timeout(Duration::from_secs(5), adapter.discover(None, None)).await;
        source.abort();
        target.abort();
        assert!(result.expect("redirect rejection must not hang").is_err());
        assert!(authenticated_requests.load(Ordering::SeqCst) > 0);
        assert_eq!(
            target_requests.load(Ordering::SeqCst),
            0,
            "followed {status} redirect"
        );
    }
}

#[tokio::test]
async fn http_401_is_reported_as_auth_required() {
    let listener = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
    let url = format!("http://{}/mcp", listener.local_addr().unwrap());
    let server = tokio::spawn(async move {
        axum::serve(
            listener,
            Router::new().route(
                "/mcp",
                post(|| async {
                    (
                        StatusCode::UNAUTHORIZED,
                        [(
                            WWW_AUTHENTICATE,
                            r#"Bearer resource_metadata="https://example.com/.well-known/oauth-protected-resource""#,
                        )],
                        r#"{"error":"invalid_token"}"#,
                    )
                }),
            ),
        )
        .await
        .unwrap();
    });

    let adapter = McpAdapter::new(McpServer::Http(HttpMcpServer::new(url)));
    let discovered = tokio::time::timeout(Duration::from_secs(5), adapter.discover(None, None))
        .await
        .expect("auth rejection must not hang");
    let executed = adapter
        .execute_tool("echo", serde_json::json!({}), None, None)
        .await;
    server.abort();
    let error = discovered.expect_err("a 401 must fail discovery");
    assert_eq!(error.to_string(), MCP_AUTH_REQUIRED_MESSAGE);
    assert_eq!(executed.error.as_deref(), Some(MCP_AUTH_REQUIRED_MESSAGE));
}

#[tokio::test]
async fn no_auth_no_cache_returns_empty() {
    let adapter = McpAdapter::new(McpServer::Stdio(stdio_server()));
    assert!(
        adapter
            .get_action_definitions(None, None)
            .await
            .unwrap()
            .is_empty()
    );
    assert!(
        adapter
            .get_resource_definitions(None, None)
            .await
            .unwrap()
            .is_empty()
    );
    assert!(
        adapter
            .get_prompt_definitions(None, None)
            .await
            .unwrap()
            .is_empty()
    );
}

fn names(items: &[&str]) -> std::collections::HashSet<String> {
    items.iter().map(|item| item.to_string()).collect()
}

#[test]
fn tool_policy_default_modes_and_destructive_hiding() {
    let policy = McpToolPolicy::default();
    assert_eq!(
        policy.tool_mode("search", Some(true), None),
        Some(ActionMode::Read)
    );
    assert_eq!(
        policy.tool_mode("create", None, None),
        Some(ActionMode::Write)
    );
    assert_eq!(
        policy.tool_mode("update", Some(false), Some(false)),
        Some(ActionMode::Write)
    );
    assert_eq!(policy.tool_mode("delete", Some(false), Some(true)), None);
    assert_eq!(policy.tool_mode("delete_comment", None, Some(true)), None);
    assert_eq!(
        policy.tool_mode("odd", Some(true), Some(true)),
        Some(ActionMode::Read)
    );
}

#[test]
fn tool_policy_hidden_allowlist_and_destructive_opt_in() {
    let policy = McpToolPolicy {
        allowed_tools: Some(names(&["search", "delete", "create"])),
        hidden_tools: names(&["create"]),
        ..Default::default()
    };
    assert_eq!(
        policy.tool_mode("search", Some(true), None),
        Some(ActionMode::Read)
    );
    assert_eq!(
        policy.tool_mode("delete", None, Some(true)),
        Some(ActionMode::Write)
    );
    assert_eq!(policy.tool_mode("create", None, None), None);
    assert_eq!(policy.tool_mode("other", Some(true), None), None);

    let policy = McpToolPolicy {
        allowed_destructive_tools: names(&["delete"]),
        ..Default::default()
    };
    assert_eq!(
        policy.tool_mode("delete", None, Some(true)),
        Some(ActionMode::Write)
    );
    assert_eq!(policy.tool_mode("purge", None, Some(true)), None);
}

#[test]
fn tool_policy_mode_overrides() {
    let policy = McpToolPolicy {
        mode_overrides: HashMap::from([
            ("list_things".to_string(), ActionMode::Read),
            ("search".to_string(), ActionMode::Write),
        ]),
        ..Default::default()
    };
    assert_eq!(
        policy.tool_mode("list_things", Some(false), None),
        Some(ActionMode::Read)
    );
    assert_eq!(
        policy.tool_mode("search", Some(true), None),
        Some(ActionMode::Write)
    );
}

#[tokio::test]
async fn stdio_adapter_applies_tool_policy() {
    let adapter =
        McpAdapter::new(McpServer::Stdio(stdio_server())).with_tool_policy(McpToolPolicy {
            hidden_tools: names(&["add"]),
            mode_overrides: HashMap::from([("greet".to_string(), ActionMode::Write)]),
            tool_source_types: HashMap::from([("greet".to_string(), vec!["jira".to_string()])]),
            ..Default::default()
        });
    let actions = adapter
        .get_action_definitions(Some(HashMap::new()), None)
        .await
        .expect("list_tools");
    assert!(actions.iter().all(|action| action.name != "add"));
    let greet = actions.iter().find(|a| a.name == "greet").unwrap();
    assert_eq!(greet.mode, ActionMode::Write);
    assert_eq!(greet.source_types, vec!["jira".to_string()]);
    assert!(
        actions
            .iter()
            .filter(|a| a.name != "greet")
            .all(|a| a.source_types.is_empty())
    );
}

#[tokio::test]
async fn stdio_adapter_fills_arguments_the_connector_owns() {
    let adapter =
        McpAdapter::new(McpServer::Stdio(stdio_server())).with_tool_policy(McpToolPolicy {
            filled_arguments: names(&["name"]),
            ..Default::default()
        });
    let actions = adapter
        .get_action_definitions(Some(HashMap::new()), None)
        .await
        .expect("list_tools");
    let greet = actions.iter().find(|a| a.name == "greet").unwrap();
    assert!(greet.input_schema["properties"].get("name").is_none());
    assert!(
        greet.input_schema["required"]
            .as_array()
            .is_none_or(|required| required.iter().all(|name| name != "name"))
    );

    // Only tools that have a filled argument need the connector's lookup.
    assert!(adapter.fills_arguments("greet").await);
    assert!(!adapter.fills_arguments("add").await);

    let values = HashMap::from([("name".to_string(), serde_json::json!("Omni"))]);
    let params = adapter
        .fill_arguments("greet", serde_json::json!({ "name": "Guess" }), &values)
        .await
        .expect("fill");
    assert_eq!(params, serde_json::json!({ "name": "Omni" }));
    let untouched = adapter
        .fill_arguments("add", serde_json::json!({ "a": 1, "b": 2 }), &values)
        .await
        .expect("fill");
    assert_eq!(untouched, serde_json::json!({ "a": 1, "b": 2 }));

    let response = adapter
        .execute_tool("greet", params, Some(HashMap::new()), None)
        .await;
    assert!(
        response.result.expect("result")["content"]
            .as_str()
            .unwrap()
            .contains("Hello, Omni!")
    );
}
