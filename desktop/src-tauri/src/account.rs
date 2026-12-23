//! The signed-in workspace. Its address, and its name on Omni Cloud, go in a plain file; the device token goes in the
//! OS credential store (Keychain, Credential Manager or the Secret Service).

use std::fs;
use std::io;
use std::path::{Path, PathBuf};

use serde::{Deserialize, Serialize};

use crate::local::grants::write_private;

const KEYRING_SERVICE: &str = "co.getomni.desktop";

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Account {
    pub origin: String,
    /// The workspace's name on Omni Cloud, or None for a server that isn't on Omni Cloud.
    pub slug: Option<String>,
    pub device_id: String,
    pub device_token: String,
}

#[derive(Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
struct StoredAccount {
    origin: String,
    #[serde(default)]
    slug: Option<String>,
    device_id: String,
}

#[derive(Debug, thiserror::Error)]
pub enum AccountError {
    #[error("Omni can't store your sign-in securely on this computer.")]
    SecureStorage(#[source] keyring::Error),
    #[error(transparent)]
    Io(#[from] io::Error),
}

pub struct AccountStore {
    file: PathBuf,
}

fn entry(device_id: &str) -> keyring::Result<keyring::Entry> {
    keyring::Entry::new(KEYRING_SERVICE, &format!("device:{device_id}"))
}

impl AccountStore {
    pub fn new(dir: &Path) -> AccountStore {
        AccountStore {
            file: dir.join("account.json"),
        }
    }

    /// The stored account, or None when there's none or its token can't be read.
    pub fn load(&self) -> Option<Account> {
        let raw = fs::read(&self.file).ok()?;
        let stored: StoredAccount = serde_json::from_slice(&raw).ok()?;
        let token = match entry(&stored.device_id).and_then(|e| e.get_password()) {
            Ok(token) => token,
            Err(err) => {
                tracing::warn!("The device token couldn't be read: {err}");
                return None;
            }
        };
        Some(Account {
            origin: stored.origin,
            slug: stored.slug,
            device_id: stored.device_id,
            device_token: token,
        })
    }

    pub fn save(&self, account: &Account) -> Result<(), AccountError> {
        let previous = fs::read(&self.file)
            .ok()
            .and_then(|raw| serde_json::from_slice::<StoredAccount>(&raw).ok())
            .map(|stored| stored.device_id)
            .filter(|id| *id != account.device_id);
        entry(&account.device_id)
            .and_then(|e| e.set_password(&account.device_token))
            .map_err(AccountError::SecureStorage)?;
        let stored = StoredAccount {
            origin: account.origin.clone(),
            slug: account.slug.clone(),
            device_id: account.device_id.clone(),
        };
        write_private(
            &self.file,
            &serde_json::to_vec_pretty(&stored).map_err(io::Error::other)?,
        )?;
        if let Some(previous) = previous
            && let Err(err) = entry(&previous).and_then(|e| e.delete_credential())
        {
            tracing::warn!("The previous device token couldn't be removed: {err}");
        }
        Ok(())
    }

    pub fn clear(&self, account: &Account) {
        if let Err(err) = entry(&account.device_id).and_then(|e| e.delete_credential()) {
            tracing::warn!("The device token couldn't be removed: {err}");
        }
        let _ = fs::remove_file(&self.file);
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn reads_accounts_saved_before_any_server_could_be_used() {
        let old: StoredAccount = serde_json::from_str(
            r#"{"origin":"https://acme.cloud.getomni.co","slug":"acme","deviceId":"d1"}"#,
        )
        .unwrap();
        assert_eq!(old.slug.as_deref(), Some("acme"));
        let server: StoredAccount = serde_json::from_str(
            r#"{"origin":"https://omni.example.com","slug":null,"deviceId":"d2"}"#,
        )
        .unwrap();
        assert_eq!(server.slug, None);
    }
}
