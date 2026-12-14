/// The one definition of what a source type slug or alias looks like. The same
/// rule is enforced by the `source_types` table, so keep them in step.
pub const MAX_SLUG_LENGTH: usize = 50;

pub fn is_valid_slug(value: &str) -> bool {
    let mut bytes = value.bytes();
    value.len() >= 2
        && value.len() <= MAX_SLUG_LENGTH
        && matches!(bytes.next(), Some(b'a'..=b'z'))
        && bytes.all(|byte| {
            byte.is_ascii_lowercase() || byte.is_ascii_digit() || matches!(byte, b'_' | b'-')
        })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn accepts_lowercase_slugs() {
        for slug in ["slack", "google_drive", "acme-wiki", "wiki2"] {
            assert!(is_valid_slug(slug), "{slug}");
        }
    }

    #[test]
    fn rejects_other_shapes() {
        for slug in [
            "",
            "x",
            "Gmail",
            "1pass",
            "a b",
            "a.b",
            "_x",
            &"a".repeat(51),
        ] {
            assert!(!is_valid_slug(slug), "{slug}");
        }
    }
}
