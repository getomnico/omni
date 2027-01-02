//! End-to-end sync runs against a wiremock WebDAV server and a real connector-manager (with the
//! test environment's mock AI service behind it), so text extraction succeeds, comes back empty or
//! fails with the same HTTP statuses as in production.

mod common;

use std::collections::{BTreeSet, HashMap};

use common::{Fixture, MAX_EXTRACT_INPUT_BYTES};
use omni_connector_sdk::SyncType;
use omni_nextcloud_connector::config::NextcloudConfig;
use omni_nextcloud_connector::connector::NextcloudCredentials;
use omni_nextcloud_connector::models::NextcloudConnectorState;
use omni_nextcloud_connector::sync::run_sync;
use serde_json::Value as JsonValue;
use wiremock::matchers::{header, method, path};
use wiremock::{Mock, MockServer, ResponseTemplate};

const DAV_ROOT: &str = "/remote.php/dav/files/alice";
const DOCX_MIME: &str = "application/vnd.openxmlformats-officedocument.wordprocessingml.document";
const ODT_MIME: &str = "application/vnd.oasis.opendocument.text";

struct RemoteFile {
    name: &'static str,
    file_id: &'static str,
    etag: &'static str,
    content_type: &'static str,
}

const NOTES: RemoteFile = RemoteFile {
    name: "notes.txt",
    file_id: "1",
    etag: "n1",
    content_type: "text/plain",
};
/// Indexed before; the AI service cannot read its new version, so extraction answers HTTP 500.
const REPORT: RemoteFile = RemoteFile {
    name: "report.docx",
    file_id: "2",
    etag: "r2",
    content_type: DOCX_MIME,
};
/// Indexed before; its new version exceeds the extraction input limit (HTTP 413).
const MINUTES: RemoteFile = RemoteFile {
    name: "minutes.txt",
    file_id: "3",
    etag: "m2",
    content_type: "text/plain",
};
/// A format the extractor has no text for: extraction succeeds with an empty result.
const PHOTO: RemoteFile = RemoteFile {
    name: "photo.png",
    file_id: "4",
    etag: "p1",
    content_type: "image/png",
};
/// Indexed before (e.g. while Docling was enabled); the built-in extractor now returns no text.
const DRAFT: RemoteFile = RemoteFile {
    name: "draft.odt",
    file_id: "6",
    etag: "d2",
    content_type: ODT_MIME,
};
/// Known from the previous sync, no longer on the server.
const GONE_KEY: &str = "5";

fn propfind_entry(file: &RemoteFile) -> String {
    format!(
        r#"<d:response>
    <d:href>{DAV_ROOT}/{name}</d:href>
    <d:propstat>
      <d:prop>
        <d:resourcetype/>
        <d:displayname>{name}</d:displayname>
        <d:getcontenttype>{content_type}</d:getcontenttype>
        <d:getcontentlength>64</d:getcontentlength>
        <d:getetag>"{etag}"</d:getetag>
        <d:getlastmodified>Thu, 01 Jan 2024 00:00:00 GMT</d:getlastmodified>
        <oc:fileid>{file_id}</oc:fileid>
        <oc:size>64</oc:size>
        <oc:owner-id>alice</oc:owner-id>
      </d:prop>
    </d:propstat>
  </d:response>"#,
        name = file.name,
        content_type = file.content_type,
        etag = file.etag,
        file_id = file.file_id,
    )
}

async fn mount_listing(server: &MockServer) {
    let entries: Vec<String> = [&NOTES, &REPORT, &MINUTES, &PHOTO, &DRAFT]
        .into_iter()
        .map(propfind_entry)
        .collect();
    let body = format!(
        r#"<?xml version="1.0"?>
<d:multistatus xmlns:d="DAV:" xmlns:oc="http://owncloud.org/ns" xmlns:nc="http://nextcloud.org/ns">
  <d:response>
    <d:href>{DAV_ROOT}/</d:href>
    <d:propstat><d:prop><d:resourcetype><d:collection/></d:resourcetype></d:prop></d:propstat>
  </d:response>
  {}
</d:multistatus>"#,
        entries.join("\n")
    );
    Mock::given(method("PROPFIND"))
        .and(path(DAV_ROOT))
        .and(header("Depth", "infinity"))
        .respond_with(ResponseTemplate::new(207).set_body_string(body))
        .mount(server)
        .await;
}

