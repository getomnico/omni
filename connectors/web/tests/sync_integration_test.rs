mod common;

use anyhow::Result;
use async_trait::async_trait;
use omni_web_connector::config::WebSourceConfig;
use omni_web_connector::models::WebPage;
use omni_web_connector::sync::{CrawlResult, PageSource};
use shared::models::SyncStatus;
use std::sync::Arc;
use tokio::sync::mpsc;

use common::WebConnectorTestFixture;

/// Mock page source that returns predefined pages
struct MockPageSource {
    pages: Vec<WebPage>,
    failed_urls: Vec<String>,
}

impl MockPageSource {
    fn new(pages: Vec<WebPage>) -> Self {
        Self {
            pages,
            failed_urls: vec![],
        }
    }

    fn from_html_pages(pages: Vec<(&str, &str)>) -> Self {
        let web_pages: Vec<WebPage> = pages
            .into_iter()
            .filter_map(|(url, html)| WebPage::from_html(url.to_string(), html).ok())
            .collect();
        Self::new(web_pages)
    }
}

#[async_trait]
impl PageSource for MockPageSource {
    async fn crawl(
        &self,
        _config: &WebSourceConfig,
        _known_urls: &[String],
        tx: mpsc::Sender<WebPage>,
    ) -> Result<CrawlResult> {
        for page in &self.pages {
            if tx.send(page.clone()).await.is_err() {
                break;
            }
        }
        Ok(CrawlResult {
            pages_crawled: self.pages.len(),
            failed_urls: self.failed_urls.clone(),
        })
    }
}

fn create_test_html(title: &str, content: &str) -> String {
    format!(
        r#"<!DOCTYPE html>
<html>
<head><title>{}</title></head>
<body>
    <h1>{}</h1>
    <p>{}</p>
</body>
</html>"#,
        title, title, content
    )
}

#[tokio::test]
async fn test_sync_creates_events_for_crawled_pages() -> Result<()> {
    let fixture = WebConnectorTestFixture::new().await?;

    // Create test data
    let user_id = fixture.create_test_user("crawl_test@example.com").await?;
    let source_id = fixture
        .create_test_source("Test Website", &user_id, "https://example.com")
        .await?;

    // Create sync run (simulates connector-manager creating it)
    let sync_run_id = fixture.create_sync_run(&source_id).await?;

    // Create mock pages
    let mock_pages = MockPageSource::from_html_pages(vec![
        (
            "https://example.com/",
            &create_test_html("Home", "Welcome to our website"),
        ),
        (
            "https://example.com/about",
            &create_test_html("About", "About our company"),
        ),
        (
            "https://example.com/contact",
            &create_test_html("Contact", "Get in touch with us"),
        ),
    ]);

    // Create sync manager with SDK client (tests the full SDK flow)
    let sync_manager = fixture.create_sync_manager(Arc::new(mock_pages));

    // Drive sync through the same entry point the SDK server uses:
    // build the (config, ctx) pair, then call run_sync.
    let (config, prior_state, ctx) = fixture.build_sync_context(&sync_run_id, &source_id).await?;
    sync_manager.run_sync(config, prior_state, ctx).await?;

    // Verify events were created via SDK -> connector-manager -> database
    let events = fixture.get_queued_events(&source_id).await?;
    assert_eq!(events.len(), 3, "Expected 3 events for 3 pages");

    // Verify event structure (flat structure with "type" field)
    for event in &events {
        assert_eq!(
            event["type"].as_str(),
            Some("document_created"),
            "Event should be document_created"
        );
        assert_eq!(event["source_id"], source_id);
        assert!(event["document_id"].as_str().is_some());
        assert!(event["content_id"].as_str().is_some());
        assert!(event["metadata"]["title"].as_str().is_some());
        assert_eq!(event["metadata"]["mime_type"], "text/html");
    }

    // Verify sync run completed
    let sync_run = fixture.get_sync_run(&sync_run_id).await?;
    assert!(sync_run.is_some());
    let sync_run = sync_run.unwrap();
    assert_eq!(sync_run.status, SyncStatus::Completed);
    assert_eq!(sync_run.documents_scanned, 3);
    assert_eq!(sync_run.documents_updated, 0);

    Ok(())
}

