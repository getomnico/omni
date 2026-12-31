//! The file tools: list, glob, grep, read, edit and write inside a shared folder. These block on
//! disk, so callers run them on a blocking thread.

use std::fs::{self, File, OpenOptions};
use std::io::{self, Write};
use std::path::Path;

use globset::{GlobBuilder, GlobMatcher};
use rand::RngCore;
use regex::RegexBuilder;

use super::paths::{
    Grant, ToolError, ToolOrIo, denied_reason, resolve_existing, resolve_for_write,
};
use super::protocol::{ToolCall, ToolRequest, ToolResult, cap_content};
use super::walk::Walker;

pub const MAX_FILE_BYTES: u64 = 10 * 1024 * 1024;
pub const MAX_LIST_ENTRIES: usize = 1000;
pub const MAX_GLOB_RESULTS: usize = 500;
pub const MAX_GREP_MATCHES: usize = 200;
/// How many files a glob or grep looks at before giving up, so a huge folder can't stall the app.
pub const MAX_WALKED_FILES: usize = 50_000;
const MAX_LINE_CHARS: usize = 2000;
const MAX_GREP_LINE_CHARS: usize = 300;
const BINARY_SNIFF_BYTES: usize = 8000;

/// Looks up a grant by id. Asked again before a write lands, so a folder removed meanwhile is caught.
pub trait GrantLookup {
    fn grant(&self, root_id: &str) -> Option<Grant>;
}

impl<F: Fn(&str) -> Option<Grant>> GrantLookup for F {
    fn grant(&self, root_id: &str) -> Option<Grant> {
        self(root_id)
    }
}

pub fn lookup(grants: &dyn GrantLookup, root_id: &str) -> Result<Grant, ToolError> {
    grants
        .grant(root_id)
        .ok_or_else(|| ToolError::new("That folder is no longer shared from this device"))
}

type Outcome = Result<String, ToolOrIo>;

fn refuse<T>(message: impl Into<String>) -> Result<T, ToolOrIo> {
    Err(ToolOrIo::Tool(ToolError(message.into())))
}

fn is_binary(bytes: &[u8]) -> bool {
    bytes[..bytes.len().min(BINARY_SNIFF_BYTES)].contains(&0)
}

pub fn format_size(bytes: u64) -> String {
    if bytes < 1024 {
        format!("{bytes} B")
    } else if bytes < 1024 * 1024 {
        format!("{:.1} KB", bytes as f64 / 1024.0)
    } else {
        format!("{:.1} MB", bytes as f64 / (1024.0 * 1024.0))
    }
}

fn clip(line: &str, max: usize) -> String {
    match line.char_indices().nth(max) {
        Some((at, _)) => format!("{}… [line cut]", &line[..at]),
        None => line.to_owned(),
    }
}

fn join_rel(base: &str, name: &str) -> String {
    if base == "." {
        name.to_owned()
    } else {
        format!("{base}/{name}")
    }
}

fn lines_of(text: &str) -> Vec<&str> {
    text.split('\n')
        .map(|line| line.strip_suffix('\r').unwrap_or(line))
        .collect()
}

fn list_dir(grant: &Grant, raw: &str) -> Outcome {
    let resolved = resolve_existing(grant, raw)?;
    if !fs::metadata(&resolved.abs)?.is_dir() {
        return refuse(format!("{} is a file, not a folder", resolved.display));
    }
    let mut entries: Vec<_> = fs::read_dir(&resolved.abs)?
        .filter_map(Result::ok)
        .collect();
    entries.sort_by_key(|entry| entry.file_name());
    let mut lines = Vec::new();
    let mut hidden = 0;
    for entry in &entries {
        let name = entry.file_name().to_string_lossy().into_owned();
        let rel = join_rel(&resolved.display, &name);
        let parts: Vec<&str> = rel.split('/').collect();
        if denied_reason(&parts, grant.allow_env_files).is_some() {
            hidden += 1;
            continue;
        }
        if lines.len() >= MAX_LIST_ENTRIES {
            break;
        }
        let Ok(kind) = entry.file_type() else {
            continue;
        };
        if kind.is_dir() {
            lines.push(format!("{name}/"));
        } else if kind.is_symlink() {
            lines.push(format!("{name} (link)"));
        } else if kind.is_file() {
            let size = entry.metadata().map(|m| m.len()).unwrap_or(0);
            lines.push(format!("{name}  {}", format_size(size)));
        }
    }
    let shown = lines.len();
    let visible = entries.len() - hidden;
    if visible > shown {
        lines.push(format!("[Showing {shown} of {visible} entries.]"));
    }
    if hidden > 0 {
        lines.push(format!(
            "[{hidden} entries aren't shared and are left out.]"
        ));
    }
    if lines.is_empty() {
        return Ok(format!("{} is empty.", resolved.display));
    }
    Ok(lines.join("\n"))
}

