//! End-to-end sync runs against a wiremock WebDAV server and a real connector-manager (with the
//! test environment's mock AI service behind it), so text extraction succeeds, comes back empty or
//! fails with the same HTTP statuses as in production.

mod common;

use std::collections::{BTreeSet, HashMap, HashSet};

use common::{Fixture, MAX_EXTRACT_INPUT_BYTES};
use omni_connector_sdk::SyncType;
use omni_nextcloud_connector::config::NextcloudConfig;
use omni_nextcloud_connector::connector::NextcloudCredentials;
use omni_nextcloud_connector::models::{NextcloudConnectorState, PendingChanges};
use omni_nextcloud_connector::sync::run_sync;
use serde_json::{Value as JsonValue, json};
use wiremock::matchers::{header, method, path, path_regex, query_param, query_param_is_missing};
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
    mount_sharing(server).await;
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
        .filter(|request| {
            request.method.as_str() == "GET" && request.url.path().starts_with(DAV_ROOT)
        })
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

/// Lets Omni hold the document of a file that is no longer on the server.
async fn hold_gone_document(fixture: &Fixture, source_id: &str) {
    fixture
        .hold_documents(source_id, &[doc_id(source_id, GONE_KEY)])
        .await
        .unwrap();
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
    run(
        fixture,
        server,
        source_id,
        prior,
        None,
        sync_type,
        max_file_size,
    )
    .await
}

async fn run(
    fixture: &Fixture,
    server: &MockServer,
    source_id: &str,
    prior: NextcloudConnectorState,
    pending: Option<PendingChanges>,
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
    run_sync(config, credentials, Some(prior), pending, ctx)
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
    hold_gone_document(&fixture, &source_id).await;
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
        access: sent_to_alice(&[REPORT.file_id, MINUTES.file_id, DRAFT.file_id]),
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

    // What the indexer does with the removal.
    sqlx::query("DELETE FROM documents WHERE source_id = $1")
        .bind(&source_id)
        .execute(fixture.pool())
        .await
        .unwrap();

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
    mount_sharing(server).await;
    let source_id = fixture.seed_source(&server.uri()).await.unwrap();
    fixture
        .hold_documents(
            &source_id,
            &[NOTES.file_id, REPORT.file_id, GONE_KEY].map(|key| doc_id(&source_id, key)),
        )
        .await
        .unwrap();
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
        access: sent_to_alice(&[NOTES.file_id, REPORT.file_id]),
        ..Default::default()
    };

    let error = run_sync(config, credentials, Some(prior), None, ctx)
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
        ListingFailure::Status(401),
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
/// The recorded access of files only alice can open.
fn sent_to_alice(keys: &[&str]) -> HashMap<String, Option<String>> {
    let access = r#"{"public":false,"users":["alice@example.com"],"groups":[]}"#;
    keys.iter()
        .map(|key| (key.to_string(), Some(access.to_string())))
        .collect()
}

fn synced_notes(href: &str) -> NextcloudConnectorState {
    NextcloudConnectorState {
        etags: HashMap::from([(NOTES.file_id.to_string(), NOTES.etag.to_string())]),
        known_files: vec![NOTES.file_id.to_string(), GONE_KEY.to_string()],
        paths: HashMap::from([(NOTES.file_id.to_string(), href.to_string())]),
        ..Default::default()
    }
}