async fn mount_download(server: &MockServer, file: &RemoteFile, body: Vec<u8>) {
    Mock::given(method("GET"))
        .and(path(format!("{DAV_ROOT}/{}", file.name)))
        .respond_with(ResponseTemplate::new(200).set_body_bytes(body))
        .mount(server)
        .await;
}

async fn downloaded_files(server: &MockServer) -> BTreeSet<String> {
    server
        .received_requests()
        .await
        .unwrap()
        .iter()
        .filter(|request| request.method.as_str() == "GET")
        .map(|request| {
            request
                .url
                .path()
                .trim_start_matches(&format!("{DAV_ROOT}/"))
                .to_string()
        })
        .collect()
}

fn doc_id(source_id: &str, key: &str) -> String {
    format!("nextcloud:{source_id}:{key}")
}

/// `(type, document_id)` of every event, sorted for order-independent comparison.
fn summarize(events: &[JsonValue]) -> Vec<(String, String)> {
    let mut summary: Vec<(String, String)> = events
        .iter()
        .map(|event| {
            (
                event["type"].as_str().unwrap().to_string(),
                event["document_id"].as_str().unwrap().to_string(),
            )
        })
        .collect();
    summary.sort();
    summary
}

fn event_for<'a>(events: &'a [JsonValue], document_id: &str) -> &'a JsonValue {
    events
        .iter()
        .find(|event| event["document_id"] == document_id)
        .unwrap_or_else(|| panic!("no event for {document_id}"))
}

async fn sync_once(
    fixture: &Fixture,
    server: &MockServer,
    source_id: &str,
    prior: NextcloudConnectorState,
) -> (String, NextcloudConnectorState) {
    sync_as(fixture, server, source_id, prior, SyncType::Incremental, 0).await
}

async fn sync_as(
    fixture: &Fixture,
    server: &MockServer,
    source_id: &str,
    prior: NextcloudConnectorState,
    sync_type: SyncType,
    max_file_size: u64,
) -> (String, NextcloudConnectorState) {
    let run_id = fixture.new_run(source_id, sync_type).await.unwrap();
    let ctx = fixture.context(source_id, &run_id, sync_type);
    let config = NextcloudConfig {
        server_url: server.uri(),
        base_path: "/".to_string(),
        extension_allowlist: vec![],
        extension_denylist: vec![],
        max_file_size,
        sync_enabled: true,
    };
    let credentials = NextcloudCredentials {
        username: "alice".to_string(),
        password: "secret".to_string(),
    };
    run_sync(config, credentials, Some(prior), ctx)
        .await
        .unwrap();

    let checkpoint = fixture
        .sdk_client
        .get_checkpoint(source_id)
        .await
        .unwrap()
        .expect("a completed sync promotes its checkpoint");
    (run_id, serde_json::from_value(checkpoint).unwrap())
}

fn etag<'a>(state: &'a NextcloudConnectorState, key: &str) -> Option<&'a str> {
    state.etags.get(key).map(String::as_str)
}

fn sorted_known_files(state: &NextcloudConnectorState) -> Vec<&str> {
    let mut keys: Vec<&str> = state.known_files.iter().map(String::as_str).collect();
    keys.sort();
    keys
}