#[tokio::test]
async fn test_sync_skips_unchanged_pages_on_resync() -> Result<()> {
    let fixture = WebConnectorTestFixture::new().await?;

    let user_id = fixture.create_test_user("test2@example.com").await?;
    let source_id = fixture
        .create_test_source("Test Website 2", &user_id, "https://example2.com")
        .await?;

    // First sync with initial pages
    let initial_pages = MockPageSource::from_html_pages(vec![
        (
            "https://example2.com/page1",
            &create_test_html("Page 1", "Initial content"),
        ),
        (
            "https://example2.com/page2",
            &create_test_html("Page 2", "More content"),
        ),
    ]);

    let sync_run_id_1 = fixture.create_sync_run(&source_id).await?;
    let sync_manager = fixture.create_sync_manager(Arc::new(initial_pages));
    let (config, prior_state, ctx) = fixture
        .build_sync_context(&sync_run_id_1, &source_id)
        .await?;
    sync_manager.run_sync(config, prior_state, ctx).await?;

    let events_after_first_sync = fixture.get_queued_events(&source_id).await?;
    assert_eq!(
        events_after_first_sync.len(),
        2,
        "First sync should create 2 events"
    );

    // Second sync with same pages (unchanged)
    let same_pages = MockPageSource::from_html_pages(vec![
        (
            "https://example2.com/page1",
            &create_test_html("Page 1", "Initial content"),
        ),
        (
            "https://example2.com/page2",
            &create_test_html("Page 2", "More content"),
        ),
    ]);

    let sync_run_id_2 = fixture.create_sync_run(&source_id).await?;
    let sync_manager = fixture.create_sync_manager(Arc::new(same_pages));
    let (config, prior_state, ctx) = fixture
        .build_sync_context(&sync_run_id_2, &source_id)
        .await?;
    sync_manager.run_sync(config, prior_state, ctx).await?;

    // Should still have only 2 events (no new events for unchanged pages)
    let events_after_second_sync = fixture.get_queued_events(&source_id).await?;
    assert_eq!(
        events_after_second_sync.len(),
        2,
        "Second sync should not create new events for unchanged pages"
    );

    Ok(())
}

#[tokio::test]
async fn test_sync_creates_events_for_updated_pages() -> Result<()> {
    let fixture = WebConnectorTestFixture::new().await?;

    let user_id = fixture.create_test_user("test3@example.com").await?;
    let source_id = fixture
        .create_test_source("Test Website 3", &user_id, "https://example3.com")
        .await?;

    // First sync
    let initial_pages = MockPageSource::from_html_pages(vec![(
        "https://example3.com/page",
        &create_test_html("Page", "Initial content"),
    )]);

    let sync_run_id_1 = fixture.create_sync_run(&source_id).await?;
    let sync_manager = fixture.create_sync_manager(Arc::new(initial_pages));
    let (config, prior_state, ctx) = fixture
        .build_sync_context(&sync_run_id_1, &source_id)
        .await?;
    sync_manager.run_sync(config, prior_state, ctx).await?;

    let events_after_first_sync = fixture.get_queued_events(&source_id).await?;
    assert_eq!(events_after_first_sync.len(), 1);

    // Second sync with updated content
    let updated_pages = MockPageSource::from_html_pages(vec![(
        "https://example3.com/page",
        &create_test_html("Page", "Updated content - this is new!"),
    )]);

    let sync_run_id_2 = fixture.create_sync_run(&source_id).await?;
    let sync_manager = fixture.create_sync_manager(Arc::new(updated_pages));
    let (config, prior_state, ctx) = fixture
        .build_sync_context(&sync_run_id_2, &source_id)
        .await?;
    sync_manager.run_sync(config, prior_state, ctx).await?;

    // Should now have 2 events (original + update)
    let events_after_second_sync = fixture.get_queued_events(&source_id).await?;
    assert_eq!(
        events_after_second_sync.len(),
        2,
        "Should create new event for updated page"
    );

    Ok(())
}

