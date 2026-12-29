use anyhow::{Context, Result};
use chrono::{DateTime, Utc};
use omni_connector_sdk::{ConnectorEvent, DocumentMetadata, DocumentPermissions};
use scraper::{ElementRef, Html, Selector};
use serde::{Deserialize, Serialize};
use sha2::{Digest, Sha256};
use spider::page::Page;
use std::collections::HashMap;
use time::OffsetDateTime;

// ============================================================================
// Web Connector Models
// ============================================================================

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct WebPage {
    pub url: String,
    pub title: Option<String>,
    pub description: Option<String>,
    pub raw_html: String,
    pub content_hash: String,
    pub last_modified: Option<String>,
    pub etag: Option<String>,
    pub word_count: usize,
}

impl WebPage {
    /// Create a WebPage from a spider Page
    pub fn from_spider_page(page: &Page) -> Result<Self> {
        let url = page.get_url().to_string();
        let html = page.get_html();
        let mut web_page = Self::from_html(url, &html)?;

        if let Some(headers) = &page.headers {
            web_page.etag = headers
                .get(reqwest::header::ETAG)
                .and_then(|v| v.to_str().ok())
                .map(|s| s.to_string());
            web_page.last_modified = headers
                .get(reqwest::header::LAST_MODIFIED)
                .and_then(|v| v.to_str().ok())
                .map(|s| s.to_string());
        }

        Ok(web_page)
    }

    /// Create a WebPage from raw HTML content
    pub fn from_html(url: String, html: &str) -> Result<Self> {
        let url = Self::normalize_url(&url);
        let document = Html::parse_document(html);
        let text_content = Self::extract_text_content(&document)?;
        let content_hash = Self::compute_content_hash(&text_content);
        let word_count = text_content.split_whitespace().count();

        let title = Self::extract_title(&document).or_else(|| Self::extract_first_h1(&document));

        let description = Self::extract_description(&document);

        let last_modified = None;
        let etag = None;

        Ok(Self {
            url,
            title,
            description,
            raw_html: html.to_string(),
            content_hash,
            last_modified,
            etag,
            word_count,
        })
    }

    fn extract_title(document: &Html) -> Option<String> {
        let title_selector = Selector::parse("title").ok()?;
        document
            .select(&title_selector)
            .next()
            .map(|el| el.text().collect::<String>().trim().to_string())
    }

    fn extract_description(document: &Html) -> Option<String> {
        let meta_selector = Selector::parse("meta[name='description']").ok()?;
        document
            .select(&meta_selector)
            .next()
            .and_then(|el| el.value().attr("content"))
            .map(|s| s.trim().to_string())
    }

    /// Extract visible text from HTML for change detection and word counting.
    /// Skips script and style elements to match visible page content only.
    fn extract_text_content(document: &Html) -> Result<String> {
        let skip = Selector::parse("script, style").unwrap();
        let skip_ids: std::collections::HashSet<_> =
            document.select(&skip).map(|el| el.id()).collect();

        let text: String = document
            .root_element()
            .descendants()
            .filter_map(|node| {
                // Skip text nodes whose parent is a script/style element
                if let Some(parent) = node.parent() {
                    if let Some(parent_el) = ElementRef::wrap(parent) {
                        if skip_ids.contains(&parent_el.id()) {
                            return None;
                        }
                    }
                }
                node.value().as_text().map(|t| t.text.as_ref())
            })
            .collect::<Vec<_>>()
            .join(" ");
        let trimmed = text.split_whitespace().collect::<Vec<_>>().join(" ");

        if trimmed.is_empty() {
            return Err(anyhow::anyhow!("No content found in HTML"));
        }

        Ok(trimmed)
    }

    fn extract_first_h1(document: &Html) -> Option<String> {
        let h1_selector = Selector::parse("h1").ok()?;
        document
            .select(&h1_selector)
            .next()
            .map(|el| el.text().collect::<String>().trim().to_string())
    }

    fn compute_content_hash(content: &str) -> String {
        let mut hasher = Sha256::new();
        hasher.update(content.as_bytes());
        format!("{:x}", hasher.finalize())
    }

    pub fn normalize_url(url: &str) -> String {
        let Ok(mut parsed) = url::Url::parse(url) else {
            return url.to_string();
        };
        // Strip fragment — #anchors are client-side only, not part of the resource identity
        parsed.set_fragment(None);
        // Drop utm_* tracking params; keep everything else
        let filtered: Vec<(String, String)> = parsed
            .query_pairs()
            .filter(|(k, _)| !k.starts_with("utm_"))
            .map(|(k, v)| (k.into_owned(), v.into_owned()))
            .collect();
        if filtered.is_empty() {
            parsed.set_query(None);
        } else {
            parsed
                .query_pairs_mut()
                .clear()
                .extend_pairs(filtered.iter().map(|(k, v)| (k.as_str(), v.as_str())));
        }
        // scheme+host are already lowercased by the url crate during parsing
        parsed.to_string()
    }

