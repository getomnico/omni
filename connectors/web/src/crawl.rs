use anyhow::{Context, Result, bail};
use async_trait::async_trait;
use scraper::{Html, Selector};
use sitemap::reader::{SiteMapEntity, SiteMapReader};
use sitemap::structs::Location;
use spider::client::StatusCode;
use spider::hashbrown::HashSet as LinkSet;
use spider::page::{Page, PageLinkBuildSettings};
use spider::reqwest::header::CONTENT_TYPE;
use spider::url::Url;
use spider::website::{ProcessLinkStatus, Website};
use spider::{CaseInsensitiveString, Client, RelativeSelectors};
use std::collections::{HashSet, VecDeque};
use std::sync::Arc;
use std::time::Duration;
use tokio::sync::mpsc;
use tokio::task::JoinSet;
use tokio::time::{Instant, MissedTickBehavior, interval_at};
use tracing::{info, warn};

use crate::address_guard::AddressGuard;
use crate::config::WebSourceConfig;
use crate::models::WebPage;
use crate::sync::{CrawlResult, PageSource};

const MAX_CONCURRENT_FETCHES: usize = 8;

/// The largest file the sitemap protocol allows.
const MAX_SITEMAP_BYTES: usize = 50 * 1024 * 1024;

/// Crawls with spider's page fetching, link extraction and URL rules, but with our own loop.
/// Spider's loop drops pages when they aren't read fast enough, and holds every fetched page's
/// links until it has fetched all the pages it knew about.
#[derive(Default)]
pub struct SpiderPageSource {
    /// Replaces the source's own guard in tests.
    pub(crate) guard: Option<AddressGuard>,
}

#[async_trait]
impl PageSource for SpiderPageSource {
    async fn crawl(
        &self,
        config: &WebSourceConfig,
        known_urls: &[String],
        tx: mpsc::Sender<WebPage>,
    ) -> Result<CrawlResult> {
        let guard = self
            .guard
            .clone()
            .unwrap_or_else(|| AddressGuard::for_source(config));
        guard.check_url(&config.root_url).await?;

        let mut website = config.build_spider_website()?;
        let client = guard.build_client(&mut website)?;
        website.set_http_client(client);

        info!("Starting crawl of {}", config.root_url);
        let start = Instant::now();
        let mut crawl = Crawl::new(website, config.page_limit(), tx).await;
        crawl.run(known_urls).await?;
        info!(
            "Fetched {} pages from {} in {:?}, {} of them failed",
            crawl.fetched,
            config.root_url,
            start.elapsed(),
            crawl.failed_urls.len()
        );
        Ok(CrawlResult {
            pages_crawled: crawl.fetched,
            unread_urls: crawl.unread_urls(known_urls),
        })
    }
}

/// What every fetch needs. Fixed once the root page has shown where the site redirects to.
struct FetchContext {
    client: Client,
    selectors: RelativeSelectors,
    site_url: Option<Box<Url>>,
    external_domains: Arc<LinkSet<CaseInsensitiveString>>,
    link_settings: PageLinkBuildSettings,
}

struct FetchedPage {
    url: String,
    content: PageContent,
    links: LinkSet<CaseInsensitiveString>,
    truncated: bool,
}

enum PageContent {
    Read(WebPage),
    NoText,
    Removed,
    Failed(StatusCode),
}

impl FetchedPage {
    fn new(page: &Page, links: LinkSet<CaseInsensitiveString>) -> Self {
        let content = match page.status_code {
            StatusCode::OK => {
                WebPage::from_spider_page(page).map_or(PageContent::NoText, PageContent::Read)
            }
            StatusCode::NOT_FOUND | StatusCode::GONE => PageContent::Removed,
            StatusCode::GATEWAY_TIMEOUT if is_skipped_file(page) => PageContent::NoText,
            status => PageContent::Failed(status),
        };
        Self {
            url: page.get_url().to_string(),
            content,
            links,
            truncated: page.content_truncated,
        }
    }
}