/// Patterns without a "/" match file names anywhere, like "*.ts".
struct PathGlob {
    matcher: GlobMatcher,
    basename: bool,
}

impl PathGlob {
    fn new(pattern: &str) -> Result<PathGlob, ToolError> {
        let glob = GlobBuilder::new(pattern)
            .literal_separator(true)
            .build()
            .map_err(|err| ToolError(format!("Invalid pattern: {err}")))?;
        Ok(PathGlob {
            matcher: glob.compile_matcher(),
            basename: !pattern.contains('/'),
        })
    }

    fn matches(&self, rel: &str) -> bool {
        let subject = if self.basename {
            rel.rsplit('/').next().unwrap_or(rel)
        } else {
            rel
        };
        self.matcher.is_match(subject)
    }
}

fn start_dir(grant: &Grant, raw: &str) -> Result<super::paths::Resolved, ToolOrIo> {
    let resolved = resolve_existing(grant, raw)?;
    if !fs::metadata(&resolved.abs)?.is_dir() {
        return refuse(format!("{} is a file, not a folder", resolved.display));
    }
    Ok(resolved)
}

fn below_start<'r>(display: &str, rel: &'r str) -> &'r str {
    if display == "." {
        rel
    } else {
        &rel[display.len() + 1..]
    }
}

fn walk_note(truncated: bool) -> Option<String> {
    truncated.then(|| {
        format!("[Stopped after looking at {MAX_WALKED_FILES} files. Narrow the search with path.]")
    })
}

fn glob(grant: &Grant, pattern: &str, raw: &str) -> Outcome {
    let matcher = PathGlob::new(pattern)?;
    let start = start_dir(grant, raw)?;
    let mut walker = Walker::new(grant, &start.root, &start.abs, MAX_WALKED_FILES);
    let mut found = Vec::new();
    let mut more = false;
    for file in walker.by_ref() {
        if !matcher.matches(below_start(&start.display, &file.rel)) {
            continue;
        }
        if found.len() >= MAX_GLOB_RESULTS {
            more = true;
            break;
        }
        found.push(file.rel);
    }
    let note = walk_note(walker.truncated);
    if found.is_empty() {
        return Ok(format!(
            "No files match {pattern}.{}",
            note.unwrap_or_default()
        ));
    }
    if more {
        found.push(format!(
            "[First {MAX_GLOB_RESULTS} matches. Use a narrower pattern or path.]"
        ));
    }
    found.extend(note);
    Ok(found.join("\n"))
}

fn grep(
    grant: &Grant,
    pattern: &str,
    raw: &str,
    file_glob: Option<&str>,
    case_insensitive: bool,
) -> Outcome {
    let regex = RegexBuilder::new(pattern)
        .case_insensitive(case_insensitive)
        .size_limit(1 << 22)
        .build()
        .map_err(|err| ToolError(format!("Invalid pattern: {err}")))?;
    let filter = file_glob.map(PathGlob::new).transpose()?;
    let start = start_dir(grant, raw)?;
    let mut walker = Walker::new(grant, &start.root, &start.abs, MAX_WALKED_FILES);
    let mut out = Vec::new();
    let mut more = false;
    let mut skipped_large = 0;
    'walk: for file in walker.by_ref() {
        if let Some(filter) = &filter
            && !filter.matches(below_start(&start.display, &file.rel))
        {
            continue;
        }
        let Ok(meta) = fs::metadata(&file.abs) else {
            continue;
        };
        if meta.len() > MAX_FILE_BYTES {
            skipped_large += 1;
            continue;
        }
        let Ok(bytes) = fs::read(&file.abs) else {
            continue;
        };
        if is_binary(&bytes) {
            continue;
        }
        let text = String::from_utf8_lossy(&bytes);
        for (i, line) in lines_of(&text).into_iter().enumerate() {
            if !regex.is_match(line) {
                continue;
            }
            if out.len() >= MAX_GREP_MATCHES {
                more = true;
                break 'walk;
            }
            out.push(format!(
                "{}:{}: {}",
                file.rel,
                i + 1,
                clip(line, MAX_GREP_LINE_CHARS)
            ));
        }
    }
    let mut notes = Vec::new();
    if more {
        notes.push(format!(
            "[First {MAX_GREP_MATCHES} matching lines. Narrow the search with path or glob.]"
        ));
    }
    if skipped_large > 0 {
        notes.push(format!("[Skipped {skipped_large} files over 10 MB.]"));
    }
    notes.extend(walk_note(walker.truncated));
    if out.is_empty() {
        out.push("No matches.".into());
    }
    out.extend(notes);
    Ok(out.join("\n"))
}

