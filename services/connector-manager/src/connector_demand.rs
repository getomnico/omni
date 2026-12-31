//! Asks the deployment to start a connector that has sources but isn't
//! running.
//!
//! When `CONNECTOR_DEMAND_URL` is set, the connector manager sends it an empty
//! POST. The request carries no data: the receiver (Omni Cloud's control
//! plane) reads which connectors have sources from the tenant database. Self
//! hosted installs leave the URL unset, and the admin enables the connector.

use std::sync::Arc;
use std::time::{Duration, Instant};

use dashmap::DashMap;
use tracing::{debug, info, warn};

/// A connector that hasn't started yet is asked for again after this long.
const RESEND_AFTER: Duration = Duration::from_secs(5 * 60);
const REQUEST_TIMEOUT: Duration = Duration::from_secs(10);

pub struct ConnectorDemand {
    url: Option<String>,
    client: reqwest::Client,
    last_sent: Arc<DashMap<String, Instant>>,
}

impl ConnectorDemand {
    pub fn new(url: Option<String>) -> Self {
        Self {
            url,
            client: reqwest::Client::builder()
                .timeout(REQUEST_TIMEOUT)
                .build()
                .expect("reqwest client with a timeout always builds"),
            last_sent: Arc::new(DashMap::new()),
        }
    }

    /// Requests the connector for `source_type`, at most once per
    /// `RESEND_AFTER`. Returns at once; the request runs in the background.
    pub fn request(&self, source_type: &str) {
        let Some(url) = self.url.clone() else {
            return;
        };
        if !self.claim(source_type, Instant::now()) {
            debug!("Connector for {source_type} was requested recently");
            return;
        }
        info!("Requesting a connector for {source_type} from {url}");
        let client = self.client.clone();
        let last_sent = self.last_sent.clone();
        let source_type = source_type.to_string();
        tokio::spawn(async move {
            let failure = match client.post(&url).send().await {
                Ok(response) if response.status().is_success() => return,
                Ok(response) => format!("returned {}", response.status()),
                Err(error) => format!("failed: {error}"),
            };
            warn!("Connector request for {source_type} {failure}");
            // Let the next scheduler tick retry instead of waiting out the window.
            last_sent.remove(&source_type);
        });
    }

    fn claim(&self, source_type: &str, now: Instant) -> bool {
        let mut claimed = false;
        self.last_sent
            .entry(source_type.to_string())
            .and_modify(|sent| {
                if now.duration_since(*sent) >= RESEND_AFTER {
                    *sent = now;
                    claimed = true;
                }
            })
            .or_insert_with(|| {
                claimed = true;
                now
            });
        claimed
    }
}

#[cfg(test)]
mod tests {
    use std::sync::atomic::{AtomicUsize, Ordering};

    use axum::{Router, routing::post};

    use super::*;

    #[tokio::test]
    async fn posts_to_the_demand_url_once_per_window() {
        let received = Arc::new(AtomicUsize::new(0));
        let counter = received.clone();
        let app = Router::new().route(
            "/reconcile",
            post(move || async move {
                counter.fetch_add(1, Ordering::SeqCst);
            }),
        );
        let listener = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
        let address = listener.local_addr().unwrap();
        tokio::spawn(async move { axum::serve(listener, app).await.unwrap() });

        let demand = ConnectorDemand::new(Some(format!("http://{address}/reconcile")));
        demand.request("slack");
        demand.request("slack");
        demand.request("jira");

        let deadline = Instant::now() + Duration::from_secs(5);
        while received.load(Ordering::SeqCst) < 2 && Instant::now() < deadline {
            tokio::time::sleep(Duration::from_millis(20)).await;
        }
        tokio::time::sleep(Duration::from_millis(100)).await;
        assert_eq!(received.load(Ordering::SeqCst), 2);
    }

    #[test]
    fn does_nothing_without_a_demand_url() {
        let demand = ConnectorDemand::new(None);
        demand.request("slack");
        assert!(demand.last_sent.is_empty());
    }

    #[test]
    fn requests_each_source_type_once_per_window() {
        let demand = ConnectorDemand::new(Some("http://control-plane".to_string()));
        let start = Instant::now();
        assert!(demand.claim("slack", start));
        assert!(!demand.claim("slack", start + Duration::from_secs(60)));
        assert!(demand.claim("jira", start + Duration::from_secs(60)));
        assert!(demand.claim("slack", start + RESEND_AFTER));
    }
}