async fn mount_notes_only(server: &MockServer) {
    mount_sharing(server).await;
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
    hold_gone_document(&fixture, &source_id).await;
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

#[tokio::test]
async fn documents_stay_when_the_account_shows_no_file() {
    let fixture = Fixture::new().await.unwrap();
    let server = MockServer::start().await;
    let source_id = fixture.seed_source(&server.uri()).await.unwrap();
    mount_sharing(&server).await;
    mount_propfind(
        &server,
        DAV_ROOT,
        "infinity",
        multistatus(&[collection_entry(&format!("{DAV_ROOT}/"))]),
    )
    .await;
    hold_gone_document(&fixture, &source_id).await;

    let prior = synced_notes(&format!("{DAV_ROOT}/{}", NOTES.name));
    let (run_id, state) = sync_once(&fixture, &server, &source_id, prior).await;

    assert!(fixture.events(&run_id).await.unwrap().is_empty());
    assert_eq!(sorted_known_files(&state), vec![NOTES.file_id, GONE_KEY]);
    assert!(state.etags.is_empty());
}

fn ocs(data: JsonValue) -> ResponseTemplate {
    ResponseTemplate::new(200).set_body_json(json!({ "ocs": { "meta": {}, "data": data } }))
}

/// A user directory with alice, bob and carol, and nothing shared.
async fn mount_sharing(server: &MockServer) {
    let cards: String = ["alice", "bob", "carol"]
        .iter()
        .map(|user| {
            format!(
                "<d:response><d:propstat><d:prop><card:address-data>BEGIN:VCARD\nUID:{user}\nEMAIL:{user}@example.com\nEND:VCARD\n</card:address-data></d:prop></d:propstat></d:response>"
            )
        })
        .collect();
    Mock::given(method("REPORT"))
        .respond_with(ResponseTemplate::new(207).set_body_string(format!(
            r#"<d:multistatus xmlns:d="DAV:" xmlns:card="urn:ietf:params:xml:ns:carddav">{cards}</d:multistatus>"#
        )))
        .with_priority(10)
        .mount(server)
        .await;
    Mock::given(method("GET"))
        .and(path_regex("^/ocs/v2.php/apps/files_sharing/"))
        .respond_with(ocs(json!([])))
        .with_priority(10)
        .mount(server)
        .await;
}

const SHARES: &str = "/ocs/v2.php/apps/files_sharing/api/v1/shares";
const INHERITED: &str = "/ocs/v2.php/apps/files_sharing/api/v1/shares/inherited";

const PLAN: RemoteFile = RemoteFile {
    name: "team/plan.txt",
    file_id: "7",
    etag: "t1",
    content_type: "text/plain",
};

fn share(share_type: u32, share_with: &str, permissions: u32, path: &str) -> JsonValue {
    json!({
        "share_type": share_type,
        "share_with": share_with,
        "permissions": permissions,
        "path": path,
    })
}

/// `notes.txt` in the root and `team/plan.txt` in a folder.
async fn mount_team_files(server: &MockServer) {
    mount_sharing(server).await;
    mount_propfind(
        server,
        DAV_ROOT,
        "infinity",
        multistatus(&[
            collection_entry(&format!("{DAV_ROOT}/")),
            propfind_entry(&NOTES),
            collection_entry(&format!("{DAV_ROOT}/team/")),
            propfind_entry(&PLAN),
        ]),
    )
    .await;
    mount_download(server, &NOTES, b"notes".to_vec()).await;
    mount_download(server, &PLAN, b"plan".to_vec()).await;
}

/// The shares of the folder `/team` itself, above it, and on the files inside it.
async fn mount_team_shares(
    server: &MockServer,
    own: JsonValue,
    above: JsonValue,
    inside: JsonValue,
) {
    for (url, subfiles, data) in [(SHARES, false, own), (SHARES, true, inside)] {
        let mock = Mock::given(method("GET"))
            .and(path(url))
            .and(query_param("path", "/team"));
        let mock = if subfiles {
            mock.and(query_param("subfiles", "true"))
        } else {
            mock.and(query_param_is_missing("subfiles"))
        };
        mock.respond_with(ocs(data))
            .with_priority(1)
            .mount(server)
            .await;
    }
    Mock::given(method("GET"))
        .and(path(INHERITED))
        .and(query_param("path", "/team"))
        .respond_with(ocs(above))
        .with_priority(1)
        .mount(server)
        .await;
}

async fn mount_group(server: &MockServer, group: &str, response: ResponseTemplate) {
    Mock::given(method("GET"))
        .and(path(format!("/ocs/v2.php/cloud/groups/{group}")))
        .respond_with(response)
        .with_priority(1)
        .mount(server)
        .await;
}

fn document<'a>(events: &'a [JsonValue], source_id: &str, file: &RemoteFile) -> &'a JsonValue {
    event_for(events, &doc_id(source_id, file.file_id))
}

fn group_event(events: &[JsonValue]) -> &JsonValue {
    events
        .iter()
        .find(|event| event["type"] == "group_membership_sync")
        .expect("no group membership event")
}

