//! The device channel: a server-sent event stream from the workspace that carries tool requests,
//! opened with the device token. Results go back by POST. Reconnects with backoff while running.

use std::future::Future;
use std::sync::Arc;
use std::sync::atomic::{AtomicBool, Ordering};
use std::time::{Duration, Instant};

use futures_util::StreamExt;
use omni_desktop_net::sse::{SseEvent, SseParser};
use rand::Rng;
use reqwest::{Client, StatusCode, header};
use serde::Serialize;
use serde_json::Value;
use tokio::sync::Notify;
use tokio_util::sync::CancellationToken;

use super::protocol::{
    RootAnnouncement, ToolRequest, ToolResult, parse_pick_folder, parse_tool_cancel,
    parse_tool_request,
};

const MIN_BACKOFF: Duration = Duration::from_secs(1);
const MAX_BACKOFF: Duration = Duration::from_secs(60);
/// A connection that stayed up this long counts as healthy, and the next failure starts the backoff over.
const HEALTHY: Duration = Duration::from_secs(60);
/// The workspace sends a ping every 25 seconds; this much silence means the stream is dead.
const IDLE_TIMEOUT: Duration = Duration::from_secs(70);
const ASLEEP_POLL: Duration = Duration::from_secs(2 * 60);
/// A workspace without the channel endpoints yet; check rarely.
const UNSUPPORTED_RETRY: Duration = Duration::from_secs(15 * 60);
const RESULT_ATTEMPTS: u32 = 3;

/// What the app does for the channel.
pub trait ChannelHost: Send + Sync + 'static {
    fn roots(&self) -> Vec<RootAnnouncement>;
    fn handle(&self, request: ToolRequest) -> impl Future<Output = ToolResult> + Send;
    /// The workspace stopped waiting for a request, for example because the user pressed Stop.
    fn cancel(&self, request_id: &str);
    /// The user asked, in the workspace, to share a folder. The result's content is the chosen
    /// folder as JSON, or null when the user cancelled.
    fn pick_folder(&self, request_id: String) -> impl Future<Output = ToolResult> + Send;
    /// Whether the workspace is asleep. Asked before every reconnect, so the app never wakes a
    /// workspace just to reconnect. Must not wake it itself; an error counts as asleep.
    fn is_asleep(&self) -> impl Future<Output = anyhow::Result<bool>> + Send;
    /// The device was revoked. The channel has stopped.
    fn on_revoked(&self);
    fn on_connected_change(&self, connected: bool);
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
enum Outcome {
    Revoked,
    Replaced,
    Unsupported,
    Failed,
    Stopped,
}

struct Inner<H> {
    origin: String,
    token: String,
    client: Client,
    host: Arc<H>,
    stop: CancellationToken,
    connected: AtomicBool,
    /// Set when the app has just seen the workspace awake, so the next reconnect needn't ask.
    known_awake: AtomicBool,
    wake: Notify,
}

pub struct DeviceChannel<H: ChannelHost> {
    inner: Arc<Inner<H>>,
}

impl<H: ChannelHost> DeviceChannel<H> {
    /// Starts the channel. It runs until `stop`, a revoke, or another connection taking over.
    pub fn start(origin: &str, token: &str, client: Client, host: Arc<H>) -> DeviceChannel<H> {
        let inner = Arc::new(Inner {
            origin: origin.trim_end_matches('/').to_owned(),
            token: token.to_owned(),
            client,
            host,
            stop: CancellationToken::new(),
            connected: AtomicBool::new(false),
            known_awake: AtomicBool::new(false),
            wake: Notify::new(),
        });
        tokio::spawn(run(inner.clone()));
        DeviceChannel { inner }
    }

    pub fn is_connected(&self) -> bool {
        self.inner.connected.load(Ordering::SeqCst)
    }

    pub fn stop(&self) {
        self.inner.stop.cancel();
        self.inner.set_connected(false);
    }

    /// Skips the wait before the next reconnect, for when the user just opened the workspace.
    pub fn nudge(&self) {
        self.inner.known_awake.store(true, Ordering::SeqCst);
        self.inner.wake.notify_one();
    }

    /// Tells the workspace about changed folders, if connected. Otherwise they're sent on the next connect.
    pub fn roots_changed(&self) {
        if self.is_connected() {
            tokio::spawn(send_roots(self.inner.clone()));
        }
    }
}