#[tokio::test]
async fn test_sync_creates_deletion_events_for_removed_pages() -> Result<()> {
    let fixture = WebConnectorTestFixture::new().await?;

    let user_id = fixture.create_test_user("test4@example.com").await?;
    let source_id = fixture
        .create_test_source("Test Website 4", &user_id, "https://example4.com")
        .await?;

    // First sync with 2 pages
    let initial_pages = MockPageSource::from_html_pages(vec![
        (
            "https://example4.com/keep",
            &create_test_html("Keep", "This stays"),
        ),
        (
            "https://example4.com/remove",
            &create_test_html("Remove", "This will be removed"),
        ),
    ]);

    let sync_run_id_1 = fixture.create_sync_run(&source_id).await?;
    let sync_manager = fixture.create_sync_manager(Arc::new(initial_pages));
    let (config, prior_state, ctx) = fixture
        .build_sync_context(&sync_run_id_1, &source_id)
        .await?;
    sync_manager.run_sync(config, prior_state, ctx).await?;

    let events_after_first_sync = fixture.get_queued_events(&source_id).await?;
    assert_eq!(events_after_first_sync.len(), 2);

    // Second sync with only 1 page (one removed)
    let remaining_pages = MockPageSource::from_html_pages(vec![(
        "https://example4.com/keep",
        &create_test_html("Keep", "This stays"),
    )]);

    let sync_run_id_2 = fixture.create_sync_run(&source_id).await?;
    let sync_manager = fixture.create_sync_manager(Arc::new(remaining_pages));
    let (config, prior_state, ctx) = fixture
        .build_sync_context(&sync_run_id_2, &source_id)
        .await?;
    sync_manager.run_sync(config, prior_state, ctx).await?;

    // Should have 3 events: 2 creates + 1 delete
    let events_after_second_sync = fixture.get_queued_events(&source_id).await?;
    assert_eq!(
        events_after_second_sync.len(),
        3,
        "Should create deletion event for removed page"
    );

    // Verify the last event is a deletion (flat structure with "type" field)
    let last_event = events_after_second_sync.last().unwrap();
    assert_eq!(
        last_event["type"].as_str(),
        Some("document_deleted"),
        "Last event should be document_deleted"
    );

    Ok(())
}

#[tokio::test]
async fn test_event_contains_correct_metadata() -> Result<()> {
    let fixture = WebConnectorTestFixture::new().await?;

    let user_id = fixture
        .create_test_user("metadata_test@example.com")
        .await?;
    let source_id = fixture
        .create_test_source("Test Website 5", &user_id, "https://example5.com")
        .await?;

    let html = r#"<!DOCTYPE html>
<html>
<head>
    <title>Test Page Title</title>
    <meta name="description" content="This is a test description">
</head>
<body>
    <h1>Main Heading</h1>
    <p>Paragraph one with some content.</p>
    <p>Paragraph two with more content.</p>
</body>
</html>"#;

    let mock_pages =
        MockPageSource::from_html_pages(vec![("https://example5.com/test-page", html)]);

    let sync_run_id = fixture.create_sync_run(&source_id).await?;
    let sync_manager = fixture.create_sync_manager(Arc::new(mock_pages));
    let (config, prior_state, ctx) = fixture.build_sync_context(&sync_run_id, &source_id).await?;
    sync_manager.run_sync(config, prior_state, ctx).await?;

    let events = fixture.get_queued_events(&source_id).await?;
    assert_eq!(events.len(), 1);

    // Events have flat structure with "type" field
    let event = &events[0];
    assert_eq!(event["type"].as_str(), Some("document_created"));
    let metadata = &event["metadata"];

    // Verify metadata fields
    assert_eq!(metadata["title"], "Test Page Title");
    assert_eq!(metadata["mime_type"], "text/html");
    assert_eq!(metadata["url"], "https://example5.com/test-page");
    assert_eq!(metadata["path"], "/test-page");

    // Verify extra metadata
    let extra = &metadata["extra"];
    assert_eq!(extra["domain"], "example5.com");
    assert!(extra["word_count"].as_i64().unwrap() > 0);
    assert!(extra["content_hash"].as_str().is_some());

    Ok(())
}

