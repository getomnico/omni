//! Exercises the app's network path the way the device channel and updater use it, through the
//! user's proxy settings. Used by `proxy-test/run.sh`.
//!
//! probe <workspace origin> <device token> [extra https URL to download]

use std::process::ExitCode;
use std::sync::Arc;
use std::time::Duration;

use futures_util::StreamExt;
use omni_desktop_net::bridge::client_builder;
use omni_desktop_net::sse::SseParser;
use omni_desktop_net::{Bridge, ProxyCredentials, Resolver};

#[tokio::main]
async fn main() -> ExitCode {
    tracing_subscriber::fmt()
        .with_env_filter(std::env::var("RUST_LOG").unwrap_or_else(|_| "info".into()))
        .init();
    let args: Vec<String> = std::env::args().collect();
    if args.len() < 3 {
        eprintln!("usage: probe <origin> <device token> [extra url]");
        return ExitCode::from(2);
    }
    match run(&args[1], &args[2], args.get(3).map(String::as_str)).await {
        Ok(()) => {
            println!("RESULT ok");
            ExitCode::SUCCESS
        }
        Err(err) => {
            println!("RESULT failed: {err:#}");
            ExitCode::FAILURE
        }
    }
}

async fn run(origin: &str, token: &str, extra: Option<&str>) -> anyhow::Result<()> {
    let resolver = Arc::new(Resolver::from_system());
    println!(
        "settings: {} {:?}",
        resolver.system().source,
        resolver.system().config
    );
    let bridge = Bridge::start(resolver).await?;
    if let (Ok(username), Ok(password)) = (
        std::env::var("PROBE_PROXY_USER"),
        std::env::var("PROBE_PROXY_PASSWORD"),
    ) {
        // Stands in for the password the app would ask for and keep in the keychain.
        bridge.set_credentials(Some(ProxyCredentials { username, password }));
    }
    let client = client_builder(&bridge)
        .connect_timeout(Duration::from_secs(20))
        .build()?;

    // The device channel: an SSE stream, then a result posted back while the stream stays open.
    let response = client
        .get(format!("{origin}/api/desktop/channel"))
        .bearer_auth(token)
        .header("accept", "text/event-stream")
        .send()
        .await;
    let response = match response {
        Ok(response) => response,
        Err(err) => anyhow::bail!(
            "channel request failed: {err:#} (bridge: {:?})",
            bridge.last_error()
        ),
    };
    anyhow::ensure!(
        response.status().is_success(),
        "channel returned {} (bridge: {:?})",
        response.status(),
        bridge.last_error()
    );
    println!("route: {}", bridge.last_route().unwrap_or_default());
    let mut parser = SseParser::new();
    let mut stream = response.bytes_stream();
    let mut done = false;
    let deadline = tokio::time::Instant::now() + Duration::from_secs(30);
    while !done {
        let chunk = tokio::time::timeout_at(deadline, stream.next()).await?;
        let Some(chunk) = chunk else {
            anyhow::bail!("stream ended early")
        };
        for event in parser.push(&chunk?) {
            println!("event: {} {}", event.event, event.data);
            match event.event.as_str() {
                "tool_request" => {
                    let request: serde_json::Value = serde_json::from_str(&event.data)?;
                    let result = serde_json::json!({ "id": request["id"], "ok": true, "content": "hello from the probe", "error": null });
                    let posted = client
                        .post(format!("{origin}/api/desktop/channel/results"))
                        .bearer_auth(token)
                        .json(&result)
                        .send()
                        .await?;
                    anyhow::ensure!(
                        posted.status().is_success(),
                        "result POST returned {}",
                        posted.status()
                    );
                    println!("posted result");
                }
                "done" => done = true,
                _ => {}
            }
        }
    }

    // An update-sized download.
    let bytes = client
        .get(format!("{origin}/update.bin"))
        .send()
        .await?
        .error_for_status()?
        .bytes()
        .await?;
    anyhow::ensure!(
        bytes.len() == 5 * 1024 * 1024,
        "download was {} bytes",
        bytes.len()
    );
    println!("downloaded {} bytes", bytes.len());

    if let Some(url) = extra {
        let response = client.get(url).send().await?.error_for_status()?;
        let final_url = response.url().to_string();
        let length = response.bytes().await?.len();
        println!(
            "fetched {url} -> {final_url} ({length} bytes) via {}",
            bridge.last_route().unwrap_or_default()
        );
    }
    Ok(())
}
