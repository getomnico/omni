//! The folders the user shared, kept in a file in the app's data folder. Absolute paths never
//! leave the device.

use std::fs;
use std::io;
use std::path::{Path, PathBuf};

use serde::{Deserialize, Serialize};
use serde_json::Value;
use tokio::sync::watch;

use super::command_policy::is_valid_prefix;
use super::paths::{Grant, denied_reason, realpath};
use super::protocol::RootAnnouncement;

pub const MAX_GRANTS: usize = 50;
pub const MAX_COMMAND_PREFIXES: usize = 100;
const MAX_LABEL_CHARS: usize = 200;

#[derive(Debug, Clone, PartialEq, Eq, thiserror::Error)]
#[error("{0}")]
pub struct GrantError(pub String);

#[derive(Debug, Default, Serialize)]
#[serde(rename_all = "camelCase")]
struct StoredFile {
    notice_shown: bool,
    folders: Vec<Grant>,
}

/// The file as written by any version of the app: fields that came later may be missing.
#[derive(Deserialize)]
#[serde(rename_all = "camelCase")]
struct LooseFile {
    #[serde(default)]
    notice_shown: Option<bool>,
    #[serde(default)]
    folders: Vec<Value>,
}

#[derive(Deserialize)]
#[serde(rename_all = "camelCase")]
struct LooseGrant {
    root_id: String,
    path: PathBuf,
    label: String,
    read_only: bool,
    allow_env_files: bool,
    #[serde(default)]
    allow_commands: Option<bool>,
    #[serde(default)]
    command_prefixes: Option<Vec<Value>>,
}

fn parse_grant(raw: Value) -> Option<Grant> {
    let loose: LooseGrant = serde_json::from_value(raw).ok()?;
    // Folders shared before commands existed have neither field; commands stay off for them.
    let command_prefixes = loose
        .command_prefixes
        .unwrap_or_default()
        .into_iter()
        .filter_map(|prefix| match prefix {
            Value::String(prefix) if is_valid_prefix(&prefix) => Some(prefix),
            _ => None,
        })
        .collect();
    Some(Grant {
        root_id: loose.root_id,
        path: loose.path,
        label: loose.label,
        read_only: loose.read_only,
        allow_env_files: loose.allow_env_files,
        allow_commands: loose.allow_commands == Some(true) && !loose.read_only,
        command_prefixes,
    })
}

fn load(file: &Path) -> io::Result<StoredFile> {
    let raw = match fs::read(file) {
        Ok(raw) => raw,
        Err(err) if err.kind() == io::ErrorKind::NotFound => return Ok(StoredFile::default()),
        Err(err) => return Err(err),
    };
    let parsed: LooseFile = serde_json::from_slice(&raw).map_err(io::Error::other)?;
    Ok(StoredFile {
        notice_shown: parsed.notice_shown == Some(true),
        // A grant that doesn't parse is dropped rather than guessed at.
        folders: parsed.folders.into_iter().filter_map(parse_grant).collect(),
    })
}

pub fn announce(grant: &Grant) -> RootAnnouncement {
    RootAnnouncement {
        root_id: grant.root_id.clone(),
        label: grant.label.clone(),
        read_only: grant.read_only,
        allow_commands: grant.allow_commands,
    }
}

/// A change to a folder's switches; None leaves a switch as it is.
#[derive(Debug, Default, Clone, Copy, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct GrantChange {
    pub read_only: Option<bool>,
    pub allow_env_files: Option<bool>,
    pub allow_commands: Option<bool>,
}

pub struct GrantStore {
    /// None while no one is signed in: nothing is shared then.
    file: Option<PathBuf>,
    state: StoredFile,
    changes: watch::Sender<u64>,
}

impl GrantStore {
    pub fn open(file: PathBuf) -> io::Result<GrantStore> {
        let state = load(&file)?;
        Ok(GrantStore {
            file: Some(file),
            state,
            changes: watch::Sender::new(0),
        })
    }

    pub fn signed_out() -> GrantStore {
        GrantStore {
            file: None,
            state: StoredFile::default(),
            changes: watch::Sender::new(0),
        }
    }

    /// Loads another account's folders, or none when `file` is None.
    pub fn switch_to(&mut self, file: Option<PathBuf>) -> io::Result<()> {
        let state = match &file {
            Some(file) => load(file)?,
            None => StoredFile::default(),
        };
        self.file = file;
        self.state = state;
        self.changes.send_modify(|n| *n += 1);
        Ok(())
    }

    /// Ticks after every change to the folders.
    pub fn subscribe(&self) -> watch::Receiver<u64> {
        self.changes.subscribe()
    }

    pub fn list(&self) -> Vec<Grant> {
        self.state.folders.clone()
    }

    pub fn get(&self, root_id: &str) -> Option<Grant> {
        self.state
            .folders
            .iter()
            .find(|g| g.root_id == root_id)
            .cloned()
    }

    pub fn notice_shown(&self) -> bool {
        self.state.notice_shown
    }