#[tokio::test]
async fn test_incremental_sync_saves_connector_state() -> Result<()> {
    let fixture = WebConnectorTestFixture::new().await?;

    let user_id = fixture
        .create_test_user("incremental_test@example.com")
        .await?;
    let source_id = fixture
        .create_test_source("Incremental Website", &user_id, "https://incremental.com")
        .await?;

    let mock_pages = MockPageSource::from_html_pages(vec![(
        "https://incremental.com/page1",
        &create_test_html("Page 1", "Some content"),
    )]);

    let sync_run_id = fixture.create_incremental_sync_run(&source_id).await?;
    let sync_manager = fixture.create_sync_manager(Arc::new(mock_pages));
    let (config, prior_state, ctx) = fixture.build_sync_context(&sync_run_id, &source_id).await?;
    sync_manager.run_sync(config, prior_state, ctx).await?;

    let state = fixture.get_connector_state(&source_id).await?;
    assert!(
        state.is_some(),
        "Connector state should be saved after sync"
    );
    let state = state.unwrap();
    assert!(
        state["last_sync_completed_at"].as_str().is_some(),
        "State should contain last_sync_completed_at"
    );

    Ok(())
}

#[tokio::test]
async fn test_incremental_sync_with_no_prior_state() -> Result<()> {
    let fixture = WebConnectorTestFixture::new().await?;

    let user_id = fixture
        .create_test_user("no_state_test@example.com")
        .await?;
    let source_id = fixture
        .create_test_source("No State Website", &user_id, "https://nostate.com")
        .await?;

    // Verify no prior state exists
    let prior_state = fixture.get_connector_state(&source_id).await?;
    assert!(prior_state.is_none(), "Should have no prior state");

    let mock_pages = MockPageSource::from_html_pages(vec![
        (
            "https://nostate.com/page1",
            &create_test_html("Page 1", "Content one"),
        ),
        (
            "https://nostate.com/page2",
            &create_test_html("Page 2", "Content two"),
        ),
    ]);

    let sync_run_id = fixture.create_incremental_sync_run(&source_id).await?;
    let sync_manager = fixture.create_sync_manager(Arc::new(mock_pages));
    let (config, prior_state, ctx) = fixture.build_sync_context(&sync_run_id, &source_id).await?;
    sync_manager.run_sync(config, prior_state, ctx).await?;

    // All pages should still be indexed even without prior state
    let events = fixture.get_queued_events(&source_id).await?;
    assert_eq!(
        events.len(),
        2,
        "All pages should be indexed on first incremental sync"
    );

    // State should now be saved
    let state = fixture.get_connector_state(&source_id).await?;
    assert!(
        state.is_some(),
        "Connector state should be saved after incremental sync"
    );

    Ok(())
}

#[tokio::test]
async fn test_full_sync_lifecycle_via_api() -> Result<()> {
    use axum_test::{TestServer, TestServerConfig};
    use omni_connector_sdk::create_router;
    use omni_web_connector::connector::WebConnector;
    use serde_json::json;

    let fixture = WebConnectorTestFixture::new().await?;

    let user_id = fixture
        .create_test_user("api_lifecycle@example.com")
        .await?;
    let source_id = fixture
        .create_test_source("API Test Website", &user_id, "https://api-test.com")
        .await?;
    let sync_run_id = fixture.create_sync_run(&source_id).await?;

    let mock_pages = MockPageSource::from_html_pages(vec![
        (
            "https://api-test.com/",
            &create_test_html("Home", "Welcome to the API test site"),
        ),
        (
            "https://api-test.com/about",
            &create_test_html("About", "About us page"),
        ),
    ]);

    // Build the real `WebConnector` with an injected mock page source and
    // wire it through the SDK's router — same code path production runs.
    let web_connector =
        WebConnector::with_page_source(fixture.sdk_client.clone(), Arc::new(mock_pages));
    let app = create_router(
        Arc::new(web_connector),
        fixture.sdk_client.clone(),
        "http://test-connector".to_string(),
    );

    let config = TestServerConfig::builder()
        .default_content_type("application/json")
        .expect_success_by_default()
        .build();
    let server = TestServer::new_with_config(app, config).unwrap();

    // 1. GET /manifest — verify the connector reports its capabilities
    let resp = server.get("/manifest").await;
    let manifest: serde_json::Value = resp.json();
    assert_eq!(manifest["name"], "web");
    let sync_modes: Vec<String> = serde_json::from_value(manifest["sync_modes"].clone()).unwrap();
    assert!(sync_modes.contains(&"full".to_string()));
    assert!(sync_modes.contains(&"incremental".to_string()));

    // 2. POST /sync — trigger sync via the HTTP endpoint (spawns background task)
    let resp = server
        .post("/sync")
        .json(&json!({
            "sync_run_id": sync_run_id,
            "source_id": source_id,
            "sync_mode": "full",
        }))
        .await;
    let body: serde_json::Value = resp.json();
    assert_eq!(body["status"], "started");

    // 3. Wait for the background sync task to complete
    common::poll_until(
        || async {
            let run = fixture.get_sync_run(&sync_run_id).await?;
            Ok(run
                .map(|r| r.status == SyncStatus::Completed)
                .unwrap_or(false))
        },
        std::time::Duration::from_secs(10),
    )
    .await?;

    // 4. Verify events in the queue
    let events = fixture.get_queued_events(&source_id).await?;
    assert_eq!(events.len(), 2, "Expected 2 events for 2 pages");
    for event in &events {
        assert_eq!(event["type"].as_str(), Some("document_created"));
        assert!(event["content_id"].as_str().is_some());
        assert!(event["metadata"]["title"].as_str().is_some());
    }

    // 5. Verify sync run completed with correct counters
    let sync_run = fixture.get_sync_run(&sync_run_id).await?.unwrap();
    assert_eq!(sync_run.status, SyncStatus::Completed);
    assert_eq!(sync_run.documents_scanned, 2);
    assert_eq!(sync_run.documents_updated, 0);

    // 6. Verify connector state was persisted
    let state = fixture.get_connector_state(&source_id).await?;
    assert!(
        state.is_some(),
        "Connector state should be saved after sync"
    );

    Ok(())
}