#[tokio::test]
async fn extraction_errors_are_retried_without_deleting_indexed_documents() {
    let fixture = Fixture::new().await.unwrap();
    let server = MockServer::start().await;
    let source_id = fixture.seed_source(&server.uri()).await.unwrap();
    fixture
        .test_env
        .mock_ai_server
        .unreadable_files
        .lock()
        .unwrap()
        .insert(REPORT.name.to_string());

    let prior = NextcloudConnectorState {
        etags: HashMap::from([
            (REPORT.file_id.to_string(), "r1".to_string()),
            (MINUTES.file_id.to_string(), "m1".to_string()),
            (DRAFT.file_id.to_string(), "d1".to_string()),
            (GONE_KEY.to_string(), "g1".to_string()),
        ]),
        known_files: vec![
            REPORT.file_id.to_string(),
            MINUTES.file_id.to_string(),
            DRAFT.file_id.to_string(),
            GONE_KEY.to_string(),
        ],
        ..Default::default()
    };

    mount_listing(&server).await;
    mount_download(&server, &NOTES, b"Agenda for Monday".to_vec()).await;
    mount_download(&server, &REPORT, b"this is not a zip archive".to_vec()).await;
    mount_download(&server, &MINUTES, vec![b'x'; MAX_EXTRACT_INPUT_BYTES * 2]).await;
    mount_download(&server, &PHOTO, b"\x89PNG\r\n\x1a\n".to_vec()).await;
    mount_download(&server, &DRAFT, b"PK\x03\x04 odt bytes".to_vec()).await;

    let (first_run, after_first) = sync_once(&fixture, &server, &source_id, prior).await;

    let events = fixture.events(&first_run).await.unwrap();
    assert_eq!(
        summarize(&events),
        vec![
            (
                "document_created".to_string(),
                doc_id(&source_id, NOTES.file_id)
            ),
            ("document_deleted".to_string(), doc_id(&source_id, GONE_KEY)),
            (
                "document_deleted".to_string(),
                doc_id(&source_id, DRAFT.file_id)
            ),
        ],
        "failed extractions (report: 500, minutes: 413) must neither index nor delete; \
         only the file gone from the server and the one now without text are removed",
    );

    // The previously indexed etags survive a failed extraction, so the next sync retries the
    // file and updates the existing document instead of creating it anew.
    assert_eq!(etag(&after_first, REPORT.file_id), Some("r1"));
    assert_eq!(etag(&after_first, MINUTES.file_id), Some("m1"));
    assert_eq!(etag(&after_first, NOTES.file_id), Some("n1"));
    assert_eq!(etag(&after_first, PHOTO.file_id), Some("skipped:p1"));
    assert_eq!(etag(&after_first, DRAFT.file_id), Some("skipped:d2"));
    assert!(!after_first.etags.contains_key(GONE_KEY));
    assert_eq!(
        sorted_known_files(&after_first),
        vec![NOTES.file_id, REPORT.file_id, MINUTES.file_id],
        "files that failed extraction stay known, so they are not reported as deleted",
    );

    // Second sync: the report still cannot be extracted, the minutes now fit the limit.
    server.reset().await;
    mount_listing(&server).await;
    mount_download(&server, &NOTES, b"Agenda for Monday".to_vec()).await;
    mount_download(&server, &REPORT, b"this is not a zip archive".to_vec()).await;
    mount_download(&server, &MINUTES, b"Minutes, second revision".to_vec()).await;
    mount_download(&server, &PHOTO, b"\x89PNG\r\n\x1a\n".to_vec()).await;
    mount_download(&server, &DRAFT, b"PK\x03\x04 odt bytes".to_vec()).await;

    let (second_run, after_second) = sync_once(&fixture, &server, &source_id, after_first).await;

    assert_eq!(
        downloaded_files(&server).await,
        BTreeSet::from([REPORT.name.to_string(), MINUTES.name.to_string()]),
        "only failed extractions are retried; unchanged and unsupported files are not downloaded",
    );

    let events = fixture.events(&second_run).await.unwrap();
    assert_eq!(
        summarize(&events),
        vec![(
            "document_updated".to_string(),
            doc_id(&source_id, MINUTES.file_id)
        )],
    );
    let minutes_content_id = event_for(&events, &doc_id(&source_id, MINUTES.file_id))["content_id"]
        .as_str()
        .unwrap()
        .to_string();
    let minutes_content = fixture.content(&minutes_content_id).await.unwrap();
    assert!(
        minutes_content.contains("Minutes, second revision"),
        "unexpected content: {minutes_content}"
    );

    assert_eq!(etag(&after_second, MINUTES.file_id), Some("m2"));
    assert_eq!(etag(&after_second, REPORT.file_id), Some("r1"));
    assert_eq!(etag(&after_second, PHOTO.file_id), Some("skipped:p1"));
    assert_eq!(
        sorted_known_files(&after_second),
        vec![NOTES.file_id, REPORT.file_id, MINUTES.file_id],
    );
}

