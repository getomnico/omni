use anyhow::{Context, Result, bail};
use async_trait::async_trait;
use scraper::{Html, Selector};
use sitemap::reader::{SiteMapEntity, SiteMapReader};
use sitemap::structs::Location;
use spider::client::StatusCode;
use spider::hashbrown::HashSet as LinkSet;
use spider::page::{Page, PageLinkBuildSettings};
use spider::url::Url;
use spider::website::{ProcessLinkStatus, Website};
use spider::{CaseInsensitiveString, Client, RelativeSelectors};
use std::collections::VecDeque;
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
        crawl.run(config, known_urls).await?;
        info!(
            "Fetched {} pages from {} in {:?}, {} of them failed",
            crawl.fetched,
            config.root_url,
            start.elapsed(),
            crawl.failed_urls.len()
        );
        Ok(CrawlResult {
            pages_crawled: crawl.fetched,
            failed_urls: crawl.failed_urls,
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
    queued: usize,
    fetched: usize,
    pages_read: usize,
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
            queued: 0,
            fetched: 0,
            pages_read: 0,
            failed_urls: Vec::new(),
            missed_links: false,
        }
    }

    async fn run(&mut self, config: &WebSourceConfig, known_urls: &[String]) -> Result<()> {
        let root = self.website.get_url().clone();
        self.enqueue(vec![root]).await;
        let Some(root) = self.queue.pop_front() else {
            info!(
                "The crawl settings or robots.txt don't allow {}",
                config.root_url
            );
            return Ok(());
        };
        let (context, sitemap_link) = self.fetch_root(root).await;
        let context = Arc::new(context);

        self.fetch_queue(&context).await?;
        self.enqueue_sitemaps(&context, sitemap_link).await?;
        self.fetch_queue(&context).await?;

        // The only links to a page may be on one that couldn't be read, so ask for the missing
        // pages themselves. If nothing was read, the whole site is likely down.
        if self.missed_links && self.pages_read > 0 {
            let site_url = context.site_url.as_deref();
            let missing = known_urls
                .iter()
                .filter(|url| is_on_site(url, config, site_url))
                .map(|url| CaseInsensitiveString::from(url.as_str()))
                .collect();
            self.enqueue(missing).await;
            self.fetch_queue(&context).await?;
        }
        Ok(())
    }

    async fn enqueue(&mut self, urls: Vec<CaseInsensitiveString>) {
        for url in urls {
            if self.queued >= self.limit {
                return;
            }
            if self.website.is_allowed_budgetless(&url) == ProcessLinkStatus::Allowed {
                self.website.insert_link(&url).await;
                self.queue.push_back(url);
                self.queued += 1;
            }
        }
    }

    /// Fetches the first page, following the site to another host if it redirects there.
    async fn fetch_root(&mut self, root: CaseInsensitiveString) -> (FetchContext, Option<String>) {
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
        let sitemap_link = find_sitemap_link(&page.get_html());
        self.handle_fetched(FetchedPage::new(&page, links)).await;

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
        self.enqueue(links).await;

        self.missed_links |= fetched.truncated;
        match fetched.content {
            PageContent::Read(page) => {
                self.pages_read += 1;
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
            if self.queued >= self.limit || self.tx.is_closed() {
                break;
            }
            let link = CaseInsensitiveString::from(sitemap_url.as_str());
            if self.website.is_allowed_budgetless(&link) != ProcessLinkStatus::Allowed {
                continue;
            }
            self.website.insert_link(&link).await;

            match fetch_sitemap(&self.client, &sitemap_url).await {
                Ok(SitemapFile::Found(body)) => {
                    sitemaps.extend(self.enqueue_sitemap_entries(&sitemap_url, &body).await);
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
    async fn enqueue_sitemap_entries(&mut self, sitemap_url: &str, body: &[u8]) -> Vec<String> {
        let mut nested = Vec::new();
        // Some sites answer any address with a normal page.
        if !body.starts_with(b"<?xml") {
            return nested;
        }
        for entity in SiteMapReader::new(body) {
            match entity {
                SiteMapEntity::Url(entry) => {
                    if let Location::Url(url) = entry.loc {
                        self.enqueue(vec![CaseInsensitiveString::from(url.as_str())])
                            .await;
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

/// Whether `url` is on the source's site, by the same rule spider follows links with.
fn is_on_site(url: &str, config: &WebSourceConfig, site_url: Option<&Url>) -> bool {
    let host = |url: &Url| url.host_str().map(str::to_string);
    let Some(page_host) = Url::parse(url).ok().as_ref().and_then(host) else {
        return false;
    };
    let root_host = Url::parse(&config.root_url).ok().as_ref().and_then(host);
    [root_host, site_url.and_then(host)]
        .into_iter()
        .flatten()
        .any(|site_host| {
            page_host == site_host
                || (config.include_subdomains && base_domain(&page_host) == base_domain(&site_host))
        })
}

fn base_domain(host: &str) -> &str {
    host.rmatch_indices('.')
        .nth(1)
        .map_or(host, |(dot, _)| &host[dot + 1..])
}

#[cfg(test)]
mod tests {
    use super::*;
    use axum::Router;
    use axum::extract::State;
    use axum::http::{Uri, header};
    use axum::response::{IntoResponse, Response};
    use std::collections::{HashMap, HashSet};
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
        failed: Vec<String>,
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
            failed: result.failed_urls.iter().map(|url| path(url)).collect(),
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
        assert!(crawled.failed.is_empty());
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
        assert_eq!(crawled.failed, ["/broken"]);
        let requests = site.requests.lock().unwrap();
        assert!(requests.contains(&"/long-gone".to_string()));
        assert!(!requests.contains(&"/page".to_string()));
    }

    #[tokio::test]
    async fn a_complete_crawl_leaves_out_unlinked_pages() {
        let (root_url, site) = Site::new(&[("/", &["/a"]), ("/a", &[]), ("/unlinked", &[])])
            .serve()
            .await;
        let known = [format!("{root_url}unlinked")];

        let crawled = crawl(&root_url, 0, &known, Duration::ZERO).await;
        assert_eq!(crawled.pages, ["/", "/a"]);
        let requests = site.requests.lock().unwrap();
        assert!(!requests.contains(&"/unlinked".to_string()));
    }

    #[tokio::test]
    async fn the_page_limit_keeps_the_same_pages_every_time() {
        let (root_url, _) = Site::new(&[
            ("/", &["/d", "/b", "/c", "/a"]),
            ("/a", &[]),
            ("/b", &[]),
            ("/c", &[]),
            ("/d", &[]),
        ])
        .serve()
        .await;

        let crawled = crawl(&root_url, 3, &[], Duration::ZERO).await;
        assert_eq!(crawled.pages, ["/", "/a", "/b"]);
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