#[tokio::test]
async fn test_sync_keeps_pages_when_nothing_could_be_read() -> Result<()> {
    let fixture = WebConnectorTestFixture::new().await?;
    let user_id = fixture.create_test_user("unreachable@example.com").await?;
    let source_id = fixture
        .create_test_source("Unreachable", &user_id, "https://unreachable.example.com")
        .await?;

    let page = create_test_html("Page", "Content");
    let pages = MockPageSource::from_html_pages(vec![("https://unreachable.example.com/", &page)]);
    let sync_run_id = fixture.create_sync_run(&source_id).await?;
    let (config, prior_state, ctx) = fixture.build_sync_context(&sync_run_id, &source_id).await?;
    fixture
        .create_sync_manager(Arc::new(pages))
        .run_sync(config, prior_state, ctx)
        .await?;

    let sync_run_id = fixture.create_sync_run(&source_id).await?;
    let (config, prior_state, ctx) = fixture.build_sync_context(&sync_run_id, &source_id).await?;
    let result = fixture
        .create_sync_manager(Arc::new(MockPageSource::from_html_pages(vec![])))
        .run_sync(config, prior_state, ctx)
        .await;

    assert!(result.unwrap_err().to_string().contains("were kept"));
    assert_eq!(fixture.get_queued_events(&source_id).await?.len(), 1);
    Ok(())
}

#[tokio::test]
async fn test_sync_keeps_pages_that_failed_to_load() -> Result<()> {
    let fixture = WebConnectorTestFixture::new().await?;
    let user_id = fixture.create_test_user("failed_page@example.com").await?;
    let source_id = fixture
        .create_test_source("Failed page", &user_id, "https://partly.example.com")
        .await?;

    let page = create_test_html("Page", "Content");
    let home = ("https://partly.example.com/", page.as_str());
    let first = MockPageSource::from_html_pages(vec![
        home,
        ("https://partly.example.com/broken", &page),
        ("https://partly.example.com/removed", &page),
    ]);
    let mut second = MockPageSource::from_html_pages(vec![home]);
    second.failed_urls = vec!["https://partly.example.com/broken".to_string()];

    for pages in [first, second] {
        let sync_run_id = fixture.create_sync_run(&source_id).await?;
        let (config, prior_state, ctx) =
            fixture.build_sync_context(&sync_run_id, &source_id).await?;
        fixture
            .create_sync_manager(Arc::new(pages))
            .run_sync(config, prior_state, ctx)
            .await?;
    }

    let events = fixture.get_queued_events(&source_id).await?;
    let deleted: Vec<&str> = events
        .iter()
        .filter(|event| event["type"] == "document_deleted")
        .filter_map(|event| event["document_id"].as_str())
        .collect();
    let removed = WebPage::url_to_document_id("https://partly.example.com/removed");
    assert_eq!(deleted, [removed.as_str()]);
    Ok(())
}