impl<H: ChannelHost> Drop for DeviceChannel<H> {
    fn drop(&mut self) {
        self.stop();
    }
}

impl<H: ChannelHost> Inner<H> {
    fn set_connected(&self, value: bool) {
        if self.connected.swap(value, Ordering::SeqCst) != value {
            self.host.on_connected_change(value);
        }
    }

    fn url(&self, path: &str) -> String {
        format!("{}{path}", self.origin)
    }

    async fn pause(&self, duration: Duration) {
        tokio::select! {
            () = tokio::time::sleep(duration) => {}
            () = self.wake.notified() => {}
            () = self.stop.cancelled() => {}
        }
    }
}

async fn run<H: ChannelHost>(inner: Arc<Inner<H>>) {
    let mut failures: u32 = 0;
    let mut first = true;
    while !inner.stop.is_cancelled() {
        if !first {
            let backoff = MAX_BACKOFF.min(MIN_BACKOFF * 2u32.pow(failures.min(10)));
            let jitter = rand::rng().random_range(0.0..0.5);
            inner.pause(backoff.mul_f64(0.5 + jitter)).await;
            if inner.stop.is_cancelled() {
                return;
            }
            let awake = inner.known_awake.swap(false, Ordering::SeqCst);
            // Can't tell counts as asleep, so a failing check never leads to a wake.
            if !awake && inner.host.is_asleep().await.unwrap_or(true) {
                inner.pause(ASLEEP_POLL).await;
                continue;
            }
        }
        first = false;
        let started = Instant::now();
        let outcome = connect_once(&inner).await;
        inner.set_connected(false);
        match outcome {
            Outcome::Stopped => return,
            Outcome::Revoked => {
                inner.stop.cancel();
                inner.host.on_revoked();
                return;
            }
            Outcome::Replaced => {
                tracing::info!("Another connection for this device took over; stopping");
                inner.stop.cancel();
                return;
            }
            Outcome::Unsupported => inner.pause(UNSUPPORTED_RETRY).await,
            Outcome::Failed => {
                failures = if started.elapsed() > HEALTHY {
                    0
                } else {
                    failures + 1
                }
            }
        }
    }
}

const APP_INSTANCE_HEADER: &str = "x-omni-app-instance";

/// Names this run of the app, so the workspace can tell a restart, which drops all running work,
/// from a dropped connection, after which the app still sends its results.
fn app_instance() -> &'static str {
    static INSTANCE: std::sync::OnceLock<String> = std::sync::OnceLock::new();
    INSTANCE.get_or_init(|| uuid::Uuid::new_v4().to_string())
}

async fn connect_once<H: ChannelHost>(inner: &Arc<Inner<H>>) -> Outcome {
    let request = inner
        .client
        .get(inner.url("/api/desktop/channel"))
        .bearer_auth(&inner.token)
        .header(header::ACCEPT, "text/event-stream")
        .header(header::CACHE_CONTROL, "no-store")
        .header(APP_INSTANCE_HEADER, app_instance())
        .send();
    let response = tokio::select! {
        () = inner.stop.cancelled() => return Outcome::Stopped,
        result = tokio::time::timeout(IDLE_TIMEOUT, request) => match result {
            Ok(Ok(response)) => response,
            Ok(Err(err)) => {
                tracing::warn!("Channel didn't connect: {err}");
                return Outcome::Failed;
            }
            Err(_) => return Outcome::Failed,
        },
    };
    match response.status() {
        StatusCode::UNAUTHORIZED | StatusCode::FORBIDDEN => return Outcome::Revoked,
        StatusCode::NOT_FOUND => return Outcome::Unsupported,
        _ => {}
    }
    let content_type = response
        .headers()
        .get(header::CONTENT_TYPE)
        .and_then(|v| v.to_str().ok())
        .unwrap_or_default()
        .to_owned();
    if !response.status().is_success() || !content_type.starts_with("text/event-stream") {
        tracing::warn!("Channel refused ({} {content_type})", response.status());
        return Outcome::Failed;
    }
    let mut stream = response.bytes_stream();
    let mut parser = SseParser::new();
    loop {
        let chunk = tokio::select! {
            () = inner.stop.cancelled() => return Outcome::Stopped,
            chunk = tokio::time::timeout(IDLE_TIMEOUT, stream.next()) => chunk,
        };
        let bytes = match chunk {
            Ok(Some(Ok(bytes))) => bytes,
            Ok(Some(Err(err))) => {
                tracing::warn!("Channel dropped: {err}");
                return Outcome::Failed;
            }
            Ok(None) | Err(_) => return Outcome::Failed,
        };
        for event in parser.push(&bytes) {
            if let Some(outcome) = on_event(inner, event) {
                return outcome;
            }
        }
    }
}