enum SitemapFile {
    Found(Vec<u8>),
    Missing,
}

struct Crawl {
    website: Website,
    client: Client,
    limit: usize,
    tx: mpsc::Sender<WebPage>,
    /// Pages to fetch. Each URL is added once, and no more than `limit` in total.
    queue: VecDeque<CaseInsensitiveString>,
    /// Normalized URLs that were queued. Spider has its own set, but it moves that to disk at
    /// 15,000 URLs, where its URL rules no longer check it.
    seen: HashSet<CaseInsensitiveString>,
    queued: usize,
    limit_reached: bool,
    fetched: usize,
    /// The hosts that pages were read from.
    read_hosts: HashSet<String>,
    failed_urls: Vec<String>,
    /// Whether links may have been missed, so an unseen page may still exist.
    missed_links: bool,
}

impl Crawl {
    async fn new(mut website: Website, limit: usize, tx: mpsc::Sender<WebPage>) -> Self {
        // Reads robots.txt, which the URL rules and the delay depend on.
        let (client, _) = website.setup().await;
        website.configuration.configure_allowlist();
        Self {
            website,
            client,
            limit,
            tx,
            queue: VecDeque::new(),
            seen: HashSet::new(),
            queued: 0,
            limit_reached: false,
            fetched: 0,
            read_hosts: HashSet::new(),
            failed_urls: Vec::new(),
            missed_links: false,
        }
    }

    async fn run(&mut self, known_urls: &[String]) -> Result<()> {
        let root = self.website.get_url().clone();
        self.enqueue(vec![root]);
        let (context, sitemap_link) = self.fetch_root().await;
        let context = Arc::new(context);

        self.fetch_queue(&context).await?;
        self.enqueue_sitemaps(&context, sitemap_link).await?;
        self.fetch_queue(&context).await?;

        // The only links to a page may be on one that couldn't be read, so ask for the missing
        // pages themselves. A host that no page was read from is likely down, or not part of
        // the site any more.
        if self.missed_links {
            let missing = known_urls
                .iter()
                .filter(|url| host(url).is_some_and(|host| self.read_hosts.contains(&host)))
                .map(|url| CaseInsensitiveString::from(url.as_str()))
                .collect();
            self.enqueue(missing);
            self.fetch_queue(&context).await?;
        }
        Ok(())
    }

    /// The pages that may still exist but weren't read. After a complete crawl there are none.
    fn unread_urls(&mut self, known_urls: &[String]) -> Vec<String> {
        let mut unread = self.failed_urls.clone();
        if self.missed_links || self.limit_reached {
            for url in known_urls {
                let link = CaseInsensitiveString::from(url.as_str());
                if !self.seen.contains(&link) && self.is_allowed(&link) {
                    unread.push(url.clone());
                }
            }
        }
        unread
    }

    fn is_allowed(&mut self, url: &CaseInsensitiveString) -> bool {
        self.website.is_allowed_budgetless(url) == ProcessLinkStatus::Allowed
    }

    fn enqueue(&mut self, urls: Vec<CaseInsensitiveString>) {
        for url in urls {
            if self.limit_reached {
                return;
            }
            let key = CaseInsensitiveString::from(WebPage::normalize_url(url.inner()));
            if self.seen.contains(&key) || !self.is_allowed(&url) {
                continue;
            }
            if self.queued >= self.limit {
                self.limit_reached = true;
                return;
            }
            self.seen.insert(key);
            self.queue.push_back(url);
            self.queued += 1;
        }
    }