#[tokio::test]
async fn files_carry_the_access_of_their_shares_and_follow_changes() {
    let fixture = Fixture::new().await.unwrap();
    let server = MockServer::start().await;
    let source_id = fixture.seed_source(&server.uri()).await.unwrap();
    let group = format!("nextcloud-group:{source_id}:finance");
    mount_team_files(&server).await;
    mount_team_shares(
        &server,
        json!([share(1, "finance", 1, "/team")]),
        json!([share(0, "carol", 1, "/parent")]),
        json!([
            share(0, "bob", 1, "/team/plan.txt"),
            share(3, "token", 1, "/team/plan.txt"),
        ]),
    )
    .await;
    mount_group(&server, "finance", ocs(json!({ "users": ["bob"] }))).await;

    let (first_run, first) = sync_once(&fixture, &server, &source_id, Default::default()).await;

    let events = fixture.events(&first_run).await.unwrap();
    assert_eq!(
        document(&events, &source_id, &PLAN)["permissions"],
        json!({
            "public": false,
            "users": ["alice@example.com", "bob@example.com", "carol@example.com"],
            "groups": [group],
        })
    );
    assert_eq!(
        document(&events, &source_id, &NOTES)["permissions"],
        json!({ "public": false, "users": ["alice@example.com"], "groups": [] })
    );
    assert_eq!(group_event(&events)["group_email"], json!(group));
    assert_eq!(
        group_event(&events)["member_emails"],
        json!(["bob@example.com"])
    );

    // The shares are gone, and no file changed.
    server.reset().await;
    mount_team_files(&server).await;
    let (second_run, second) = sync_once(&fixture, &server, &source_id, first).await;

    let events = fixture.events(&second_run).await.unwrap();
    assert_eq!(
        summarize(&events),
        vec![(
            "document_updated".to_string(),
            doc_id(&source_id, PLAN.file_id)
        )]
    );
    assert_eq!(
        events[0]["permissions"],
        json!({ "public": false, "users": ["alice@example.com"], "groups": [] })
    );

    let (third_run, _) = sync_once(&fixture, &server, &source_id, second).await;
    assert_eq!(
        fixture.events(&third_run).await.unwrap(),
        Vec::<JsonValue>::new()
    );
}

#[tokio::test]
async fn files_with_unreadable_shares_are_left_alone() {
    let fixture = Fixture::new().await.unwrap();
    let server = MockServer::start().await;
    let source_id = fixture.seed_source(&server.uri()).await.unwrap();
    mount_team_files(&server).await;
    Mock::given(method("GET"))
        .and(path(SHARES))
        .and(query_param("path", "/team"))
        .respond_with(ResponseTemplate::new(500))
        .with_priority(1)
        .mount(&server)
        .await;

    let prior = NextcloudConnectorState {
        etags: HashMap::from([(PLAN.file_id.to_string(), "t0".to_string())]),
        known_files: vec![PLAN.file_id.to_string()],
        ..Default::default()
    };
    let (run_id, state) = sync_once(&fixture, &server, &source_id, prior).await;

    assert_eq!(
        summarize(&fixture.events(&run_id).await.unwrap()),
        vec![(
            "document_created".to_string(),
            doc_id(&source_id, NOTES.file_id)
        )],
        "the unreadable folder's file is neither sent nor deleted"
    );
    assert_eq!(etag(&state, PLAN.file_id), Some("t0"));
    assert_eq!(sorted_known_files(&state), vec!["1", "7"]);
}

#[tokio::test]
async fn a_group_whose_members_are_denied_grants_nothing() {
    let fixture = Fixture::new().await.unwrap();
    let server = MockServer::start().await;
    let source_id = fixture.seed_source(&server.uri()).await.unwrap();
    mount_team_files(&server).await;
    mount_team_shares(
        &server,
        json!([share(1, "finance", 1, "/team")]),
        json!([]),
        json!([]),
    )
    .await;
    mount_group(&server, "finance", ResponseTemplate::new(403)).await;

    let (run_id, _) = sync_once(&fixture, &server, &source_id, Default::default()).await;

    let events = fixture.events(&run_id).await.unwrap();
    assert_eq!(group_event(&events)["member_emails"], json!([]));
}