/// Returns an outcome when the event ends the connection.
fn on_event<H: ChannelHost>(inner: &Arc<Inner<H>>, event: SseEvent) -> Option<Outcome> {
    match event.event.as_str() {
        "ready" => {
            inner.set_connected(true);
            tokio::spawn(send_roots(inner.clone()));
            None
        }
        "tool_request" => {
            tokio::spawn(run_request(inner.clone(), event.data));
            None
        }
        "tool_cancel" => {
            match serde_json::from_str::<Value>(&event.data)
                .map_err(|e| e.to_string())
                .and_then(|raw| parse_tool_cancel(&raw).map_err(|e| e.message))
            {
                Ok(id) => inner.host.cancel(&id),
                Err(message) => tracing::warn!("Bad cancel: {message}"),
            }
            None
        }
        "pick_folder" => {
            match serde_json::from_str::<Value>(&event.data)
                .map_err(|e| e.to_string())
                .and_then(|raw| parse_pick_folder(&raw).map_err(|e| e.message))
            {
                Ok(id) => {
                    let inner = inner.clone();
                    tokio::spawn(async move {
                        let result = inner.host.pick_folder(id).await;
                        send_result(&inner, &result).await;
                    });
                }
                Err(message) => tracing::warn!("Bad folder request: {message}"),
            }
            None
        }
        "close" => Some(match close_reason(&event.data).as_deref() {
            Some("revoked") => Outcome::Revoked,
            Some("replaced") => Outcome::Replaced,
            _ => Outcome::Failed,
        }),
        _ => None,
    }
}

fn close_reason(data: &str) -> Option<String> {
    let parsed: Value = serde_json::from_str(data).ok()?;
    parsed.get("reason")?.as_str().map(str::to_owned)
}

async fn run_request<H: ChannelHost>(inner: Arc<Inner<H>>, data: String) {
    let raw: Value = match serde_json::from_str(&data) {
        Ok(raw) => raw,
        Err(err) => {
            tracing::warn!("Bad tool request: {err}");
            return;
        }
    };
    let result = match parse_tool_request(&raw) {
        Ok(request) => inner.host.handle(request).await,
        Err(bad) => {
            tracing::warn!("Bad tool request: {}", bad.message);
            let Some(id) = bad.id else { return };
            ToolResult::failure(&id, bad.message, None)
        }
    };
    send_result(&inner, &result).await;
}

async fn send_result<H: ChannelHost>(inner: &Inner<H>, result: &ToolResult) {
    for attempt in 1..=RESULT_ATTEMPTS {
        let sent = inner
            .client
            .post(inner.url("/api/desktop/channel/results"))
            .bearer_auth(&inner.token)
            .json(result)
            .send()
            .await;
        match sent {
            Ok(response) => {
                let status = response.status();
                // 404: the workspace gave up waiting or the id isn't ours. 409: already answered.
                if status.is_success()
                    || matches!(
                        status,
                        StatusCode::NOT_FOUND
                            | StatusCode::CONFLICT
                            | StatusCode::UNAUTHORIZED
                            | StatusCode::FORBIDDEN
                    )
                {
                    return;
                }
                if !status.is_server_error() {
                    tracing::warn!("Result {} refused ({status})", result.id);
                    return;
                }
            }
            Err(err) => tracing::warn!("Result {} not sent: {err}", result.id),
        }
        tokio::time::sleep(Duration::from_millis(500 * u64::from(attempt))).await;
    }
}

#[derive(Serialize)]
struct RootsBody {
    roots: Vec<RootAnnouncement>,
}