enum TextFile {
    Text(String),
    Binary(u64),
}

fn read_text_file(abs: &Path, display: &str) -> Result<TextFile, ToolOrIo> {
    let meta = fs::metadata(abs)?;
    if meta.is_dir() {
        return refuse(format!("{display} is a folder. Use local_list_dir."));
    }
    if meta.len() > MAX_FILE_BYTES {
        return refuse(format!(
            "{display} is {}, over the 10 MB limit",
            format_size(meta.len())
        ));
    }
    let bytes = fs::read(abs)?;
    if is_binary(&bytes) {
        return Ok(TextFile::Binary(bytes.len() as u64));
    }
    Ok(TextFile::Text(String::from_utf8_lossy(&bytes).into_owned()))
}

fn read_file(grant: &Grant, raw: &str, offset: u64, limit: u64) -> Outcome {
    let resolved = resolve_existing(grant, raw)?;
    let display = &resolved.display;
    let text = match read_text_file(&resolved.abs, display)? {
        TextFile::Binary(size) => {
            return Ok(format!(
                "{display} is a binary file ({}). Its contents aren't shown.",
                format_size(size)
            ));
        }
        TextFile::Text(text) => text,
    };
    if text.is_empty() {
        return Ok(format!("{display} is empty."));
    }
    let mut lines = lines_of(&text);
    if text.ends_with('\n') {
        lines.pop();
    }
    let total = lines.len() as u64;
    if offset > total {
        return Ok(format!(
            "{display} has {total} lines; offset {offset} is past the end."
        ));
    }
    let last = total.min(offset.saturating_add(limit) - 1);
    let mut out: Vec<String> = (offset..=last)
        .map(|n| format!("{n}\t{}", clip(lines[(n - 1) as usize], MAX_LINE_CHARS)))
        .collect();
    if offset > 1 || last < total {
        out.push(format!(
            "[Lines {offset} to {last} of {total}. Use offset to read more.]"
        ));
    }
    Ok(out.join("\n"))
}

#[cfg(unix)]
fn mode_of(meta: &fs::Metadata) -> Option<u32> {
    use std::os::unix::fs::PermissionsExt;
    Some(meta.permissions().mode() & 0o7777)
}

#[cfg(not(unix))]
fn mode_of(_meta: &fs::Metadata) -> Option<u32> {
    None
}

#[cfg(unix)]
fn create_new(path: &Path, mode: Option<u32>) -> io::Result<File> {
    use std::os::unix::fs::{OpenOptionsExt, PermissionsExt};
    let file = OpenOptions::new()
        .write(true)
        .create_new(true)
        .mode(0o600)
        .open(path)?;
    // The umask applies at creation, so set the final mode explicitly.
    file.set_permissions(fs::Permissions::from_mode(mode.unwrap_or(0o644)))?;
    Ok(file)
}

#[cfg(not(unix))]
fn create_new(path: &Path, _mode: Option<u32>) -> io::Result<File> {
    OpenOptions::new().write(true).create_new(true).open(path)
}

/// Writes through a temporary file in the same folder and renames it over the target.
pub fn write_atomic(abs: &Path, content: &[u8], mode: Option<u32>) -> io::Result<()> {
    let dir = abs
        .parent()
        .ok_or_else(|| io::Error::other("no parent folder"))?;
    let name = abs
        .file_name()
        .ok_or_else(|| io::Error::other("no file name"))?
        .to_string_lossy();
    let mut suffix = [0u8; 6];
    rand::rng().fill_bytes(&mut suffix);
    let suffix: String = suffix.iter().map(|b| format!("{b:02x}")).collect();
    let tmp = dir.join(format!(".{name}.omni-{suffix}.tmp"));
    let result = (|| {
        let mut file = create_new(&tmp, mode)?;
        file.write_all(content)?;
        file.sync_all()?;
        drop(file);
        fs::rename(&tmp, abs)
    })();
    if result.is_err() {
        let _ = fs::remove_file(&tmp);
    }
    result
}

