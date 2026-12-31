//! The last 500 local tool calls, kept on the device so the user can see what the workspace asked for.

use std::collections::VecDeque;
use std::fs;
use std::io;
use std::path::{Path, PathBuf};

use serde::{Deserialize, Serialize};
use serde_json::Value;
use tokio::sync::watch;

use super::grants::write_private;
use super::protocol::ToolName;

pub const MAX_LOG_ENTRIES: usize = 500;

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct ToolLogEntry {
    /// RFC 3339 time the call finished.
    pub time: String,
    pub tool: ToolName,
    pub folder: String,
    /// The path, or for a command the command line.
    pub path: String,
    pub ok: bool,
    /// Bytes of content or error sent back.
    pub result_bytes: u64,
    /// For a command, how it was allowed and how it ended.
    pub note: Option<String>,
}

pub struct ToolLog {
    /// None while no one is signed in.
    file: Option<PathBuf>,
    entries: VecDeque<ToolLogEntry>,
    dirty: bool,
    changes: watch::Sender<u64>,
}

impl ToolLog {
    pub fn open(file: PathBuf) -> ToolLog {
        ToolLog {
            entries: read_entries(&file),
            file: Some(file),
            dirty: false,
            changes: watch::Sender::new(0),
        }
    }

    pub fn signed_out() -> ToolLog {
        ToolLog {
            file: None,
            entries: VecDeque::new(),
            dirty: false,
            changes: watch::Sender::new(0),
        }
    }

    /// Saves this account's log, then loads another's, or none when `file` is None.
    pub fn switch_to(&mut self, file: Option<PathBuf>) -> io::Result<()> {
        let saved = self.flush();
        self.entries = file.as_deref().map(read_entries).unwrap_or_default();
        self.file = file;
        self.dirty = false;
        self.changes.send_modify(|n| *n += 1);
        saved
    }

    pub fn subscribe(&self) -> watch::Receiver<u64> {
        self.changes.subscribe()
    }

    pub fn add(&mut self, entry: ToolLogEntry) {
        self.entries.push_back(entry);
        while self.entries.len() > MAX_LOG_ENTRIES {
            self.entries.pop_front();
        }
        self.dirty = true;
        self.changes.send_modify(|n| *n += 1);
    }

    /// Newest first.
    pub fn list(&self) -> Vec<ToolLogEntry> {
        self.entries.iter().rev().cloned().collect()
    }

    /// Saves if anything was added since the last save. Called on a timer and on quit.
    pub fn flush(&mut self) -> io::Result<()> {
        if !self.dirty {
            return Ok(());
        }
        let Some(file) = &self.file else {
            return Ok(());
        };
        let content = serde_json::to_vec(&self.entries).map_err(io::Error::other)?;
        write_private(file, &content)?;
        self.dirty = false;
        Ok(())
    }
}

// A log that can't be read starts over; it is only a record for the user.
fn read_entries(file: &Path) -> VecDeque<ToolLogEntry> {
    let entries: Vec<ToolLogEntry> = fs::read(file)
        .ok()
        .and_then(|raw| serde_json::from_slice::<Vec<Value>>(&raw).ok())
        .unwrap_or_default()
        .into_iter()
        .filter_map(|entry| serde_json::from_value(entry).ok())
        .collect();
    let skip = entries.len().saturating_sub(MAX_LOG_ENTRIES);
    entries.into_iter().skip(skip).collect()
}

#[cfg(test)]
mod tests {
    use super::*;

    fn entry(n: usize) -> ToolLogEntry {
        ToolLogEntry {
            time: "2026-12-14T10:00:00Z".into(),
            tool: ToolName::LocalReadFile,
            folder: "project".into(),
            path: format!("file{n}.txt"),
            ok: true,
            result_bytes: 10,
            note: None,
        }
    }

    #[test]
    fn keeps_the_last_entries_and_survives_a_restart() {
        let dir = std::env::temp_dir().join(format!("omni-log-{}", uuid::Uuid::new_v4()));
        fs::create_dir_all(&dir).unwrap();
        let file = dir.join("log.json");
        let mut log = ToolLog::open(file.clone());
        for n in 0..MAX_LOG_ENTRIES + 5 {
            log.add(entry(n));
        }
        assert_eq!(log.list().len(), MAX_LOG_ENTRIES);
        assert_eq!(
            log.list()[0].path,
            format!("file{}.txt", MAX_LOG_ENTRIES + 4)
        );
        log.flush().unwrap();
        let reopened = ToolLog::open(file.clone());
        assert_eq!(reopened.list(), log.list());
        fs::write(&file, r#"[{"tool":"local_nope"}, 3]"#).unwrap();
        assert!(ToolLog::open(file).list().is_empty());
        fs::remove_dir_all(dir).unwrap();
    }
}