    /// Fetches the first page if it's allowed, following the site to another host if it
    /// redirects there.
    async fn fetch_root(&mut self) -> (FetchContext, Option<String>) {
        let mut selectors = self.website.setup_selectors();
        let original_url = self.website.get_url_parsed().clone();
        let mut redirected_url = None;
        let mut links = LinkSet::new();
        let mut script_links = LinkSet::new();
        let external_domains = self.website.configuration.external_domains_caseless.clone();
        let link_settings = PageLinkBuildSettings {
            subdomains: self.website.configuration.subdomains,
            tld: self.website.configuration.tld,
            ..Default::default()
        };

        let mut sitemap_link = None;
        if let Some(root) = self.queue.pop_front() {
            let page = Page::new_page_streaming(
                root.inner(),
                &self.client,
                false,
                &mut selectors,
                &external_domains,
                &PageLinkBuildSettings {
                    ssg_build: true,
                    ..link_settings
                },
                &mut links,
                Some(&mut script_links),
                &original_url,
                &mut redirected_url,
                &mut None,
                (None, None),
            )
            .await;
            links.extend(script_links);
            sitemap_link = find_sitemap_link(&page.get_html());
            self.handle_fetched(FetchedPage::new(&page, links)).await;
        }

        let context = FetchContext {
            client: self.client.clone(),
            selectors,
            site_url: redirected_url.or(original_url),
            external_domains,
            link_settings,
        };
        (context, sitemap_link)
    }

    /// Fetches queued pages and the ones they link to until none are left. Waits for the
    /// receiver before it fetches more.
    async fn fetch_queue(&mut self, context: &Arc<FetchContext>) -> Result<()> {
        // Zero is allowed in robots.txt, but not as an interval.
        let delay = self.website.get_delay().max(Duration::from_millis(1));
        let mut next_fetch = interval_at(Instant::now() + delay, delay);
        next_fetch.set_missed_tick_behavior(MissedTickBehavior::Delay);
        let mut fetches: JoinSet<FetchedPage> = JoinSet::new();

        while !self.tx.is_closed() {
            tokio::select! {
                biased;
                Some(fetched) = fetches.join_next() => {
                    self.handle_fetched(fetched.context("Failed to process a page")?).await;
                }
                _ = next_fetch.tick(),
                    if !self.queue.is_empty() && fetches.len() < MAX_CONCURRENT_FETCHES =>
                {
                    if let Some(url) = self.queue.pop_front() {
                        fetches.spawn(fetch_page(context.clone(), url));
                    }
                }
                else => break,
            }
        }
        Ok(())
    }

    async fn handle_fetched(&mut self, fetched: FetchedPage) {
        self.fetched += 1;
        // Sorted so that a page limit cuts off the same pages every time.
        let mut links: Vec<_> = fetched.links.into_iter().collect();
        links.sort_unstable_by(|a, b| a.inner().cmp(b.inner()));
        self.enqueue(links);

        self.missed_links |= fetched.truncated;
        match fetched.content {
            PageContent::Read(page) => {
                self.read_hosts.extend(host(&page.url));
                // Only fails when the sync was cancelled, which ends the crawl.
                let _ = self.tx.send(page).await;
            }
            PageContent::NoText | PageContent::Removed => {}
            PageContent::Failed(status) => {
                warn!("Could not read {}: status {}", fetched.url, status);
                self.missed_links = true;
                self.failed_urls.push(fetched.url);
            }
        }
    }

