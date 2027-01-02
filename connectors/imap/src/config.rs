use anyhow::{Context, Result};
use serde::{Deserialize, Serialize};

use crate::client::MailFolder;
use crate::models::decode_folder_name;

/// IMAP credentials stored in `ServiceCredential.credentials`.
#[derive(Debug, Clone, Deserialize)]
pub struct ImapCredentials {
    pub username: String,
    pub password: String,
}

/// Per-account IMAP configuration stored in `Source.config`.
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct ImapAccountConfig {
    /// Human-readable display name for this account.
    pub display_name: Option<String>,
    /// IMAP server hostname.
    pub host: String,
    /// IMAP server port (default 993 for TLS).
    pub port: u16,
    /// Encryption mode.  Currently only `"tls"` (implicit TLS, a.k.a. SSL)
    /// is supported.  Connections without TLS are not allowed.
    #[serde(default = "default_encryption")]
    pub encryption: String,
    /// Folders that should be indexed (empty = index all).
    #[serde(default)]
    pub folder_allowlist: Vec<String>,
    /// Folders that should never be indexed.
    /// Defaults to the most common names for Trash and Spam folders across
    /// major IMAP providers (Gmail, Outlook, Apple Mail, Dovecot, etc.).
    #[serde(default = "default_folder_denylist")]
    pub folder_denylist: Vec<String>,
    /// Maximum message size in bytes to process (0 = unlimited).
    #[serde(default)]
    pub max_message_size: u64,
    /// Optional URL template for generating webmail links.
    /// Supported placeholders: `{folder}`, `{uid}`, `{message_id}`.
    #[serde(default)]
    pub webmail_url_template: Option<String>,
    /// Whether periodic sync is enabled.
    #[serde(default = "default_true")]
    pub sync_enabled: bool,
}

fn default_encryption() -> String {
    "tls".to_string()
}

fn default_folder_denylist() -> Vec<String> {
    // Common Trash/Spam folder names across major providers.
    // Gmail uses "[Gmail]/Trash" and "[Gmail]/Spam"; Outlook uses
    // "Deleted Items" and "Junk Email"; Apple/Dovecot use "Trash" and "Junk".
    // Users can override this entirely by setting folder_denylist in config.
    vec![
        "Trash".to_string(),
        "Spam".to_string(),
        "Junk".to_string(),
        "Junk Email".to_string(),
        "Deleted Items".to_string(),
        "Deleted Messages".to_string(),
        "[Gmail]/Trash".to_string(),
        "[Gmail]/Spam".to_string(),
    ]
}

fn default_true() -> bool {
    true
}

impl ImapAccountConfig {
    pub fn from_source_config(config: &serde_json::Value) -> Result<Self> {
        serde_json::from_value(config.clone()).context("Failed to parse IMAP account config")
    }