/// How a listing request for one folder goes wrong.
#[derive(Debug, Clone, Copy)]
enum ListingFailure {
    Status(u16),
    Truncated,
    NotWebDav,
}

impl ListingFailure {
    fn response(self) -> ResponseTemplate {
        match self {
            Self::Status(status) => ResponseTemplate::new(status),
            Self::Truncated => ResponseTemplate::new(207).set_body_string(format!(
                r#"<?xml version="1.0"?><d:multistatus xmlns:d="DAV:"><d:response><d:href>{DAV_ROOT}/</d:href></d:response>"#
            )),
            Self::NotWebDav => ResponseTemplate::new(200)
                .set_body_string("<html><body>Down for maintenance</body></html>"),
        }
    }
}

fn collection_entry(href: &str) -> String {
    format!(
        r#"<d:response><d:href>{href}</d:href><d:propstat><d:prop><d:resourcetype><d:collection/></d:resourcetype></d:prop></d:propstat></d:response>"#
    )
}

fn multistatus(entries: &[String]) -> ResponseTemplate {
    ResponseTemplate::new(207).set_body_string(format!(
        r#"<?xml version="1.0"?><d:multistatus xmlns:d="DAV:" xmlns:oc="http://owncloud.org/ns">{}</d:multistatus>"#,
        entries.join("")
    ))
}

async fn mount_propfind(server: &MockServer, url: &str, depth: &str, response: ResponseTemplate) {
    Mock::given(method("PROPFIND"))
        .and(path(url))
        .and(header("Depth", depth))
        .respond_with(response)
        .mount(server)
        .await;
}

/// Runs a sync over two previously indexed files, one of which only a complete listing could
/// find, and asserts that it fails without deleting anything or promoting a checkpoint.
async fn assert_sync_fails_without_deleting(fixture: &Fixture, server: &MockServer) {
    let source_id = fixture.seed_source(&server.uri()).await.unwrap();
    let run_id = fixture
        .new_run(&source_id, SyncType::Incremental)
        .await
        .unwrap();
    let ctx = fixture.context(&source_id, &run_id, SyncType::Incremental);
    let config = NextcloudConfig {
        server_url: server.uri(),
        base_path: "/".to_string(),
        extension_allowlist: vec![],
        extension_denylist: vec![],
        max_file_size: 0,
        sync_enabled: true,
    };
    let credentials = NextcloudCredentials {
        username: "alice".to_string(),
        password: "secret".to_string(),
    };
    let prior = NextcloudConnectorState {
        etags: HashMap::from([
            (NOTES.file_id.to_string(), NOTES.etag.to_string()),
            (REPORT.file_id.to_string(), REPORT.etag.to_string()),
        ]),
        known_files: vec![NOTES.file_id.to_string(), REPORT.file_id.to_string()],
        ..Default::default()
    };

    let error = run_sync(config, credentials, Some(prior), ctx)
        .await
        .expect_err("an incomplete listing must fail the sync");
    assert!(
        error.to_string().contains("Failed to list directory"),
        "unexpected error: {error}"
    );

    assert_eq!(
        fixture.events(&run_id).await.unwrap(),
        Vec::<JsonValue>::new()
    );
    assert_eq!(
        fixture.sdk_client.get_checkpoint(&source_id).await.unwrap(),
        None
    );
}

#[tokio::test]
async fn unlistable_root_fails_the_sync() {
    let fixture = Fixture::new().await.unwrap();
    for failure in [
        ListingFailure::Status(503),
        ListingFailure::Status(404),
        ListingFailure::Truncated,
        ListingFailure::NotWebDav,
    ] {
        let server = MockServer::start().await;
        Mock::given(method("PROPFIND"))
            .respond_with(failure.response())
            .mount(&server)
            .await;
        assert_sync_fails_without_deleting(&fixture, &server).await;
    }
}