#[tokio::test]
async fn changes_of_a_run_that_did_not_count_are_sent_again() {
    let fixture = Fixture::new().await.unwrap();
    let server = MockServer::start().await;
    let source_id = fixture.seed_source(&server.uri()).await.unwrap();
    hold_gone_document(&fixture, &source_id).await;
    mount_team_files(&server).await;

    let (_, synced) = sync_once(&fixture, &server, &source_id, Default::default()).await;
    // A later run sent a change to the plan, and a new file that is gone by now.
    let pending = PendingChanges {
        sync_run_id: "a run whose checkpoint didn't count".to_string(),
        file_keys: [PLAN.file_id.to_string(), GONE_KEY.to_string()].into(),
        gone: HashSet::new(),
    };
    let (run_id, state) = run(
        &fixture,
        &server,
        &source_id,
        synced,
        Some(pending),
        SyncType::Incremental,
        0,
    )
    .await;

    assert_eq!(
        summarize(&fixture.events(&run_id).await.unwrap()),
        vec![
            ("document_deleted".to_string(), doc_id(&source_id, GONE_KEY)),
            (
                "document_updated".to_string(),
                doc_id(&source_id, PLAN.file_id)
            ),
        ]
    );
    assert_eq!(sorted_known_files(&state), vec!["1", "7"]);
}

#[tokio::test]
async fn changed_access_is_not_left_on_a_file_that_cannot_be_read() {
    let fixture = Fixture::new().await.unwrap();
    let server = MockServer::start().await;
    let source_id = fixture.seed_source(&server.uri()).await.unwrap();
    mount_team_files(&server).await;
    mount_team_shares(
        &server,
        json!([share(0, "bob", 1, "/team")]),
        json!([]),
        json!([]),
    )
    .await;
    let (_, first) = sync_once(&fixture, &server, &source_id, Default::default()).await;

    // Bob's share is gone, and the plan can't be downloaded.
    server.reset().await;
    Mock::given(method("GET"))
        .and(path(format!("{DAV_ROOT}/{}", PLAN.name)))
        .respond_with(ResponseTemplate::new(500))
        .with_priority(1)
        .mount(&server)
        .await;
    mount_team_files(&server).await;
    let (second_run, second) = sync_once(&fixture, &server, &source_id, first).await;

    assert_eq!(
        summarize(&fixture.events(&second_run).await.unwrap()),
        vec![(
            "document_deleted".to_string(),
            doc_id(&source_id, PLAN.file_id)
        )]
    );

    server.reset().await;
    mount_team_files(&server).await;
    let (third_run, _) = sync_once(&fixture, &server, &source_id, second).await;

    assert_eq!(
        summarize(&fixture.events(&third_run).await.unwrap()),
        vec![(
            "document_created".to_string(),
            doc_id(&source_id, PLAN.file_id)
        )]
    );
}

#[tokio::test]
async fn shares_the_account_may_not_see_add_nobody() {
    let fixture = Fixture::new().await.unwrap();
    let server = MockServer::start().await;
    let source_id = fixture.seed_source(&server.uri()).await.unwrap();
    mount_team_files(&server).await;
    Mock::given(method("GET"))
        .and(path(INHERITED))
        .and(query_param("path", "/team"))
        .respond_with(ResponseTemplate::new(403))
        .with_priority(1)
        .mount(&server)
        .await;

    let (run_id, _) = sync_once(&fixture, &server, &source_id, Default::default()).await;

    let events = fixture.events(&run_id).await.unwrap();
    assert_eq!(
        document(&events, &source_id, &PLAN)["permissions"],
        json!({ "public": false, "users": ["alice@example.com"], "groups": [] })
    );
}

#[tokio::test]
async fn a_file_shared_on_its_own_ignores_the_folder_it_was_put_in() {
    let fixture = Fixture::new().await.unwrap();
    let server = MockServer::start().await;
    let source_id = fixture.seed_source(&server.uri()).await.unwrap();
    mount_sharing(&server).await;
    let mounted = propfind_entry(&PLAN).replace(
        "<d:resourcetype/>",
        "<d:resourcetype/><nc:is-mount-root>true</nc:is-mount-root>",
    );
    mount_propfind(
        &server,
        DAV_ROOT,
        "infinity",
        multistatus(&[
            collection_entry(&format!("{DAV_ROOT}/")),
            collection_entry(&format!("{DAV_ROOT}/team/")),
            mounted,
        ]),
    )
    .await;
    mount_download(&server, &PLAN, b"plan".to_vec()).await;
    mount_team_shares(
        &server,
        json!([share(0, "bob", 1, "/team")]),
        json!([]),
        json!([]),
    )
    .await;
    Mock::given(method("GET"))
        .and(path(INHERITED))
        .and(query_param("path", "/team/plan.txt"))
        .respond_with(ocs(json!([share(0, "carol", 1, "/salaries")])))
        .with_priority(1)
        .mount(&server)
        .await;

    let (run_id, _) = sync_once(&fixture, &server, &source_id, Default::default()).await;

    let events = fixture.events(&run_id).await.unwrap();
    assert_eq!(
        document(&events, &source_id, &PLAN)["permissions"]["users"],
        json!(["alice@example.com", "carol@example.com"])
    );
}