    /// Returns true if the given folder should be indexed.
    pub fn should_index_folder(&self, folder: &MailFolder) -> bool {
        let name = decode_folder_name(&folder.name).to_lowercase();
        // A configured name matches the folder as listed or as the mail client shows it.
        let matches = |configured: &String, candidate: &str| {
            decode_folder_name(configured).to_lowercase() == candidate
        };

        // Denylist takes priority, and covers the folders inside a denied one.
        let mut ancestors = vec![name.as_str()];
        if let Some(delimiter) = &folder.delimiter {
            // Some servers list every folder under INBOX, as in `INBOX.Trash`.
            let under_inbox = name.strip_prefix(&format!("inbox{delimiter}"));
            for path in std::iter::once(name.as_str()).chain(under_inbox) {
                ancestors.push(path);
                ancestors.extend(
                    path.match_indices(delimiter.as_str())
                        .map(|(end, _)| &path[..end])
                        .filter(|ancestor| *ancestor != "inbox"),
                );
            }
        }
        if self
            .folder_denylist
            .iter()
            .any(|d| ancestors.iter().any(|a| matches(d, a)))
        {
            return false;
        }
        // If allowlist is non-empty, only listed folders are indexed.
        if !self.folder_allowlist.is_empty() {
            return self.folder_allowlist.iter().any(|a| matches(a, &name));
        }
        true
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    fn folder(name: &str) -> MailFolder {
        MailFolder {
            name: name.to_string(),
            delimiter: Some("/".to_string()),
        }
    }

    #[test]
    fn test_config_from_json_defaults() {
        let cfg_json = json!({
            "host": "imap.example.com",
            "port": 993
        });
        let cfg: ImapAccountConfig = serde_json::from_value(cfg_json).unwrap();
        assert_eq!(cfg.host, "imap.example.com");
        assert_eq!(cfg.port, 993);
        assert_eq!(cfg.encryption, "tls");
        assert!(cfg.sync_enabled);
        assert!(cfg.folder_allowlist.is_empty());
        assert!(cfg.folder_denylist.iter().any(|f| f == "Trash"));
        assert!(cfg.folder_denylist.iter().any(|f| f == "Spam"));
        assert_eq!(cfg.max_message_size, 0);
        assert_eq!(cfg.webmail_url_template, None);
    }

    #[test]
    fn test_folder_filtering_allowlist_only() {
        let cfg = ImapAccountConfig {
            display_name: None,
            host: "mail.example.com".into(),
            port: 993,
            encryption: "tls".into(),
            folder_allowlist: vec!["INBOX".into(), "Sent".into()],
            folder_denylist: vec![],
            webmail_url_template: None,
            max_message_size: 0,
            sync_enabled: true,
        };
        assert!(cfg.should_index_folder(&folder("INBOX")));
        assert!(cfg.should_index_folder(&folder("Sent")));
        assert!(!cfg.should_index_folder(&folder("Drafts")));
        assert!(!cfg.should_index_folder(&folder("Trash")));
    }

    #[test]
    fn test_folder_filtering_denylist_only() {
        let cfg = ImapAccountConfig {
            display_name: None,
            host: "mail.example.com".into(),
            port: 993,
            encryption: "tls".into(),
            folder_allowlist: vec![],
            folder_denylist: vec!["Spam".into(), "Trash".into()],
            max_message_size: 0,
            webmail_url_template: None,
            sync_enabled: true,
        };
        assert!(cfg.should_index_folder(&folder("INBOX")));
        assert!(cfg.should_index_folder(&folder("Sent")));
        assert!(!cfg.should_index_folder(&folder("Spam")));
        assert!(!cfg.should_index_folder(&folder("Trash")));
    }

    #[test]
    fn test_folder_filtering_denylist_beats_allowlist() {
        let cfg = ImapAccountConfig {
            display_name: None,
            host: "mail.example.com".into(),
            port: 993,
            encryption: "tls".into(),
            folder_allowlist: vec!["INBOX".into()],
            folder_denylist: vec!["INBOX".into()],
            max_message_size: 0,
            webmail_url_template: None,
            sync_enabled: true,
        };
        assert!(!cfg.should_index_folder(&folder("INBOX")));
    }

    #[test]
    fn test_folder_filtering_denylist_covers_subfolders_and_inbox_namespace() {
        let cfg: ImapAccountConfig = serde_json::from_value(json!({
            "host": "mail.example.com",
            "port": 993,
        }))
        .unwrap();
        let dotted = |name: &str| MailFolder {
            name: name.to_string(),
            delimiter: Some(".".to_string()),
        };
        assert!(!cfg.should_index_folder(&folder("Trash/Receipts")));
        assert!(!cfg.should_index_folder(&dotted("INBOX.Trash")));
        assert!(!cfg.should_index_folder(&dotted("INBOX.Spam.Old")));
        assert!(cfg.should_index_folder(&dotted("INBOX.Projects")));
        assert!(cfg.should_index_folder(&dotted("INBOX")));
    }

    #[test]
    fn test_folder_filtering_case_insensitive() {
        let cfg = ImapAccountConfig {
            display_name: None,
            host: "mail.example.com".into(),
            port: 993,
            encryption: "tls".into(),
            folder_allowlist: vec!["inbox".into()],
            folder_denylist: vec![],
            webmail_url_template: None,
            max_message_size: 0,
            sync_enabled: true,
        };
        assert!(cfg.should_index_folder(&folder("INBOX")));
        assert!(cfg.should_index_folder(&folder("inbox")));
        assert!(cfg.should_index_folder(&folder("Inbox")));
    }
}