#[tokio::test]
async fn unlistable_subfolder_fails_the_sync() {
    let fixture = Fixture::new().await.unwrap();
    let docs = format!("{DAV_ROOT}/docs");
    for failure in [
        ListingFailure::Status(500),
        ListingFailure::Status(404),
        ListingFailure::Truncated,
    ] {
        let server = MockServer::start().await;
        mount_propfind(&server, DAV_ROOT, "infinity", ResponseTemplate::new(403)).await;
        mount_propfind(
            &server,
            DAV_ROOT,
            "1",
            multistatus(&[
                collection_entry(&format!("{DAV_ROOT}/")),
                propfind_entry(&NOTES),
                collection_entry(&format!("{docs}/")),
            ]),
        )
        .await;
        mount_propfind(&server, &format!("{docs}/"), "1", failure.response()).await;
        assert_sync_fails_without_deleting(&fixture, &server).await;
    }
}

/// A state as the previous sync left it for `notes.txt`, plus a file that is gone.
fn synced_notes(href: &str) -> NextcloudConnectorState {
    NextcloudConnectorState {
        etags: HashMap::from([(NOTES.file_id.to_string(), NOTES.etag.to_string())]),
        known_files: vec![NOTES.file_id.to_string(), GONE_KEY.to_string()],
        paths: HashMap::from([(NOTES.file_id.to_string(), href.to_string())]),
    }
}

async fn mount_notes_only(server: &MockServer) {
    let body = format!(
        r#"<?xml version="1.0"?>
<d:multistatus xmlns:d="DAV:" xmlns:oc="http://owncloud.org/ns">{}</d:multistatus>"#,
        propfind_entry(&NOTES)
    );
    Mock::given(method("PROPFIND"))
        .and(path(DAV_ROOT))
        .respond_with(ResponseTemplate::new(207).set_body_string(body))
        .mount(server)
        .await;
    mount_download(server, &NOTES, b"notes".to_vec()).await;
}

#[tokio::test]
async fn full_sync_rereads_files_and_removes_deleted_ones() {
    let fixture = Fixture::new().await.unwrap();
    let server = MockServer::start().await;
    let source_id = fixture.seed_source(&server.uri()).await.unwrap();
    mount_notes_only(&server).await;

    let href = format!("{DAV_ROOT}/{}", NOTES.name);
    let (run_id, state) = sync_as(
        &fixture,
        &server,
        &source_id,
        synced_notes(&href),
        SyncType::Full,
        0,
    )
    .await;

    assert_eq!(
        summarize(&fixture.events(&run_id).await.unwrap()),
        vec![
            ("document_created".to_string(), doc_id(&source_id, "1")),
            ("document_deleted".to_string(), doc_id(&source_id, GONE_KEY)),
        ]
    );
    assert_eq!(sorted_known_files(&state), vec!["1"]);
}

#[tokio::test]
async fn moved_file_is_sent_again_although_its_etag_is_unchanged() {
    let fixture = Fixture::new().await.unwrap();
    let server = MockServer::start().await;
    let source_id = fixture.seed_source(&server.uri()).await.unwrap();
    mount_notes_only(&server).await;

    let old_href = format!("{DAV_ROOT}/old-name.txt");
    let (run_id, state) = sync_once(&fixture, &server, &source_id, synced_notes(&old_href)).await;

    let events = fixture.events(&run_id).await.unwrap();
    assert_eq!(
        event_for(&events, &doc_id(&source_id, "1"))["metadata"]["path"],
        format!("/{}", NOTES.name)
    );
    assert_eq!(state.paths["1"], format!("{DAV_ROOT}/{}", NOTES.name));
}

#[tokio::test]
async fn file_over_the_size_limit_is_removed() {
    let fixture = Fixture::new().await.unwrap();
    let server = MockServer::start().await;
    let source_id = fixture.seed_source(&server.uri()).await.unwrap();
    mount_notes_only(&server).await;

    let prior = synced_notes(&format!("{DAV_ROOT}/{}", NOTES.name));
    let (run_id, state) = sync_as(
        &fixture,
        &server,
        &source_id,
        prior,
        SyncType::Incremental,
        10,
    )
    .await;

    assert_eq!(
        summarize(&fixture.events(&run_id).await.unwrap()),
        vec![
            ("document_deleted".to_string(), doc_id(&source_id, "1")),
            ("document_deleted".to_string(), doc_id(&source_id, GONE_KEY)),
        ]
    );
    assert!(state.known_files.is_empty());
}