fn edit_file(
    grant: &Grant,
    raw: &str,
    old_text: &str,
    new_text: &str,
    recheck: &dyn Fn() -> Result<(), ToolError>,
) -> Outcome {
    if old_text.is_empty() {
        return refuse("old_text is empty. Use local_write_file to create a file.");
    }
    if old_text == new_text {
        return refuse("old_text and new_text are the same");
    }
    let resolved = resolve_existing(grant, raw)?;
    let display = &resolved.display;
    let TextFile::Text(text) = read_text_file(&resolved.abs, display)? else {
        return refuse(format!("{display} is a binary file and can't be edited"));
    };
    let count = text.matches(old_text).count();
    if count == 0 {
        return refuse(format!("old_text wasn't found in {display}"));
    }
    if count > 1 {
        return refuse(format!(
            "old_text occurs {count} times in {display}. Include more surrounding text so it occurs once."
        ));
    }
    let next = text.replacen(old_text, new_text, 1);
    let mode = mode_of(&fs::metadata(&resolved.abs)?);
    recheck()?;
    write_atomic(&resolved.abs, next.as_bytes(), mode)?;
    Ok(format!("Edited {display}."))
}

fn write_file(
    grant: &Grant,
    raw: &str,
    content: &str,
    recheck: &dyn Fn() -> Result<(), ToolError>,
) -> Outcome {
    if content.len() as u64 > MAX_FILE_BYTES {
        return refuse("content is over the 10 MB limit");
    }
    let (target, exists) = resolve_for_write(grant, raw)?;
    let mut mode = None;
    if exists {
        let meta = fs::metadata(&target.abs)?;
        if meta.is_dir() {
            return refuse(format!("{} is a folder", target.display));
        }
        mode = mode_of(&meta);
    }
    recheck()?;
    if let Some(parent) = target.abs.parent() {
        fs::create_dir_all(parent)?;
    }
    write_atomic(&target.abs, content.as_bytes(), mode)?;
    let verb = if exists { "Replaced" } else { "Created" };
    Ok(format!(
        "{verb} {} ({}).",
        target.display,
        format_size(content.len() as u64)
    ))
}

fn run(request: &ToolRequest, grants: &dyn GrantLookup, edit_approved: bool) -> Outcome {
    let grant = lookup(grants, &request.root_id)?;
    let recheck = || lookup(grants, &request.root_id).map(|_| ());
    if request.call.is_write() {
        if grant.read_only {
            return refuse(format!(
                "{} is shared read-only on this device",
                grant.label
            ));
        }
        if !edit_approved {
            return refuse("The user didn't approve this change");
        }
    }
    match &request.call {
        ToolCall::ListDir { path } => list_dir(&grant, path),
        ToolCall::Glob { pattern, path } => glob(&grant, pattern, path),
        ToolCall::Grep {
            pattern,
            path,
            glob,
            case_insensitive,
        } => grep(&grant, pattern, path, glob.as_deref(), *case_insensitive),
        ToolCall::ReadFile {
            path,
            offset,
            limit,
        } => read_file(&grant, path, *offset, *limit),
        ToolCall::EditFile {
            path,
            old_text,
            new_text,
        } => edit_file(&grant, path, old_text, new_text, &recheck),
        ToolCall::WriteFile { path, content } => write_file(&grant, path, content, &recheck),
        ToolCall::RunCommand { .. } => refuse("Commands don't run as file tools"),
    }
}

fn system_error(err: &io::Error) -> String {
    match err.kind() {
        io::ErrorKind::PermissionDenied => "This device doesn't allow access to that path".into(),
        io::ErrorKind::StorageFull => "The disk is full".into(),
        kind => format!("The file operation failed ({kind})"),
    }
}

