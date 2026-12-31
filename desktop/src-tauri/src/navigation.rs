//! Where windows may go. The main window stays on the workspace; everything else goes to the
//! system browser, so page content can never open a window of the app's own.

use url::Url;

/// The app's own bundled pages: tauri://localhost on macOS and Linux, http://tauri.localhost on Windows.
pub fn is_bundled_page(url: &Url) -> bool {
    match url.scheme() {
        "tauri" => url.host_str() == Some("localhost"),
        "http" | "https" => url.host_str() == Some("tauri.localhost"),
        _ => false,
    }
}

pub fn same_origin(url: &Url, origin: &str) -> bool {
    url.origin().ascii_serialization() == origin
}

/// Links the workspace may open in the system browser: https, or its own origin.
pub fn is_allowed_external(url: &Url, workspace_origin: Option<&str>) -> bool {
    if !url.username().is_empty() || url.password().is_some() {
        return false;
    }
    url.scheme() == "https" || workspace_origin.is_some_and(|origin| same_origin(url, origin))
}

pub fn open_in_browser(url: &Url) {
    if let Err(err) = tauri_plugin_opener::open_url(url.as_str(), None::<&str>) {
        tracing::warn!("The browser couldn't be opened: {err}");
    }
}

/// What the main window may load. Frames inside the page also come through here on macOS and
/// Linux, so about:, blob: and data: documents (srcdoc and sandboxed artifacts) stay allowed.
pub fn workspace_may_load(url: &Url, workspace_origin: &str) -> bool {
    match url.scheme() {
        "about" | "blob" | "data" => true,
        _ => same_origin(url, workspace_origin),
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn url(raw: &str) -> Url {
        Url::parse(raw).unwrap()
    }

    #[test]
    fn bundled_pages() {
        assert!(is_bundled_page(&url("tauri://localhost/signin.html")));
        assert!(is_bundled_page(&url("http://tauri.localhost/signin.html")));
        assert!(!is_bundled_page(&url("https://acme.cloud.getomni.co/")));
        assert!(!is_bundled_page(&url("tauri://evil/x")));
    }

    #[test]
    fn the_workspace_window_stays_on_the_workspace() {
        let origin = "https://acme.cloud.getomni.co";
        assert!(workspace_may_load(
            &url("https://acme.cloud.getomni.co/chat/1"),
            origin
        ));
        assert!(workspace_may_load(&url("about:srcdoc"), origin));
        assert!(!workspace_may_load(&url("https://evil.com/"), origin));
        assert!(!workspace_may_load(
            &url("http://acme.cloud.getomni.co/"),
            origin
        ));
        assert!(!workspace_may_load(
            &url("tauri://localhost/signin.html"),
            origin
        ));
    }

    #[test]
    fn external_links() {
        let origin = Some("http://acme.localhost:3000");
        assert!(is_allowed_external(
            &url("https://accounts.google.com/o/oauth2"),
            origin
        ));
        assert!(is_allowed_external(
            &url("http://acme.localhost:3000/api/oauth/start"),
            origin
        ));
        assert!(!is_allowed_external(&url("http://evil.com/"), origin));
        assert!(!is_allowed_external(&url("file:///etc/passwd"), origin));
        assert!(!is_allowed_external(
            &url("https://user:pw@evil.com/"),
            origin
        ));
    }
}