async fn send_roots<H: ChannelHost>(inner: Arc<Inner<H>>) {
    let body = RootsBody {
        roots: inner.host.roots(),
    };
    match inner
        .client
        .put(inner.url("/api/desktop/channel/roots"))
        .bearer_auth(&inner.token)
        .json(&body)
        .send()
        .await
    {
        Ok(response) if !response.status().is_success() => {
            tracing::warn!("Folders not sent ({})", response.status());
        }
        Ok(_) => {}
        Err(err) => tracing::warn!("Folders not sent: {err}"),
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::sync::Mutex;
    use std::sync::atomic::AtomicUsize;
    use tokio::io::{AsyncReadExt, AsyncWriteExt};
    use tokio::net::{TcpListener, TcpStream};
    use tokio::sync::mpsc;

    const TOKEN: &str = "device-token";

    #[derive(Default)]
    struct State {
        streams: Vec<mpsc::UnboundedSender<String>>,
        results: Vec<Value>,
        roots: Vec<Value>,
        connects: usize,
        status: u16,
    }

    #[derive(Clone)]
    struct FakeWorkspace {
        origin: String,
        state: Arc<Mutex<State>>,
    }

    impl FakeWorkspace {
        async fn start() -> FakeWorkspace {
            let listener = TcpListener::bind("127.0.0.1:0").await.unwrap();
            let origin = format!("http://{}", listener.local_addr().unwrap());
            let state = Arc::new(Mutex::new(State {
                status: 200,
                ..Default::default()
            }));
            let served = state.clone();
            tokio::spawn(async move {
                while let Ok((socket, _)) = listener.accept().await {
                    tokio::spawn(serve(socket, served.clone()));
                }
            });
            FakeWorkspace { origin, state }
        }

        fn write(&self, stream: usize, text: &str) {
            self.state.lock().unwrap().streams[stream]
                .send(text.to_owned())
                .unwrap();
        }

        async fn wait_for(&self, check: impl Fn(&State) -> bool) {
            let deadline = Instant::now() + Duration::from_secs(5);
            while !check(&self.state.lock().unwrap()) {
                assert!(Instant::now() < deadline, "timed out");
                tokio::time::sleep(Duration::from_millis(10)).await;
            }
        }
    }

    async fn serve(mut socket: TcpStream, state: Arc<Mutex<State>>) {
        let mut buf = Vec::new();
        let mut chunk = [0u8; 4096];
        let head_end = loop {
            let n = socket.read(&mut chunk).await.unwrap_or(0);
            if n == 0 {
                return;
            }
            buf.extend_from_slice(&chunk[..n]);
            if let Some(at) = buf.windows(4).position(|w| w == b"\r\n\r\n") {
                break at + 4;
            }
        };
        let head = String::from_utf8_lossy(&buf[..head_end]).to_string();
        let mut lines = head.lines();
        let mut first = lines.next().unwrap().split(' ');
        let (method, path) = (
            first.next().unwrap().to_owned(),
            first.next().unwrap().to_owned(),
        );
        let headers: Vec<(String, String)> = lines
            .filter_map(|l| l.split_once(':'))
            .map(|(k, v)| (k.trim().to_lowercase(), v.trim().to_owned()))
            .collect();
        let header = |name: &str| {
            headers
                .iter()
                .find(|(k, _)| k == name)
                .map(|(_, v)| v.clone())
        };
        let length: usize = header("content-length")
            .and_then(|v| v.parse().ok())
            .unwrap_or(0);
        while buf.len() < head_end + length {
            let n = socket.read(&mut chunk).await.unwrap_or(0);
            if n == 0 {
                break;
            }
            buf.extend_from_slice(&chunk[..n]);
        }
        let body = &buf[head_end..];
        let reply = |status: u16| {
            format!("HTTP/1.1 {status} X\r\ncontent-length: 0\r\nconnection: close\r\n\r\n")
        };
        if header("authorization").as_deref() != Some(&format!("Bearer {TOKEN}")) {
            let _ = socket.write_all(reply(401).as_bytes()).await;
            return;
        }
        match (method.as_str(), path.as_str()) {
            ("GET", "/api/desktop/channel") => {
                let (tx, mut rx) = mpsc::unbounded_channel::<String>();
                let status = {
                    let mut state = state.lock().unwrap();
                    state.connects += 1;
                    if state.status == 200 {
                        state.streams.push(tx);
                    }
                    state.status
                };
                if status != 200 {
                    let _ = socket.write_all(reply(status).as_bytes()).await;
                    return;
                }
                let start = "HTTP/1.1 200 OK\r\ncontent-type: text/event-stream\r\nconnection: close\r\n\r\n: ping\n\nevent: ready\ndata: {\"device_id\":\"dev-1\"}\n\n";
                if socket.write_all(start.as_bytes()).await.is_err() {
                    return;
                }
                while let Some(text) = rx.recv().await {
                    if socket.write_all(text.as_bytes()).await.is_err() {
                        return;
                    }
                }
            }
            ("POST", "/api/desktop/channel/results") => {
                state
                    .lock()
                    .unwrap()
                    .results
                    .push(serde_json::from_slice(body).unwrap());
                let _ = socket.write_all(reply(202).as_bytes()).await;
            }
            ("PUT", "/api/desktop/channel/roots") => {
                state
                    .lock()
                    .unwrap()
                    .roots
                    .push(serde_json::from_slice(body).unwrap());
                let _ = socket.write_all(reply(204).as_bytes()).await;
            }
            _ => {
                let _ = socket.write_all(reply(404).as_bytes()).await;
            }
        }
    }

    #[derive(Default)]
    struct Host {
        cancelled: Mutex<Vec<String>>,
        revoked: AtomicUsize,
        asleep: AtomicBool,
        asked: AtomicUsize,
    }

    impl ChannelHost for Host {
        fn roots(&self) -> Vec<RootAnnouncement> {
            vec![RootAnnouncement {
                root_id: "r1".into(),
                label: "project".into(),
                read_only: false,
                allow_commands: false,
            }]
        }

        async fn handle(&self, request: ToolRequest) -> ToolResult {
            let content = format!(
                "ran {:?} on {}",
                request.call.name(),
                request.call.subject()
            );
            ToolResult::success(&request.id, content, None)
        }

        fn cancel(&self, request_id: &str) {
            self.cancelled.lock().unwrap().push(request_id.into());
        }

        async fn pick_folder(&self, request_id: String) -> ToolResult {
            ToolResult::success(&request_id, "null".into(), None)
        }

        async fn is_asleep(&self) -> anyhow::Result<bool> {
            self.asked.fetch_add(1, Ordering::SeqCst);
            Ok(self.asleep.load(Ordering::SeqCst))
        }

        fn on_revoked(&self) {
            self.revoked.fetch_add(1, Ordering::SeqCst);
        }

        fn on_connected_change(&self, _connected: bool) {}
    }

    fn channel(ws: &FakeWorkspace, token: &str, host: Arc<Host>) -> DeviceChannel<Host> {
        let client = Client::builder().no_proxy().build().unwrap();
        DeviceChannel::start(&ws.origin, token, client, host)
    }

    async fn until(check: impl Fn() -> bool) {
        let deadline = Instant::now() + Duration::from_secs(5);
        while !check() {
            assert!(Instant::now() < deadline, "timed out");
            tokio::time::sleep(Duration::from_millis(10)).await;
        }
    }

    #[tokio::test]
    async fn sends_folders_after_ready_runs_requests_and_posts_results() {
        let ws = FakeWorkspace::start().await;
        let ch = channel(&ws, TOKEN, Arc::new(Host::default()));
        ws.wait_for(|s| s.roots.len() == 1).await;
        until(|| ch.is_connected()).await;
        assert_eq!(
            ws.state.lock().unwrap().roots[0],
            serde_json::json!({ "roots": [{ "root_id": "r1", "label": "project", "read_only": false, "allow_commands": false }] })
        );
        let request = r#"{"id":"q1","chat_id":"c1","root_id":"r1","tool":"local_read_file","input":{"path":"README.md"}}"#;
        ws.write(0, &format!("event: tool_request\ndata: {request}\n\n"));
        ws.write(0, "event: tool_request\ndata: {\"id\":\"q2\",\"chat_id\":\"c1\",\"root_id\":\"r1\",\"tool\":\"format_disk\",\"input\":{}}\n\n");
        ws.wait_for(|s| s.results.len() == 2).await;
        let results = ws.state.lock().unwrap().results.clone();
        let by_id = |id: &str| results.iter().find(|r| r["id"] == id).unwrap().clone();
        assert_eq!(
            by_id("q1"),
            serde_json::json!({ "id": "q1", "ok": true, "content": "ran LocalReadFile on README.md", "error": null, "command": null })
        );
        assert_eq!(by_id("q2")["ok"], false);
        assert!(
            by_id("q2")["error"]
                .as_str()
                .unwrap()
                .contains("Unknown tool")
        );
        ch.roots_changed();
        ws.wait_for(|s| s.roots.len() == 2).await;
    }

    #[tokio::test]
    async fn tool_cancel_events_reach_the_app_and_bad_ones_are_dropped() {
        let ws = FakeWorkspace::start().await;
        let host = Arc::new(Host::default());
        let ch = channel(&ws, TOKEN, host.clone());
        until(|| ch.is_connected()).await;
        ws.write(0, "event: tool_cancel\ndata: {\"id\":\"\"}\n\n");
        ws.write(0, "event: tool_cancel\ndata: {\"id\":\"q7\"}\n\n");
        until(|| host.cancelled.lock().unwrap().len() == 1).await;
        assert_eq!(*host.cancelled.lock().unwrap(), ["q7"]);
        assert!(ch.is_connected());
    }

    #[tokio::test]
    async fn a_revoked_device_stops_and_reports_it() {
        let ws = FakeWorkspace::start().await;
        let host = Arc::new(Host::default());
        let _ch = channel(&ws, "wrong", host.clone());
        until(|| host.revoked.load(Ordering::SeqCst) == 1).await;
        assert_eq!(ws.state.lock().unwrap().connects, 0);
    }

    #[tokio::test]
    async fn close_events_revoked_reports_and_replaced_stops_without_reconnecting() {
        let ws = FakeWorkspace::start().await;
        let host = Arc::new(Host::default());
        let ch = channel(&ws, TOKEN, host.clone());
        until(|| ch.is_connected()).await;
        ws.write(0, "event: close\ndata: {\"reason\":\"replaced\"}\n\n");
        until(|| !ch.is_connected()).await;
        tokio::time::sleep(Duration::from_millis(1500)).await;
        assert_eq!(ws.state.lock().unwrap().connects, 1);
        assert_eq!(host.revoked.load(Ordering::SeqCst), 0);

        let second = channel(&ws, TOKEN, host.clone());
        until(|| second.is_connected()).await;
        ws.write(1, "event: close\ndata: {\"reason\":\"revoked\"}\n\n");
        until(|| host.revoked.load(Ordering::SeqCst) == 1).await;
    }

    #[tokio::test]
    async fn reconnects_after_a_drop_but_not_while_the_workspace_is_asleep() {
        let ws = FakeWorkspace::start().await;
        let host = Arc::new(Host::default());
        host.asleep.store(true, Ordering::SeqCst);
        let ch = channel(&ws, TOKEN, host.clone());
        until(|| ch.is_connected()).await;
        assert_eq!(
            host.asked.load(Ordering::SeqCst),
            0,
            "the first connect follows the app opening the workspace"
        );

        ws.state.lock().unwrap().streams.clear();
        until(|| host.asked.load(Ordering::SeqCst) == 1).await;
        tokio::time::sleep(Duration::from_millis(200)).await;
        assert_eq!(
            ws.state.lock().unwrap().connects,
            1,
            "no reconnect to a sleeping workspace"
        );

        // The user opens the workspace, which wakes it; the app nudges the channel.
        host.asleep.store(false, Ordering::SeqCst);
        ch.nudge();
        ws.wait_for(|s| s.connects == 2).await;
        until(|| ch.is_connected()).await;
        assert_eq!(host.asked.load(Ordering::SeqCst), 1);
    }

    #[tokio::test]
    async fn server_errors_back_off_and_retry() {
        let ws = FakeWorkspace::start().await;
        ws.state.lock().unwrap().status = 502;
        let ch = channel(&ws, TOKEN, Arc::new(Host::default()));
        ws.wait_for(|s| s.connects == 1).await;
        ws.state.lock().unwrap().status = 200;
        until(|| ch.is_connected()).await;
        assert_eq!(ws.state.lock().unwrap().connects, 2);
    }

    #[tokio::test]
    async fn folder_requests_are_answered() {
        let ws = FakeWorkspace::start().await;
        let ch = channel(&ws, TOKEN, Arc::new(Host::default()));
        until(|| ch.is_connected()).await;
        ws.write(0, "event: pick_folder\ndata: {\"id\":\"p1\"}\n\n");
        ws.wait_for(|s| s.results.len() == 1).await;
        assert_eq!(ws.state.lock().unwrap().results[0]["id"], "p1");
    }
}