    async fn enqueue_sitemaps(
        &mut self,
        context: &FetchContext,
        sitemap_link: Option<String>,
    ) -> Result<()> {
        let Some(site_url) = &context.site_url else {
            return Ok(());
        };
        let mut default_url = Url::parse(self.website.get_url().inner())?;
        default_url.set_query(None);
        default_url.set_fragment(None);
        default_url.set_path(&format!(
            "{}/sitemap.xml",
            default_url.path().trim_end_matches('/')
        ));

        let mut sitemaps = VecDeque::from([default_url.to_string()]);
        let mut fallback = sitemap_link.and_then(|link| site_url.join(&link).ok());
        while let Some(sitemap_url) = sitemaps.pop_front() {
            if self.queued >= self.limit {
                self.limit_reached = true;
            }
            if self.limit_reached || self.tx.is_closed() {
                break;
            }
            let link = CaseInsensitiveString::from(sitemap_url.as_str());
            if !self.is_allowed(&link) || !self.seen.insert(link) {
                continue;
            }

            match fetch_sitemap(&self.client, &sitemap_url).await {
                Ok(SitemapFile::Found(body)) => {
                    sitemaps.extend(self.enqueue_sitemap_entries(&sitemap_url, &body));
                }
                Ok(SitemapFile::Missing) => {
                    sitemaps.extend(fallback.take().map(|url| url.to_string()));
                }
                Err(e) => {
                    warn!("Could not read the sitemap {sitemap_url}: {e:#}");
                    self.missed_links = true;
                    sitemaps.extend(fallback.take().map(|url| url.to_string()));
                }
            }
        }
        Ok(())
    }

    /// Queues the pages in a sitemap and returns the sitemaps it points to.
    fn enqueue_sitemap_entries(&mut self, sitemap_url: &str, body: &[u8]) -> Vec<String> {
        let mut nested = Vec::new();
        // Some sites answer any address with a normal page.
        if !body.starts_with(b"<?xml") {
            return nested;
        }
        for entity in SiteMapReader::new(body) {
            match entity {
                SiteMapEntity::Url(entry) => {
                    if let Location::Url(url) = entry.loc {
                        self.enqueue(vec![CaseInsensitiveString::from(url.as_str())]);
                    }
                }
                SiteMapEntity::SiteMap(entry) => {
                    if let Location::Url(url) = entry.loc {
                        nested.push(url.to_string());
                    }
                }
                SiteMapEntity::Err(e) => {
                    warn!("The sitemap {sitemap_url} has an error: {}", e.msg());
                    self.missed_links = true;
                }
            }
        }
        nested
    }
}

async fn fetch_page(context: Arc<FetchContext>, url: CaseInsensitiveString) -> FetchedPage {
    let mut links = LinkSet::new();
    let page = Page::new_page_streaming(
        url.inner(),
        &context.client,
        true,
        &mut context.selectors.clone(),
        &context.external_domains,
        &context.link_settings,
        &mut links,
        None,
        &context.site_url,
        &mut None,
        &mut None,
        (None, None),
    )
    .await;
    FetchedPage::new(&page, links)
}

async fn fetch_sitemap(client: &Client, url: &str) -> Result<SitemapFile> {
    let mut response = client.get(url).send().await?;
    match response.status() {
        StatusCode::OK => {}
        StatusCode::NOT_FOUND | StatusCode::GONE => return Ok(SitemapFile::Missing),
        status => bail!("status {status}"),
    }
    let mut body = Vec::new();
    while let Some(chunk) = response.chunk().await? {
        if body.len() + chunk.len() > MAX_SITEMAP_BYTES {
            bail!("it's larger than {MAX_SITEMAP_BYTES} bytes");
        }
        body.extend_from_slice(&chunk);
    }
    Ok(SitemapFile::Found(body))
}