    pub fn url_to_document_id(url: &str) -> String {
        use base64::Engine;
        base64::engine::general_purpose::URL_SAFE_NO_PAD.encode(url)
    }

    pub fn document_id_to_url(document_id: &str) -> Result<String> {
        use base64::Engine;
        let url = base64::engine::general_purpose::URL_SAFE_NO_PAD
            .decode(document_id)
            .with_context(|| format!("{document_id} is not a web page's document ID"))?;
        Ok(String::from_utf8(url)?)
    }

    fn extract_path_from_url(url: &str) -> String {
        url::Url::parse(url)
            .ok()
            .and_then(|u| Some(u.path().to_string()))
            .unwrap_or_else(|| "/".to_string())
    }

    fn extract_domain_from_url(url: &str) -> Option<String> {
        url::Url::parse(url)
            .ok()
            .and_then(|u| u.host_str().map(|s| s.to_string()))
    }

    pub fn to_connector_event(
        &self,
        sync_run_id: String,
        source_id: String,
        content_id: String,
    ) -> ConnectorEvent {
        let document_id = Self::url_to_document_id(&self.url);

        let mut extra = HashMap::new();
        if let Some(domain) = Self::extract_domain_from_url(&self.url) {
            extra.insert("domain".to_string(), serde_json::json!(domain));
        }
        extra.insert("word_count".to_string(), serde_json::json!(self.word_count));
        extra.insert(
            "content_hash".to_string(),
            serde_json::json!(self.content_hash),
        );
        if let Some(etag) = &self.etag {
            extra.insert("etag".to_string(), serde_json::json!(etag));
        }

        let updated_at = self
            .last_modified
            .as_ref()
            .and_then(|s| chrono::DateTime::parse_from_rfc2822(s).ok())
            .map(|dt| dt.with_timezone(&Utc));

        let metadata = DocumentMetadata {
            title: self.title.clone(),
            author: None,
            created_at: None,
            updated_at: updated_at
                .and_then(|dt| OffsetDateTime::from_unix_timestamp(dt.timestamp()).ok()),
            content_type: Some("webpage".to_string()),
            mime_type: Some("text/html".to_string()),
            size: Some(self.raw_html.len().to_string()),
            url: Some(self.url.clone()),
            path: Some(Self::extract_path_from_url(&self.url)),
            extra: Some(extra),
        };

        let permissions = DocumentPermissions {
            public: true,
            users: vec![],
            groups: vec![],
        };

        ConnectorEvent::DocumentCreated {
            sync_run_id,
            source_id,
            document_id,
            content_id,
            metadata,
            permissions,
            attributes: None,
        }
    }
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct PageSyncState {
    pub last_modified: Option<String>,
    pub etag: Option<String>,
    pub content_hash: String,
    pub last_synced: DateTime<Utc>,
}

impl PageSyncState {
    pub fn new(page: &WebPage) -> Self {
        Self {
            last_modified: page.last_modified.clone(),
            etag: page.etag.clone(),
            content_hash: page.content_hash.clone(),
            last_synced: Utc::now(),
        }
    }

    pub fn has_changed(&self, page: &WebPage) -> bool {
        // If etags are both present and different, definitely changed
        if let (Some(new_etag), Some(old_etag)) = (&page.etag, &self.etag) {
            if new_etag != old_etag {
                return true;
            }
        }

        // If last_modified is both present and different, changed
        if let (Some(new_modified), Some(old_modified)) = (&page.last_modified, &self.last_modified)
        {
            if new_modified != old_modified {
                return true;
            }
        }

        // Fall back to content hash comparison
        self.content_hash != page.content_hash
    }
}

/// Persistent state for the web connector, stored via
/// `SyncContext::save_checkpoint` and hydrated on the next sync. Replaces
/// the previous per-URL Redis cache: change detection, deletion detection, and
/// all per-page incremental state live here.
#[derive(Debug, Clone, Serialize, Deserialize, Default)]
pub struct WebConnectorState {
    /// Per-page state keyed by `url_to_document_id(url)`. Used to skip
    /// unchanged pages on resync and to diff against the current crawl to
    /// detect deletions.
    #[serde(default)]
    pub pages: HashMap<String, PageSyncState>,
    #[serde(default)]
    pub last_sync_completed_at: Option<String>,
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn test_extract_text_content() {
        let html = r#"
            <!DOCTYPE html>
            <html>
            <head><title>Test Page</title></head>
            <body>
                <nav>Navigation</nav>
                <main>
                    <h1>Main Title</h1>
                    <p>This is the main content.</p>
                </main>
                <footer>Footer</footer>
            </body>
            </html>
        "#;

        let document = Html::parse_document(html);
        let content = WebPage::extract_text_content(&document).unwrap();

        assert!(content.contains("Main Title"));
        assert!(content.contains("main content"));
        assert!(content.contains("Navigation"));
        assert!(content.contains("Footer"));
    }