#[tokio::test]
async fn a_group_whose_members_cannot_be_read_now_holds_its_files_back() {
    let fixture = Fixture::new().await.unwrap();
    let server = MockServer::start().await;
    let source_id = fixture.seed_source(&server.uri()).await.unwrap();
    mount_team_files(&server).await;
    mount_team_shares(
        &server,
        json!([share(1, "R+D", 1, "/team")]),
        json!([]),
        json!([]),
    )
    .await;
    // The id arrives at Nextcloud still encoded once after routing.
    mount_group(&server, "R%252BD", ResponseTemplate::new(500)).await;

    let (run_id, _) = sync_once(&fixture, &server, &source_id, Default::default()).await;

    assert_eq!(
        summarize(&fixture.events(&run_id).await.unwrap()),
        vec![(
            "document_created".to_string(),
            doc_id(&source_id, NOTES.file_id)
        )]
    );
}

#[tokio::test]
async fn the_note_of_a_counted_run_is_cleared() {
    let fixture = Fixture::new().await.unwrap();
    let server = MockServer::start().await;
    let source_id = fixture.seed_source(&server.uri()).await.unwrap();
    mount_team_files(&server).await;
    let (first_run, first) = sync_once(&fixture, &server, &source_id, Default::default()).await;

    let pending = PendingChanges {
        sync_run_id: first_run,
        file_keys: [PLAN.file_id.to_string()].into(),
        gone: HashSet::new(),
    };
    run(
        &fixture,
        &server,
        &source_id,
        first,
        Some(pending),
        SyncType::Incremental,
        0,
    )
    .await;

    let state: JsonValue = sqlx::query_scalar("SELECT connector_state FROM sources WHERE id = $1")
        .bind(&source_id)
        .fetch_one(fixture.pool())
        .await
        .unwrap();
    assert_eq!(state["pending"]["file_keys"], json!([]));
}

#[tokio::test]
async fn a_file_the_account_may_not_reshare_asks_for_no_shares() {
    let fixture = Fixture::new().await.unwrap();
    let server = MockServer::start().await;
    let source_id = fixture.seed_source(&server.uri()).await.unwrap();
    mount_sharing(&server).await;
    let read_only = propfind_entry(&PLAN).replace(
        "<d:resourcetype/>",
        "<d:resourcetype/><oc:permissions>SG</oc:permissions>",
    );
    mount_propfind(
        &server,
        DAV_ROOT,
        "infinity",
        multistatus(&[
            collection_entry(&format!("{DAV_ROOT}/")),
            collection_entry(&format!("{DAV_ROOT}/team/")),
            read_only,
        ]),
    )
    .await;
    mount_download(&server, &PLAN, b"plan".to_vec()).await;
    // What Nextcloud 32 answers for the shares above a folder that can't be reshared.
    Mock::given(method("GET"))
        .and(path(INHERITED))
        .respond_with(ResponseTemplate::new(500))
        .with_priority(1)
        .mount(&server)
        .await;

    let (run_id, _) = sync_once(&fixture, &server, &source_id, Default::default()).await;

    let events = fixture.events(&run_id).await.unwrap();
    assert_eq!(
        document(&events, &source_id, &PLAN)["permissions"],
        json!({ "public": false, "users": ["alice@example.com"], "groups": [] })
    );
}