    pub fn mark_notice_shown(&mut self) -> io::Result<()> {
        self.state.notice_shown = true;
        self.save()
    }

    /// What the workspace is told: ids, labels and whether edits are allowed.
    pub fn announcement(&self) -> Vec<RootAnnouncement> {
        self.state.folders.iter().map(announce).collect()
    }

    /// Shares a folder. Sharing one that's already shared returns the existing grant.
    pub fn add(&mut self, chosen: &Path) -> Result<Grant, GrantError> {
        let abs =
            realpath(chosen).map_err(|_| GrantError("That folder couldn't be opened.".into()))?;
        if !abs.is_dir() {
            return Err(GrantError("Choose a folder, not a file.".into()));
        }
        if abs.parent().is_none() {
            return Err(GrantError(
                "A whole drive can't be shared. Choose a folder on it.".into(),
            ));
        }
        let parts: Vec<String> = abs
            .components()
            .filter_map(|c| match c {
                std::path::Component::Normal(part) => Some(part.to_string_lossy().into_owned()),
                _ => None,
            })
            .collect();
        if let Some(reason) = denied_reason(&parts, true) {
            return Err(GrantError(format!(
                "That folder can't be shared: {reason}."
            )));
        }
        if let Some(existing) = self.state.folders.iter().find(|g| g.path == abs) {
            return Ok(existing.clone());
        }
        if self.state.folders.len() >= MAX_GRANTS {
            return Err(GrantError(format!(
                "You can share up to {MAX_GRANTS} folders. Remove one first."
            )));
        }
        let base = abs
            .file_name()
            .map(|n| n.to_string_lossy().into_owned())
            .unwrap_or_else(|| abs.display().to_string());
        let grant = Grant {
            root_id: uuid::Uuid::new_v4().to_string(),
            path: abs,
            label: self.unique_label(&base),
            read_only: false,
            allow_env_files: false,
            allow_commands: false,
            command_prefixes: vec![],
        };
        self.state.folders.push(grant.clone());
        self.changed()?;
        Ok(grant)
    }

    pub fn remove(&mut self, root_id: &str) -> Result<(), GrantError> {
        let before = self.state.folders.len();
        self.state.folders.retain(|g| g.root_id != root_id);
        if self.state.folders.len() != before {
            self.changed()?;
        }
        Ok(())
    }

    pub fn update(&mut self, root_id: &str, change: GrantChange) -> Result<(), GrantError> {
        let grant = self.find(root_id)?;
        if let Some(read_only) = change.read_only {
            grant.read_only = read_only;
        }
        if let Some(allow) = change.allow_env_files {
            grant.allow_env_files = allow;
        }
        if let Some(allow) = change.allow_commands {
            grant.allow_commands = allow;
        }
        // Commands can change any file, so a read-only folder never runs them.
        if grant.read_only {
            grant.allow_commands = false;
        }
        self.changed()
    }

    pub fn add_command_prefix(&mut self, root_id: &str, prefix: &str) -> Result<(), GrantError> {
        let grant = self.find(root_id)?;
        if !is_valid_prefix(prefix) {
            return Err(GrantError(format!("\"{prefix}\" can't be always allowed.")));
        }
        if grant.command_prefixes.iter().any(|p| p == prefix) {
            return Ok(());
        }
        if grant.command_prefixes.len() >= MAX_COMMAND_PREFIXES {
            return Err(GrantError(format!(
                "A folder can have up to {MAX_COMMAND_PREFIXES} always-allowed commands."
            )));
        }
        grant.command_prefixes.push(prefix.to_owned());
        self.changed()
    }

    pub fn remove_command_prefix(&mut self, root_id: &str, prefix: &str) -> Result<(), GrantError> {
        let grant = self.find(root_id)?;
        let before = grant.command_prefixes.len();
        grant.command_prefixes.retain(|p| p != prefix);
        if grant.command_prefixes.len() != before {
            self.changed()?;
        }
        Ok(())
    }

    fn find(&mut self, root_id: &str) -> Result<&mut Grant, GrantError> {
        self.state
            .folders
            .iter_mut()
            .find(|g| g.root_id == root_id)
            .ok_or_else(|| GrantError("That folder is no longer shared.".into()))
    }

    fn unique_label(&self, base: &str) -> String {
        let short: String = base.chars().take(MAX_LABEL_CHARS - 5).collect();
        let taken = |label: &str| self.state.folders.iter().any(|g| g.label == label);
        if !taken(&short) {
            return short;
        }
        (2..)
            .map(|n| format!("{short} ({n})"))
            .find(|label| !taken(label))
            .expect("an unused label")
    }

    fn changed(&mut self) -> Result<(), GrantError> {
        if self.file.is_none() {
            return Err(GrantError("Sign in to Omni to share folders.".into()));
        }
        self.save()
            .map_err(|err| GrantError(format!("The folder list couldn't be saved: {err}")))?;
        self.changes.send_modify(|n| *n += 1);
        Ok(())
    }