fn find_sitemap_link(html: &str) -> Option<String> {
    let selector = Selector::parse(r#"link[rel="sitemap"]"#).ok()?;
    Html::parse_document(html)
        .select(&selector)
        .find_map(|link| link.value().attr("href"))
        .map(str::to_string)
}

fn host(url: &str) -> Option<String> {
    Url::parse(url).ok()?.host_str().map(str::to_string)
}

/// Whether the page is a file such as a PDF. Spider doesn't download those, and gives them the
/// status of a gateway timeout because they have no content.
fn is_skipped_file(page: &Page) -> bool {
    let content_type = page
        .headers
        .as_ref()
        .and_then(|headers| headers.get(CONTENT_TYPE))
        .and_then(|value| value.to_str().ok());
    page.is_empty() && content_type.is_some_and(|value| !value.contains("html"))
}

#[cfg(test)]
mod tests {
    use super::*;
    use axum::Router;
    use axum::extract::State;
    use axum::http::{Uri, header};
    use axum::response::{IntoResponse, Response};
    use std::collections::HashMap;
    use std::sync::Mutex;
    use tokio::net::TcpListener;

    #[derive(Default)]
    struct Site {
        /// The body of each path. A path without one is a 404.
        bodies: HashMap<String, String>,
        broken: HashSet<String>,
        requests: Mutex<Vec<String>>,
    }

    impl Site {
        /// Each page is a path and the paths it links to.
        fn new(pages: &[(&str, &[&str])]) -> Self {
            let mut site = Self::default();
            for (path, links) in pages {
                let links: String = links
                    .iter()
                    .map(|link| format!("<a href=\"{link}\">link</a>"))
                    .collect();
                site.add(
                    path,
                    &format!("<html><body>Page {path} {links}</body></html>"),
                );
            }
            site.add("/robots.txt", "User-agent: *\nCrawl-delay: 0\n");
            site
        }

        fn add(&mut self, path: &str, body: &str) {
            self.bodies.insert(path.to_string(), body.to_string());
        }

        async fn serve(self) -> (String, Arc<Self>) {
            let listener = TcpListener::bind("127.0.0.1:0").await.unwrap();
            let root_url = format!("http://{}/", listener.local_addr().unwrap());
            (root_url, self.serve_on(listener))
        }

        fn serve_on(self, listener: TcpListener) -> Arc<Self> {
            async fn handle(State(site): State<Arc<Site>>, uri: Uri) -> Response {
                let path = uri.path();
                site.requests.lock().unwrap().push(path.to_string());
                if site.broken.contains(path) {
                    return axum::http::StatusCode::INTERNAL_SERVER_ERROR.into_response();
                }
                match site.bodies.get(path) {
                    Some(body) if path == "/guide" => {
                        ([(header::CONTENT_TYPE, "application/pdf")], body.clone()).into_response()
                    }
                    Some(body) => {
                        ([(header::CONTENT_TYPE, "text/html")], body.clone()).into_response()
                    }
                    None => axum::http::StatusCode::NOT_FOUND.into_response(),
                }
            }
            let site = Arc::new(self);
            let app = Router::new().fallback(handle).with_state(site.clone());
            tokio::spawn(async move { axum::serve(listener, app).await.unwrap() });
            site
        }
    }

    struct Crawled {
        /// The paths of the pages that were read, sorted.
        pages: Vec<String>,
        unread: Vec<String>,
    }

    fn path(url: &str) -> String {
        Url::parse(url).unwrap().path().to_string()
    }

    async fn crawl(
        root_url: &str,
        max_pages: usize,
        known_urls: &[String],
        receiver_delay: Duration,
    ) -> Crawled {
        let config = WebSourceConfig::from_json(&serde_json::json!({
            "root_url": root_url,
            "max_pages": max_pages,
        }))
        .unwrap();
        let guard = Some(AddressGuard::for_loopback_site(&config));
        let (tx, mut rx) = mpsc::channel::<WebPage>(1);
        let receiver = tokio::spawn(async move {
            let mut pages = Vec::new();
            while let Some(page) = rx.recv().await {
                pages.push(path(&page.url));
                tokio::time::sleep(receiver_delay).await;
            }
            pages.sort();
            pages
        });
        let result = SpiderPageSource { guard }
            .crawl(&config, known_urls, tx)
            .await
            .unwrap();
        Crawled {
            pages: receiver.await.unwrap(),
            unread: result.unread_urls.iter().map(|url| path(url)).collect(),
        }
    }

    #[tokio::test]
    async fn a_slow_receiver_gets_every_page() {
        let paths: Vec<String> = (0..150).map(|i| format!("/page-{i}")).collect();
        let links: Vec<&str> = paths.iter().map(String::as_str).collect();
        let mut pages: Vec<(&str, &[&str])> = vec![("/", &links)];
        pages.extend(paths.iter().map(|path| (path.as_str(), links.as_slice())));
        let (root_url, _) = Site::new(&pages).serve().await;

        let crawled = crawl(&root_url, 0, &[], Duration::from_millis(5)).await;
        assert_eq!(crawled.pages.len(), 151);
        assert!(crawled.unread.is_empty());
    }

    #[tokio::test]
    async fn pages_behind_a_broken_page_are_still_read() {
        let mut site = Site::new(&[
            ("/", &["/fine", "/broken", "/removed"]),
            ("/fine", &[]),
            ("/behind-broken", &["/further-behind"]),
            ("/further-behind", &[]),
        ]);
        site.broken.insert("/broken".to_string());
        let (root_url, site) = site.serve().await;
        let known = [
            format!("{root_url}behind-broken"),
            format!("{root_url}long-gone"),
            "http://another-site.example/page".to_string(),
        ];

        let crawled = crawl(&root_url, 0, &known, Duration::ZERO).await;
        assert_eq!(
            crawled.pages,
            ["/", "/behind-broken", "/fine", "/further-behind"]
        );
        assert_eq!(crawled.unread, ["/broken", "/page"]);
        let requests = site.requests.lock().unwrap();
        assert!(requests.contains(&"/long-gone".to_string()));
        assert!(!requests.contains(&"/page".to_string()));
    }

    #[tokio::test]
    async fn a_linked_file_does_not_keep_unlinked_pages() {
        let (root_url, site) = Site::new(&[
            ("/", &["/a", "/guide"]),
            ("/a", &[]),
            ("/unlinked", &[]),
            ("/guide", &[]),
        ])
        .serve()
        .await;
        let known = [format!("{root_url}unlinked")];

        let crawled = crawl(&root_url, 0, &known, Duration::ZERO).await;
        assert_eq!(crawled.pages, ["/", "/a"]);
        assert!(crawled.unread.is_empty());
        let requests = site.requests.lock().unwrap();
        assert!(!requests.contains(&"/unlinked".to_string()));
    }

    #[tokio::test]
    async fn known_pages_beyond_the_page_limit_may_still_exist() {
        let (root_url, _) = Site::new(&[
            ("/", &["/d", "/b", "/c", "/a"]),
            ("/a", &[]),
            ("/b", &[]),
            ("/c", &[]),
            ("/d", &[]),
        ])
        .serve()
        .await;

        let known = [format!("{root_url}a"), format!("{root_url}d")];

        let crawled = crawl(&root_url, 3, &known, Duration::ZERO).await;
        assert_eq!(crawled.pages, ["/", "/a", "/b"]);
        assert_eq!(crawled.unread, ["/d"]);
    }

    #[tokio::test]
    async fn reads_pages_that_only_a_sitemap_lists() {
        let mut site = Site::new(&[("/from-sitemap", &[])]);
        site.add(
            "/",
            "<html><head><link rel=\"sitemap\" href=\"/map.xml\"></head><body>Home</body></html>",
        );
        let schema = "xmlns=\"http://www.sitemaps.org/schemas/sitemap/0.9\"";
        let listener = TcpListener::bind("127.0.0.1:0").await.unwrap();
        let root_url = format!("http://{}/", listener.local_addr().unwrap());
        site.add(
            "/map.xml",
            &format!(
                "<?xml version=\"1.0\"?><sitemapindex {schema}><sitemap>\
                 <loc>{root_url}nested.xml</loc></sitemap></sitemapindex>"
            ),
        );
        site.add(
            "/nested.xml",
            &format!(
                "<?xml version=\"1.0\"?><urlset {schema}><url>\
                 <loc>{root_url}from-sitemap</loc></url></urlset>"
            ),
        );
        site.serve_on(listener);

        let crawled = crawl(&root_url, 0, &[], Duration::ZERO).await;
        assert_eq!(crawled.pages, ["/", "/from-sitemap"]);
    }
}