#[tokio::test]
async fn a_document_indexed_without_access_is_removed_when_it_cannot_be_sent_again() {
    let fixture = Fixture::new().await.unwrap();
    let server = MockServer::start().await;
    let source_id = fixture.seed_source(&server.uri()).await.unwrap();
    Mock::given(method("GET"))
        .and(path(format!("{DAV_ROOT}/{}", PLAN.name)))
        .respond_with(ResponseTemplate::new(500))
        .with_priority(1)
        .mount(&server)
        .await;
    mount_team_files(&server).await;

    // As a version without permissions left it.
    let prior = NextcloudConnectorState {
        etags: HashMap::from([(PLAN.file_id.to_string(), PLAN.etag.to_string())]),
        known_files: vec![PLAN.file_id.to_string()],
        ..Default::default()
    };
    let (run_id, _) = sync_once(&fixture, &server, &source_id, prior).await;

    assert_eq!(
        summarize(&fixture.events(&run_id).await.unwrap()),
        vec![
            (
                "document_created".to_string(),
                doc_id(&source_id, NOTES.file_id)
            ),
            (
                "document_deleted".to_string(),
                doc_id(&source_id, PLAN.file_id)
            ),
        ]
    );
}

#[tokio::test]
async fn documents_the_connector_has_no_record_of_are_removed() {
    let fixture = Fixture::new().await.unwrap();
    let server = MockServer::start().await;
    let source_id = fixture.seed_source(&server.uri()).await.unwrap();
    mount_notes_only(&server).await;
    // Such as those of an older release, or of a folder that is no longer synced.
    let other = "nextcloud:an-older-id-format".to_string();
    fixture
        .hold_documents(
            &source_id,
            &[
                doc_id(&source_id, NOTES.file_id),
                doc_id(&source_id, GONE_KEY),
                other.clone(),
            ],
        )
        .await
        .unwrap();

    let (run_id, state) = sync_once(&fixture, &server, &source_id, Default::default()).await;

    assert_eq!(
        summarize(&fixture.events(&run_id).await.unwrap()),
        vec![
            (
                "document_created".to_string(),
                doc_id(&source_id, NOTES.file_id)
            ),
            ("document_deleted".to_string(), doc_id(&source_id, GONE_KEY)),
            ("document_deleted".to_string(), other),
        ]
    );
    assert_eq!(sorted_known_files(&state), vec![NOTES.file_id]);
}

#[tokio::test]
async fn a_file_whose_document_waited_for_removal_is_sent_again_when_it_is_back() {
    let fixture = Fixture::new().await.unwrap();
    let server = MockServer::start().await;
    let source_id = fixture.seed_source(&server.uri()).await.unwrap();
    mount_notes_only(&server).await;
    // So many that the second sync has to confirm them.
    let keys: Vec<String> = (100..200).map(|key| key.to_string()).collect();
    let mut held: Vec<String> = keys.iter().map(|key| doc_id(&source_id, key)).collect();
    held.push(doc_id(&source_id, MINUTES.file_id));
    fixture.hold_documents(&source_id, &held).await.unwrap();
    let prior = NextcloudConnectorState {
        etags: HashMap::from([(MINUTES.file_id.to_string(), MINUTES.etag.to_string())]),
        known_files: keys
            .iter()
            .cloned()
            .chain([MINUTES.file_id.to_string()])
            .collect(),
        access: sent_to_alice(&[MINUTES.file_id]),
        ..Default::default()
    };

    let (first_run, first) = sync_once(&fixture, &server, &source_id, prior).await;
    assert_eq!(
        summarize(&fixture.events(&first_run).await.unwrap()),
        vec![(
            "document_created".to_string(),
            doc_id(&source_id, NOTES.file_id)
        )]
    );
    assert_eq!(first.known_files.len(), 102);

    // The minutes are back with the same ETag, but can't be downloaded.
    server.reset().await;
    mount_sharing(&server).await;
    mount_propfind(
        &server,
        DAV_ROOT,
        "infinity",
        multistatus(&[propfind_entry(&NOTES), propfind_entry(&MINUTES)]),
    )
    .await;
    mount_download(&server, &NOTES, b"notes".to_vec()).await;
    let (second_run, second) = sync_once(&fixture, &server, &source_id, first).await;
    assert_eq!(
        summarize(&fixture.events(&second_run).await.unwrap()),
        vec![(
            "document_deleted".to_string(),
            doc_id(&source_id, MINUTES.file_id)
        )]
    );

    mount_download(&server, &MINUTES, b"minutes".to_vec()).await;
    let (third_run, _) = sync_once(&fixture, &server, &source_id, second).await;
    assert_eq!(
        summarize(&fixture.events(&third_run).await.unwrap()),
        vec![(
            "document_created".to_string(),
            doc_id(&source_id, MINUTES.file_id)
        )]
    );
}