    #[test]
    fn test_extract_text_content_skips_script_and_style() {
        let html = r#"
            <html>
            <head><style>.cls { color: red; }</style></head>
            <body>
                <script>var x = "invisible";</script>
                <p>Visible text</p>
            </body>
            </html>
        "#;

        let document = Html::parse_document(html);
        let content = WebPage::extract_text_content(&document).unwrap();

        assert!(content.contains("Visible text"));
        assert!(!content.contains("invisible"));
        assert!(!content.contains("color"));
    }

    #[test]
    fn test_compute_content_hash() {
        let content1 = "Hello World";
        let content2 = "Hello World";
        let content3 = "Different Content";

        let hash1 = WebPage::compute_content_hash(content1);
        let hash2 = WebPage::compute_content_hash(content2);
        let hash3 = WebPage::compute_content_hash(content3);

        assert_eq!(hash1, hash2);
        assert_ne!(hash1, hash3);
    }

    #[test]
    fn test_normalize_url() {
        // Strips fragment
        assert_eq!(
            WebPage::normalize_url("https://example.com/page#section"),
            "https://example.com/page"
        );
        // Drops utm_* params, preserves others
        assert_eq!(
            WebPage::normalize_url(
                "https://example.com/page?ref=home&utm_source=google&utm_medium=cpc"
            ),
            "https://example.com/page?ref=home"
        );
        // Drops all query params when only utm_* remain
        assert_eq!(
            WebPage::normalize_url("https://example.com/page?utm_campaign=spring"),
            "https://example.com/page"
        );
        // Lowercases scheme+host (url crate does this automatically)
        assert_eq!(
            WebPage::normalize_url("HTTPS://Example.COM/Path"),
            "https://example.com/Path"
        );
        // Fragment + utm together
        assert_eq!(
            WebPage::normalize_url("https://example.com/page?utm_source=x#anchor"),
            "https://example.com/page"
        );
        // Unchanged when already clean
        assert_eq!(
            WebPage::normalize_url("https://example.com/docs/intro"),
            "https://example.com/docs/intro"
        );
        // Invalid URL passes through unchanged
        assert_eq!(WebPage::normalize_url("not-a-url"), "not-a-url");
    }

    #[test]
    fn test_extract_path_from_url() {
        assert_eq!(
            WebPage::extract_path_from_url("https://example.com/docs/intro"),
            "/docs/intro"
        );
        assert_eq!(WebPage::extract_path_from_url("https://example.com/"), "/");
    }

    #[test]
    fn test_extract_domain_from_url() {
        assert_eq!(
            WebPage::extract_domain_from_url("https://docs.example.com/path"),
            Some("docs.example.com".to_string())
        );
    }

    #[test]
    fn test_page_sync_state_has_changed() {
        let page1 = WebPage {
            url: "https://example.com".to_string(),
            title: Some("Test".to_string()),
            description: None,
            raw_html: "<html><body>Content</body></html>".to_string(),
            content_hash: "hash1".to_string(),
            last_modified: Some("Mon, 01 Jan 2024 00:00:00 GMT".to_string()),
            etag: Some("etag1".to_string()),
            word_count: 1,
        };

        let state = PageSyncState::new(&page1);

        let page2 = WebPage {
            etag: Some("etag2".to_string()),
            ..page1.clone()
        };
        assert!(state.has_changed(&page2));

        let page3 = WebPage {
            last_modified: Some("Tue, 02 Jan 2024 00:00:00 GMT".to_string()),
            ..page1.clone()
        };
        assert!(state.has_changed(&page3));

        let page4 = WebPage {
            content_hash: "hash2".to_string(),
            ..page1.clone()
        };
        assert!(state.has_changed(&page4));

        assert!(!state.has_changed(&page1));
    }
}