/// Runs a file tool request. A change to a file runs only with `edit_approved`, which the caller
/// sets after the user approved it in the app. Refusals and failures come back as an error result,
/// never as a panic.
pub fn execute(request: &ToolRequest, grants: &dyn GrantLookup, edit_approved: bool) -> ToolResult {
    let outcome = run(request, grants, edit_approved).and_then(|content| {
        // The folder may have been removed while the tool ran; don't send what it read.
        lookup(grants, &request.root_id)?;
        Ok(cap_content(content))
    });
    match outcome {
        Ok(content) => ToolResult::success(&request.id, content, None),
        Err(ToolOrIo::Tool(ToolError(message))) => ToolResult::failure(&request.id, message, None),
        Err(ToolOrIo::Io(err)) => ToolResult::failure(&request.id, system_error(&err), None),
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::local::paths::realpath;
    use crate::local::protocol::{RESULT_CAP_BYTES, parse_tool_request};
    use serde_json::{Value, json};
    use std::cell::Cell;
    use std::collections::HashMap;
    use std::path::PathBuf;
    use std::sync::Mutex;
    use std::time::Instant;

    struct Fixture {
        base: PathBuf,
        root: PathBuf,
        grant: Grant,
        grants: Mutex<HashMap<String, Grant>>,
        n: Cell<u32>,
    }

    impl Drop for Fixture {
        fn drop(&mut self) {
            let _ = fs::remove_dir_all(&self.base);
        }
    }

    impl Fixture {
        fn run(&self, tool: &str, input: Value, edit_approved: bool) -> ToolResult {
            self.n.set(self.n.get() + 1);
            let request = parse_tool_request(&json!({
                "id": format!("req-{}", self.n.get()), "chat_id": "chat", "root_id": self.grant.root_id,
                "tool": tool, "input": input,
            }))
            .unwrap();
            execute(
                &request,
                &|id: &str| self.grants.lock().unwrap().get(id).cloned(),
                edit_approved,
            )
        }
    }

    fn fixture() -> Fixture {
        let base = realpath(&std::env::temp_dir())
            .unwrap()
            .join(format!("omni-tools-{}", uuid::Uuid::new_v4()));
        let root = base.join("project");
        let files = [
            (".gitignore", "dist/\n*.log\n"),
            ("README.md", "# Project\nSee src.\n"),
            (
                "src/main.ts",
                "export function main() {\n    return 42;\n}\n",
            ),
            (
                "src/util.ts",
                "export const answer = 42;\nexport const name = \"util\";\n",
            ),
            ("src/nested/.gitignore", "generated.ts\n"),
            ("src/nested/generated.ts", "const answer = 42;\n"),
            ("src/nested/deep.ts", "export const deep = true;\n"),
            ("dist/bundle.js", "const answer = 42;\n"),
            ("debug.log", "answer 42\n"),
            ("node_modules/lib/index.js", "const answer = 42;\n"),
            (".git/config", "answer = 42\n"),
            (".env", "SECRET=42\n"),
            (".ssh/id_rsa", "answer 42\n"),
        ];
        for (rel, content) in files {
            let path = root.join(rel);
            fs::create_dir_all(path.parent().unwrap()).unwrap();
            fs::write(path, content).unwrap();
        }
        fs::write(
            root.join("image.png"),
            [0x89, 0x50, 0x4e, 0x47, 0, 0, 0, 0x0d, 42],
        )
        .unwrap();
        let grant = Grant {
            root_id: "root-1".into(),
            path: root.clone(),
            label: "project".into(),
            read_only: false,
            allow_env_files: false,
            allow_commands: false,
            command_prefixes: vec![],
        };
        let grants = Mutex::new(HashMap::from([(grant.root_id.clone(), grant.clone())]));
        Fixture {
            base,
            root,
            grant,
            grants,
            n: Cell::new(0),
        }
    }

    fn lines(result: &ToolResult) -> Vec<String> {
        assert!(result.ok, "{:?}", result.error);
        result
            .content
            .as_deref()
            .unwrap()
            .split('\n')
            .map(str::to_owned)
            .collect()
    }

    fn error(result: &ToolResult) -> &str {
        assert!(!result.ok);
        result.error.as_deref().unwrap()
    }

    #[test]
    fn list_dir_lists_entries_and_hides_denied_ones() {
        let f = fixture();
        let out = lines(&f.run("local_list_dir", json!({}), false));
        assert!(out.contains(&"src/".to_owned()));
        assert!(out.iter().any(|l| l.starts_with("README.md  ")));
        assert!(
            !out.iter()
                .any(|l| l.starts_with(".ssh") || l.starts_with(".env"))
        );
        assert!(out.iter().any(|l| l.contains("2 entries aren't shared")));
        let sub = lines(&f.run("local_list_dir", json!({ "path": "src/nested" }), false));
        let names: Vec<&str> = sub.iter().map(|l| l.split(' ').next().unwrap()).collect();
        assert_eq!(names, [".gitignore", "deep.ts", "generated.ts"]);
        assert!(
            error(&f.run("local_list_dir", json!({ "path": "README.md" }), false))
                .contains("not a folder")
        );
    }

    #[test]
    fn glob_respects_gitignore_and_skips_node_modules_git_and_denied_files() {
        let f = fixture();
        assert_eq!(
            lines(&f.run("local_glob", json!({ "pattern": "**/*" }), false)),
            [
                ".gitignore",
                "README.md",
                "image.png",
                "src/main.ts",
                "src/util.ts",
                "src/nested/.gitignore",
                "src/nested/deep.ts"
            ]
        );
        assert_eq!(
            lines(&f.run("local_glob", json!({ "pattern": "*.ts" }), false)),
            ["src/main.ts", "src/util.ts", "src/nested/deep.ts"]
        );
        assert_eq!(
            lines(&f.run(
                "local_glob",
                json!({ "pattern": "*.ts", "path": "src/nested" }),
                false
            )),
            ["src/nested/deep.ts"]
        );
        assert!(
            lines(&f.run("local_glob", json!({ "pattern": "*.rs" }), false))[0]
                .contains("No files match")
        );
    }

    #[test]
    fn grep_finds_lines_skips_ignored_and_binary_files_and_handles_hostile_patterns() {
        let f = fixture();
        assert_eq!(
            lines(&f.run("local_grep", json!({ "pattern": "42" }), false)),
            [
                "src/main.ts:2:     return 42;",
                "src/util.ts:1: export const answer = 42;"
            ]
        );
        assert_eq!(
            lines(&f.run(
                "local_grep",
                json!({ "pattern": "EXPORT", "case_insensitive": true, "glob": "src/nested/*" }),
                false
            )),
            ["src/nested/deep.ts:1: export const deep = true;"]
        );
        fs::write(f.root.join("src").join("aaa.txt"), "a".repeat(5000)).unwrap();
        let started = Instant::now();
        assert!(
            f.run("local_grep", json!({ "pattern": "(a+)+b" }), false)
                .ok
        );
        assert!(started.elapsed().as_secs() < 5);
        assert!(
            error(&f.run("local_grep", json!({ "pattern": "(" }), false))
                .contains("Invalid pattern")
        );
    }

    #[test]
    fn read_file_numbers_lines_pages_and_refuses_big_files() {
        let f = fixture();
        assert_eq!(
            lines(&f.run("local_read_file", json!({ "path": "src/main.ts" }), false)),
            ["1\texport function main() {", "2\t    return 42;", "3\t}"]
        );
        assert_eq!(
            lines(&f.run(
                "local_read_file",
                json!({ "path": "src/main.ts", "offset": 2, "limit": 1 }),
                false
            )),
            [
                "2\t    return 42;",
                "[Lines 2 to 2 of 3. Use offset to read more.]"
            ]
        );
        assert!(
            lines(&f.run("local_read_file", json!({ "path": "image.png" }), false))[0]
                .contains("binary file")
        );
        assert!(
            error(&f.run("local_read_file", json!({ "path": "src" }), false))
                .contains("is a folder")
        );
        let escape = f.run(
            "local_read_file",
            json!({ "path": "../project/.ssh/id_rsa" }),
            false,
        );
        assert!(error(&escape).contains("outside") || error(&escape).contains("never shared"));
        assert!(
            error(&f.run("local_read_file", json!({ "path": ".env" }), false)).contains(".env")
        );
        fs::write(
            f.root.join("big.txt"),
            vec![b'a'; MAX_FILE_BYTES as usize + 1],
        )
        .unwrap();
        assert!(
            error(&f.run("local_read_file", json!({ "path": "big.txt" }), false)).contains("10 MB")
        );
    }

    #[test]
    fn edit_file_replaces_text_that_occurs_exactly_once() {
        let f = fixture();
        let file = f.root.join("src").join("util.ts");
        let after = "export const answer = 42;\nexport const name = \"tools\";\n";
        let ok = f.run(
            "local_edit_file",
            json!({ "path": "src/util.ts", "old_text": "\"util\"", "new_text": "\"tools\"" }),
            true,
        );
        assert!(ok.ok, "{:?}", ok.error);
        assert_eq!(fs::read_to_string(&file).unwrap(), after);
        let missing = f.run(
            "local_edit_file",
            json!({ "path": "src/util.ts", "old_text": "nope", "new_text": "x" }),
            true,
        );
        assert!(error(&missing).contains("wasn't found"));
        let twice = f.run(
            "local_edit_file",
            json!({ "path": "src/util.ts", "old_text": "export", "new_text": "x" }),
            true,
        );
        assert!(error(&twice).contains("occurs 2 times"));
        assert_eq!(fs::read_to_string(&file).unwrap(), after);
        let leftovers: Vec<_> = fs::read_dir(f.root.join("src"))
            .unwrap()
            .filter_map(|e| e.ok())
            .filter(|e| e.file_name().to_string_lossy().contains("omni-"))
            .collect();
        assert!(leftovers.is_empty());
    }

    #[test]
    fn edits_need_the_users_approval_and_a_root_that_is_not_read_only() {
        let f = fixture();
        let no_approval = f.run(
            "local_edit_file",
            json!({ "path": "src/util.ts", "old_text": "42", "new_text": "43" }),
            false,
        );
        assert!(error(&no_approval).contains("didn't approve"));
        f.grants
            .lock()
            .unwrap()
            .get_mut("root-1")
            .unwrap()
            .read_only = true;
        let read_only = f.run(
            "local_write_file",
            json!({ "path": "new.txt", "content": "x" }),
            true,
        );
        assert!(error(&read_only).contains("read-only"));
        assert!(!f.root.join("new.txt").exists());
    }

    #[test]
    fn write_file_creates_folders_and_keeps_the_mode_of_a_replaced_file() {
        let f = fixture();
        let created = f.run(
            "local_write_file",
            json!({ "path": "docs/new/notes.md", "content": "hi\n" }),
            true,
        );
        assert!(lines(&created)[0].contains("Created docs/new/notes.md"));
        assert_eq!(
            fs::read_to_string(f.root.join("docs/new/notes.md")).unwrap(),
            "hi\n"
        );
        #[cfg(unix)]
        {
            use std::os::unix::fs::PermissionsExt;
            let script = f.root.join("run.sh");
            fs::write(&script, "echo 1\n").unwrap();
            fs::set_permissions(&script, fs::Permissions::from_mode(0o755)).unwrap();
            let replaced = f.run(
                "local_write_file",
                json!({ "path": "run.sh", "content": "echo 2\n" }),
                true,
            );
            assert!(lines(&replaced)[0].contains("Replaced run.sh"));
            assert_eq!(
                fs::metadata(&script).unwrap().permissions().mode() & 0o777,
                0o755
            );
            let fresh = fs::metadata(f.root.join("docs/new/notes.md"))
                .unwrap()
                .permissions()
                .mode()
                & 0o777;
            assert_eq!(fresh, 0o644);
        }
        assert!(
            error(&f.run(
                "local_write_file",
                json!({ "path": "src", "content": "x" }),
                true
            ))
            .contains("is a folder")
        );
        assert!(
            error(&f.run(
                "local_write_file",
                json!({ "path": "/tmp/x", "content": "x" }),
                true
            ))
            .contains("absolute")
        );
    }

    #[test]
    fn a_folder_removed_mid_request_is_refused() {
        let f = fixture();
        let calls = Cell::new(0);
        let request = parse_tool_request(&json!({
            "id": "x", "chat_id": "c", "root_id": f.grant.root_id, "tool": "local_read_file", "input": { "path": "README.md" }
        }))
        .unwrap();
        let result = execute(
            &request,
            &|_: &str| {
                calls.set(calls.get() + 1);
                (calls.get() == 1).then(|| f.grant.clone())
            },
            false,
        );
        assert_eq!(result.content, None);
        assert!(error(&result).contains("no longer shared"));
        let unknown = parse_tool_request(&json!({ "id": "y", "chat_id": "c", "root_id": "gone", "tool": "local_list_dir", "input": {} })).unwrap();
        assert!(error(&execute(&unknown, &|_: &str| None, false)).contains("no longer shared"));
    }

    #[test]
    fn results_are_capped_on_a_character_boundary() {
        assert_eq!(cap_content("hello".into()), "hello");
        let capped = cap_content("é".repeat(RESULT_CAP_BYTES));
        assert!(capped.len() <= RESULT_CAP_BYTES);
        assert!(capped.contains("Result cut at 256 KB"));
    }
}