#[tokio::test]
async fn a_document_that_waited_for_removal_goes_when_its_file_is_back_without_shares() {
    let fixture = Fixture::new().await.unwrap();
    let server = MockServer::start().await;
    let source_id = fixture.seed_source(&server.uri()).await.unwrap();
    mount_team_files(&server).await;
    Mock::given(method("GET"))
        .and(path(SHARES))
        .and(query_param("path", "/team"))
        .respond_with(ResponseTemplate::new(500))
        .with_priority(1)
        .mount(&server)
        .await;
    fixture
        .hold_documents(&source_id, &[doc_id(&source_id, PLAN.file_id)])
        .await
        .unwrap();
    let key = PLAN.file_id.to_string();
    let prior = NextcloudConnectorState {
        known_files: vec![key.clone()],
        access: HashMap::from([(key.clone(), None)]),
        waiting: HashSet::from([key]),
        ..Default::default()
    };

    let (run_id, state) = sync_once(&fixture, &server, &source_id, prior).await;

    assert_eq!(
        summarize(&fixture.events(&run_id).await.unwrap()),
        vec![
            (
                "document_created".to_string(),
                doc_id(&source_id, NOTES.file_id)
            ),
            (
                "document_deleted".to_string(),
                doc_id(&source_id, PLAN.file_id)
            ),
        ]
    );
    assert!(state.waiting.is_empty());
}

#[tokio::test]
async fn files_whose_documents_are_not_in_the_index_yet_wait_too() {
    let fixture = Fixture::new().await.unwrap();
    let server = MockServer::start().await;
    let source_id = fixture.seed_source(&server.uri()).await.unwrap();
    let keys: Vec<String> = (100..200).map(|key| key.to_string()).collect();
    let prior = |keys: &[String]| NextcloudConnectorState {
        known_files: keys.to_vec(),
        ..Default::default()
    };

    // Many at once.
    mount_notes_only(&server).await;
    let (run_id, state) = sync_once(&fixture, &server, &source_id, prior(&keys)).await;
    assert_eq!(
        summarize(&fixture.events(&run_id).await.unwrap()),
        vec![(
            "document_created".to_string(),
            doc_id(&source_id, NOTES.file_id)
        )]
    );
    assert_eq!(state.waiting.len(), keys.len());

    // Everything.
    server.reset().await;
    mount_sharing(&server).await;
    mount_propfind(
        &server,
        DAV_ROOT,
        "infinity",
        multistatus(&[collection_entry(&format!("{DAV_ROOT}/"))]),
    )
    .await;
    let (run_id, state) = sync_once(&fixture, &server, &source_id, prior(&keys[..3])).await;
    assert!(fixture.events(&run_id).await.unwrap().is_empty());
    assert_eq!(state.waiting.len(), 3);
}

#[tokio::test]
async fn a_file_missed_by_a_run_that_did_not_count_loses_its_document_when_back_without_shares() {
    let fixture = Fixture::new().await.unwrap();
    let server = MockServer::start().await;
    let source_id = fixture.seed_source(&server.uri()).await.unwrap();
    mount_team_files(&server).await;
    Mock::given(method("GET"))
        .and(path(SHARES))
        .and(query_param("path", "/team"))
        .respond_with(ResponseTemplate::new(500))
        .with_priority(1)
        .mount(&server)
        .await;
    let key = PLAN.file_id.to_string();
    let pending = PendingChanges {
        sync_run_id: "a run whose checkpoint didn't count".to_string(),
        file_keys: [key.clone()].into(),
        gone: [key].into(),
    };

    let (run_id, _) = run(
        &fixture,
        &server,
        &source_id,
        Default::default(),
        Some(pending),
        SyncType::Incremental,
        0,
    )
    .await;

    assert!(
        summarize(&fixture.events(&run_id).await.unwrap()).contains(&(
            "document_deleted".to_string(),
            doc_id(&source_id, PLAN.file_id)
        ))
    );
}