    fn save(&self) -> io::Result<()> {
        let Some(file) = &self.file else {
            return Ok(());
        };
        write_private(
            file,
            &serde_json::to_vec_pretty(&self.state).map_err(io::Error::other)?,
        )
    }
}

/// Writes a file only this user can read, through a temporary file and a rename.
pub fn write_private(file: &Path, content: &[u8]) -> io::Result<()> {
    let mut tmp = file.as_os_str().to_owned();
    tmp.push(".tmp");
    let tmp = PathBuf::from(tmp);
    {
        let mut options = fs::OpenOptions::new();
        options.write(true).create(true).truncate(true);
        #[cfg(unix)]
        std::os::unix::fs::OpenOptionsExt::mode(&mut options, 0o600);
        let mut handle = options.open(&tmp)?;
        io::Write::write_all(&mut handle, content)?;
    }
    fs::rename(&tmp, file)
}

#[cfg(test)]
mod tests {
    use super::*;

    fn temp() -> PathBuf {
        let dir = std::env::temp_dir().join(format!("omni-grants-{}", uuid::Uuid::new_v4()));
        fs::create_dir_all(&dir).unwrap();
        realpath(&dir).unwrap()
    }

    #[test]
    fn old_files_load_with_commands_off_and_bad_prefixes_dropped() {
        let dir = temp();
        let file = dir.join("folders.json");
        fs::write(
            &file,
            serde_json::json!({
                "noticeShown": true,
                "folders": [
                    { "rootId": "a", "path": "/x/a", "label": "a", "readOnly": false, "allowEnvFiles": false },
                    { "rootId": "b", "path": "/x/b", "label": "b", "readOnly": false, "allowEnvFiles": false,
                      "allowCommands": true, "commandPrefixes": ["npm test", "python", "rm -rf; x"] },
                    { "rootId": "c", "path": "/x/c", "label": "c", "readOnly": true, "allowEnvFiles": false,
                      "allowCommands": true, "commandPrefixes": [] },
                    { "rootId": "d", "label": "no path" }
                ]
            })
            .to_string(),
        )
        .unwrap();
        let mut store = GrantStore::open(file).unwrap();
        assert!(store.notice_shown());
        let announced: Vec<_> = store
            .announcement()
            .into_iter()
            .map(|a| (a.root_id, a.read_only, a.allow_commands))
            .collect();
        assert_eq!(
            announced,
            [
                ("a".into(), false, false),
                ("b".into(), false, true),
                ("c".into(), true, false)
            ]
        );
        store.add_command_prefix("b", "git status").unwrap();
        assert!(store.add_command_prefix("b", "bash").is_err());
        store
            .update(
                "b",
                GrantChange {
                    read_only: Some(true),
                    ..Default::default()
                },
            )
            .unwrap();
        assert!(!store.get("b").unwrap().allow_commands);
        assert_eq!(
            store.get("b").unwrap().command_prefixes,
            ["npm test", "git status"]
        );
        store.remove_command_prefix("b", "npm test").unwrap();
        assert_eq!(store.get("b").unwrap().command_prefixes, ["git status"]);
        fs::remove_dir_all(dir).unwrap();
    }

    #[test]
    fn adding_folders() {
        let dir = temp();
        let mut store = GrantStore::open(dir.join("folders.json")).unwrap();
        let mut changes = store.subscribe();
        let project = dir.join("project");
        fs::create_dir_all(&project).unwrap();
        let first = store.add(&project).unwrap();
        assert_eq!(first.label, "project");
        assert!(changes.has_changed().unwrap());
        changes.mark_unchanged();
        assert_eq!(store.add(&project).unwrap().root_id, first.root_id);
        let other = dir.join("other").join("project");
        fs::create_dir_all(&other).unwrap();
        assert_eq!(store.add(&other).unwrap().label, "project (2)");
        fs::write(dir.join("file.txt"), "x").unwrap();
        assert!(store.add(&dir.join("file.txt")).is_err());
        assert!(store.add(Path::new("/")).is_err());
        fs::create_dir_all(dir.join(".ssh")).unwrap();
        assert!(store.add(&dir.join(".ssh")).unwrap_err().0.contains(".ssh"));
        let reopened = GrantStore::open(dir.join("folders.json")).unwrap();
        assert_eq!(reopened.list().len(), 2);
        fs::remove_dir_all(dir).unwrap();
    }

    #[test]
    fn each_account_has_its_own_folders() {
        let dir = temp();
        let shared = dir.join("project");
        fs::create_dir_all(&shared).unwrap();
        let mut store = GrantStore::signed_out();
        assert!(store.add(&shared).is_err());

        store.switch_to(Some(dir.join("a.json"))).unwrap();
        store.add(&shared).unwrap();
        assert_eq!(store.list().len(), 1);

        store.switch_to(Some(dir.join("b.json"))).unwrap();
        assert!(store.list().is_empty());

        store.switch_to(None).unwrap();
        assert!(store.list().is_empty());

        store.switch_to(Some(dir.join("a.json"))).unwrap();
        assert_eq!(store.list().len(), 1);
    }
}
