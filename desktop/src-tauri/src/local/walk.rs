//! Walks a shared folder for glob and grep, honouring .gitignore files and the deny list.

use std::fs;
use std::path::{Path, PathBuf};
use std::sync::Arc;

use ignore::gitignore::{Gitignore, GitignoreBuilder};

use super::paths::{Grant, denied_reason, parts_below, realpath};

const ALWAYS_SKIPPED_DIRS: &[&str] = &["node_modules", ".git"];

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct WalkedFile {
    pub abs: PathBuf,
    /// Below the root, with "/" separators.
    pub rel: String,
}

fn read_ignore(dir: &Path) -> Option<Arc<Gitignore>> {
    let file = dir.join(".gitignore");
    if !file.is_file() {
        return None;
    }
    let mut builder = GitignoreBuilder::new(dir);
    // A bad line is skipped; the rest of the file still applies.
    let _ = builder.add(&file);
    builder.build().ok().map(Arc::new)
}

fn ignored(rules: &[Arc<Gitignore>], abs: &Path, is_dir: bool) -> bool {
    rules
        .iter()
        .any(|rules| rules.matched(abs, is_dir).is_ignore())
}

struct Dir {
    abs: PathBuf,
    rel: String,
    rules: Vec<Arc<Gitignore>>,
}

/// Yields the files below `start` in a stable order. Follows .gitignore files from the root down
/// and skips node_modules, .git and anything on the deny list. Symlinked files are included when
/// they point inside the root; symlinked folders are not entered.
pub struct Walker<'a> {
    grant: &'a Grant,
    root: PathBuf,
    stack: Vec<Dir>,
    pending: std::vec::IntoIter<WalkedFile>,
    seen: usize,
    max_files: usize,
    /// Set when the walk stopped at `max_files` before seeing everything.
    pub truncated: bool,
}

impl<'a> Walker<'a> {
    pub fn new(grant: &'a Grant, root: &Path, start: &Path, max_files: usize) -> Walker<'a> {
        let start_parts = parts_below(root, start).unwrap_or_default();
        // Rules from the root down to start apply too.
        let mut inherited = Vec::new();
        let mut dir = root.to_path_buf();
        for part in &start_parts {
            if let Some(rules) = read_ignore(&dir) {
                inherited.push(rules);
            }
            dir.push(part);
        }
        Walker {
            grant,
            root: root.to_path_buf(),
            stack: vec![Dir {
                abs: start.to_path_buf(),
                rel: start_parts.join("/"),
                rules: inherited,
            }],
            pending: Vec::new().into_iter(),
            seen: 0,
            max_files,
            truncated: false,
        }
    }

    fn expand(&mut self, dir: Dir) -> Vec<WalkedFile> {
        let mut rules = dir.rules;
        if let Some(own) = read_ignore(&dir.abs) {
            rules.push(own);
        }
        let Ok(entries) = fs::read_dir(&dir.abs) else {
            return Vec::new();
        };
        let mut entries: Vec<_> = entries.filter_map(Result::ok).collect();
        entries.sort_by_key(|entry| entry.file_name());
        let mut files = Vec::new();
        let mut subdirs = Vec::new();
        for entry in entries {
            let name = entry.file_name().to_string_lossy().into_owned();
            let rel = if dir.rel.is_empty() {
                name.clone()
            } else {
                format!("{}/{name}", dir.rel)
            };
            let abs = entry.path();
            let parts: Vec<&str> = rel.split('/').collect();
            if denied_reason(&parts, self.grant.allow_env_files).is_some() {
                continue;
            }
            let Ok(kind) = entry.file_type() else {
                continue;
            };
            if kind.is_dir() {
                if ALWAYS_SKIPPED_DIRS.contains(&name.as_str()) || ignored(&rules, &abs, true) {
                    continue;
                }
                subdirs.push(Dir {
                    abs,
                    rel,
                    rules: rules.clone(),
                });
                continue;
            }
            if ignored(&rules, &abs, false) {
                continue;
            }
            if kind.is_symlink() {
                let Ok(real) = realpath(&abs) else { continue };
                let Some(below) = parts_below(&self.root, &real) else {
                    continue;
                };
                if !real.is_file() || denied_reason(&below, self.grant.allow_env_files).is_some() {
                    continue;
                }
            } else if !kind.is_file() {
                continue;
            }
            files.push(WalkedFile { abs, rel });
        }
        // Reversed so the stack visits folders in name order.
        self.stack.extend(subdirs.into_iter().rev());
        files
    }
}

impl Iterator for Walker<'_> {
    type Item = WalkedFile;

    fn next(&mut self) -> Option<WalkedFile> {
        if self.truncated {
            return None;
        }
        loop {
            if let Some(file) = self.pending.next() {
                self.seen += 1;
                if self.seen > self.max_files {
                    self.truncated = true;
                    return None;
                }
                return Some(file);
            }
            let dir = self.stack.pop()?;
            self.pending = self.expand(dir).into_iter();
        }
    }
}
