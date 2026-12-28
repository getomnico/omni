//! Text of an HTML mail body, for when the connector manager can't convert
//! it. Raw HTML tags must not be indexed, and a body is worth keeping even
//! when converted plainly: a message indexed without it is not fetched again.

use tracing::warn;

/// The body as Markdown, or as plain text when that conversion fails.
pub fn html_to_text(html: &str) -> String {
    let converter = htmd::HtmlToMarkdown::builder()
        .skip_tags(vec!["head", "script", "style"])
        .build();
    match converter.convert(html) {
        Ok(markdown) if !markdown.trim().is_empty() => markdown,
        Ok(_) => strip_html_tags(html),
        Err(e) => {
            warn!("HTML to Markdown conversion failed ({}), stripping tags", e);
            strip_html_tags(html)
        }
    }
}

/// Drops tags, scripts and styles, decodes the common entities and collapses
/// whitespace.
fn strip_html_tags(html: &str) -> String {
    let mut out = String::with_capacity(html.len());
    let mut in_tag = false;
    let mut in_script_or_style = false;
    let mut tag = String::new();
    for ch in html.chars() {
        if in_tag {
            if ch == '>' {
                in_tag = false;
                let lower = tag.to_ascii_lowercase();
                if lower.starts_with("script") || lower.starts_with("style") {
                    in_script_or_style = true;
                } else if lower.starts_with("/script") || lower.starts_with("/style") {
                    in_script_or_style = false;
                }
                tag.clear();
            } else {
                tag.push(ch);
            }
        } else if ch == '<' {
            in_tag = true;
        } else if !in_script_or_style {
            out.push(ch);
        }
    }
    let decoded = out
        .replace("&nbsp;", " ")
        .replace("&lt;", "<")
        .replace("&gt;", ">")
        .replace("&quot;", "\"")
        .replace("&#39;", "'")
        .replace("&apos;", "'")
        .replace("&amp;", "&");
    decoded.split_whitespace().collect::<Vec<_>>().join(" ")
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn converts_html_to_markdown() {
        let text = html_to_text(
            "<html><head><title>T</title><style>body{color:red}</style></head>\
             <body><h1>Title</h1><script>var x=1;</script><p>Hello world</p></body></html>",
        );
        assert!(text.contains("Title"));
        assert!(text.contains("Hello world"));
        assert!(!text.contains("<p>"));
        assert!(!text.contains("color:red"));
        assert!(!text.contains("var x"));
    }

    #[test]
    fn stripping_drops_scripts_styles_and_tags() {
        let stripped = strip_html_tags(
            "<style>body{color:red}</style><div><script>var x=1;</script>Hello <b>world</b>&nbsp;&amp; bye</div>",
        );
        assert_eq!(stripped, "Hello world & bye");
    }
}
