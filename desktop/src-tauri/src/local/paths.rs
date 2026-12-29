//! Shared folders and the checks every path goes through: inside the folder, after following
//! links, and not on the deny list.

use std::io;
use std::path::{Component, Path, PathBuf};

use serde::{Deserialize, Serialize};

/// A folder the user shared from this device. `path` is absolute and was resolved when it was added.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct Grant {
    pub root_id: String,
    pub path: PathBuf,
    pub label: String,
    pub read_only: bool,
    pub allow_env_files: bool,
    /// Whether the assistant may ask to run commands here. Never on a read-only folder.
    pub allow_commands: bool,
    /// Command prefixes the user chose to always allow here, such as "npm test".
    pub command_prefixes: Vec<String>,
}

/// A refusal or failure the model should see. The message is shown as the tool's error.
#[derive(Debug, Clone, PartialEq, Eq, thiserror::Error)]
#[error("{0}")]
pub struct ToolError(pub String);

impl ToolError {
    pub fn new(message: impl Into<String>) -> ToolError {
        ToolError(message.into())
    }
}

// Compared in lower case, since macOS and Windows file names usually ignore case.
const DENIED_NAMES: &[&str] = &[
    ".ssh",
    ".aws",
    ".gnupg",
    ".kube",
    ".azure",
    ".docker",
    ".password-store",
    ".netrc",
    ".git-credentials",
    ".pgpass",
    "keychains",
    ".mozilla",
    "bravesoftware",
    "chromium",
];

// Folders that are only sensitive in context, such as Chrome's profile folder.
const DENIED_SEQUENCES: &[&[&str]] = &[
    &[".config", "gcloud"],
    &["google", "chrome"],
    &["google", "chrome beta"],
    &["google", "chrome canary"],
    &["microsoft", "edge"],
    &["firefox", "profiles"],
    &["mozilla", "firefox"],
    &["library", "safari"],
    &["library", "cookies"],
];

fn is_env_file(name: &str) -> bool {
    name.len() >= 4 && name[..4].eq_ignore_ascii_case(".env")
}

/// Why a path is refused, or None when it isn't. `segments` are the path's parts from the root
/// down; for grants, the whole absolute path.
pub fn denied_reason<S: AsRef<str>>(segments: &[S], allow_env_files: bool) -> Option<String> {
    let lower: Vec<String> = segments.iter().map(|s| s.as_ref().to_lowercase()).collect();
    if let Some(name) = lower
        .iter()
        .find(|name| DENIED_NAMES.contains(&name.as_str()))
    {
        return Some(format!("{name} is never shared"));
    }
    for sequence in DENIED_SEQUENCES {
        if lower
            .windows(sequence.len())
            .any(|window| window.iter().zip(sequence.iter()).all(|(a, b)| a == b))
        {
            return Some(format!("{} is never shared", sequence.join("/")));
        }
    }
    let last = segments.last().map(|s| s.as_ref());
    match last {
        Some(last) if !allow_env_files && is_env_file(last) => Some(format!(
            "{last} files are only shared if you turn that on for this folder"
        )),
        _ => None,
    }
}

/// Splits a path the model sent into parts below the root. "/" and "\" both separate parts, so
/// Windows-style paths work everywhere. Absolute paths and paths that climb above the root are
/// refused.
pub fn split_relative(raw: &str) -> Result<Vec<String>, ToolError> {
    if raw.contains('\0') {
        return Err(ToolError::new("Path contains a null byte"));
    }
    let bytes = raw.as_bytes();
    let drive = bytes.len() >= 2 && bytes[0].is_ascii_alphabetic() && bytes[1] == b':';
    if raw.starts_with('/') || raw.starts_with('\\') || drive {
        return Err(ToolError::new(
            "Use a path relative to the shared folder, not an absolute path",
        ));
    }
    let mut parts: Vec<String> = Vec::new();
    for part in raw.split(['/', '\\']) {
        match part {
            "" | "." => {}
            ".." => {
                if parts.pop().is_none() {
                    return Err(ToolError::new("Path is outside the shared folder"));
                }
            }
            part => parts.push(part.to_owned()),
        }
    }
    Ok(parts)
}

fn normal_parts(path: &Path) -> Vec<String> {
    path.components()
        .filter_map(|c| match c {
            Component::Normal(part) => Some(part.to_string_lossy().into_owned()),
            Component::Prefix(prefix) => Some(prefix.as_os_str().to_string_lossy().into_owned()),
            _ => None,
        })
        .collect()
}

fn same_part(a: &str, b: &str) -> bool {
    if cfg!(windows) {
        a.to_lowercase() == b.to_lowercase()
    } else {
        a == b
    }
}

/// Whether `target` is `root` or below it. Both must already be resolved.
pub fn is_inside(root: &Path, target: &Path) -> bool {
    parts_below(root, target).is_some()
}

/// The parts of `target` below `root`, or None when it isn't below it.
pub fn parts_below(root: &Path, target: &Path) -> Option<Vec<String>> {
    let root = normal_parts(root);
    let target = normal_parts(target);
    if target.len() < root.len() || !root.iter().zip(&target).all(|(a, b)| same_part(a, b)) {
        return None;
    }
    Some(target[root.len()..].to_vec())
}

/// The OS's own resolved path, without Windows' `\\?\` prefix.
pub fn realpath(path: &Path) -> io::Result<PathBuf> {
    dunce::canonicalize(path)
}

fn is_not_found(err: &io::Error) -> bool {
    // NotADirectory is unstable to match on, so compare its raw code on Unix too.
    err.kind() == io::ErrorKind::NotFound || cfg!(unix) && err.raw_os_error() == Some(20)
}

pub fn real_root(grant: &Grant) -> Result<PathBuf, ToolOrIo> {
    realpath(&grant.path).map_err(|err| {
        if is_not_found(&err) {
            ToolOrIo::Tool(ToolError(format!(
                "The folder {} isn't on this computer anymore",
                grant.label
            )))
        } else {
            ToolOrIo::Io(err)
        }
    })
}

/// Either a refusal for the model or an OS error that gets a generic message.
#[derive(Debug, thiserror::Error)]
pub enum ToolOrIo {
    #[error(transparent)]
    Tool(#[from] ToolError),
    #[error(transparent)]
    Io(#[from] io::Error),
}

#[derive(Debug, Clone)]
pub struct Resolved {
    /// The real path on disk, after following links.
    pub abs: PathBuf,
    /// The resolved root.
    pub root: PathBuf,
    /// The path below the root, with "/" separators, as the model should see it.
    pub display: String,
}

pub fn display(parts: &[String]) -> String {
    if parts.is_empty() {
        ".".into()
    } else {
        parts.join("/")
    }
}

fn check_denied(parts: &[String], grant: &Grant, shown: &str) -> Result<(), ToolError> {
    match denied_reason(parts, grant.allow_env_files) {
        Some(reason) => Err(ToolError(format!("Refused {shown}: {reason}"))),
        None => Ok(()),
    }
}

/// Git runs hooks and config from .git, so a file written there could run code the next time an
/// allowed command such as "git status" runs.
fn check_writable(parts: &[String], shown: &str) -> Result<(), ToolError> {
    if parts.iter().any(|part| part.eq_ignore_ascii_case(".git")) {
        return Err(ToolError(format!(
            "Refused {shown}: Omni doesn't change files inside .git"
        )));
    }
    Ok(())
}

fn join(root: &Path, parts: &[String]) -> PathBuf {
    let mut path = root.to_path_buf();
    path.extend(parts);
    path
}

/// Resolves an existing path, following links, and refuses anything that ends up outside the root.
pub fn resolve_existing(grant: &Grant, raw: &str) -> Result<Resolved, ToolOrIo> {
    let root = real_root(grant)?;
    let parts = split_relative(raw)?;
    let shown = display(&parts);
    check_denied(&parts, grant, &shown)?;
    let abs = match realpath(&join(&root, &parts)) {
        Ok(abs) => abs,
        Err(err) if is_not_found(&err) => {
            return Err(ToolError(format!("{shown} doesn't exist")).into());
        }
        Err(err) => return Err(err.into()),
    };
    let Some(below) = parts_below(&root, &abs) else {
        return Err(ToolError(format!(
            "{shown} links to somewhere outside the shared folder"
        ))
        .into());
    };
    check_denied(&below, grant, &shown)?;
    Ok(Resolved {
        abs,
        root,
        display: shown,
    })
}

/// Resolves a path that may not exist yet, for writing. The nearest existing ancestor is resolved
/// and must be inside the root; the missing parts are added below it.
pub fn resolve_for_write(grant: &Grant, raw: &str) -> Result<(Resolved, bool), ToolOrIo> {
    let root = real_root(grant)?;
    let parts = split_relative(raw)?;
    let shown = display(&parts);
    if parts.is_empty() {
        return Err(ToolError::new("Give a file path, not the folder itself").into());
    }
    check_denied(&parts, grant, &shown)?;
    check_writable(&parts, &shown)?;
    for i in (0..=parts.len()).rev() {
        let real = match realpath(&join(&root, &parts[..i])) {
            Ok(real) => real,
            Err(err) if is_not_found(&err) => continue,
            Err(err) => return Err(err.into()),
        };
        if !is_inside(&root, &real) {
            return Err(ToolError(format!(
                "{shown} links to somewhere outside the shared folder"
            ))
            .into());
        }
        let abs = join(&real, &parts[i..]);
        let below = parts_below(&root, &abs).unwrap_or_default();
        check_denied(&below, grant, &shown)?;
        check_writable(&below, &shown)?;
        return Ok((
            Resolved {
                abs,
                root,
                display: shown,
            },
            i == parts.len(),
        ));
    }
    Err(ToolError(format!(
        "The folder {} isn't on this computer anymore",
        grant.label
    ))
    .into())
}

#[cfg(test)]
pub(crate) mod tests {
    use super::*;
    use std::fs;

    pub struct Fixture {
        pub base: PathBuf,
        pub root: PathBuf,
        pub outside: PathBuf,
        pub grant: Grant,
    }

    impl Drop for Fixture {
        fn drop(&mut self) {
            let _ = fs::remove_dir_all(&self.base);
        }
    }

    pub fn fixture() -> Fixture {
        let base = realpath(&std::env::temp_dir())
            .unwrap()
            .join(format!("omni-paths-{}", uuid::Uuid::new_v4()));
        let root = base.join("project");
        let outside = base.join("outside");
        fs::create_dir_all(root.join("src")).unwrap();
        fs::create_dir_all(&outside).unwrap();
        fs::write(root.join("src").join("a.txt"), "hello").unwrap();
        fs::write(outside.join("secret.txt"), "secret").unwrap();
        let grant = Grant {
            root_id: "r1".into(),
            path: root.clone(),
            label: "project".into(),
            read_only: false,
            allow_env_files: false,
            allow_commands: false,
            command_prefixes: vec![],
        };
        Fixture {
            base,
            root,
            outside,
            grant,
        }
    }

    fn tool_error(result: Result<Resolved, ToolOrIo>) -> String {
        match result {
            Err(ToolOrIo::Tool(ToolError(message))) => message,
            other => panic!("expected a refusal, got {other:?}"),
        }
    }

    #[test]
    fn relative_paths_inside_the_root_are_fine() {
        assert!(split_relative(".").unwrap().is_empty());
        assert!(split_relative("").unwrap().is_empty());
        assert_eq!(split_relative("src/./a.txt").unwrap(), ["src", "a.txt"]);
        assert_eq!(
            split_relative("src/../src/a.txt").unwrap(),
            ["src", "a.txt"]
        );
        assert_eq!(
            split_relative("src\\nested\\b.txt").unwrap(),
            ["src", "nested", "b.txt"]
        );
    }

    #[test]
    fn climbing_above_the_root_is_refused() {
        for raw in [
            "..",
            "../outside/secret.txt",
            "src/../../outside",
            "src\\..\\..\\outside",
        ] {
            assert!(split_relative(raw).is_err(), "{raw}");
        }
    }

    #[test]
    fn absolute_paths_are_refused_in_every_style() {
        for raw in [
            "/etc/passwd",
            "\\Windows\\System32",
            "C:\\Users\\me",
            "c:/Users/me",
            "C:relative",
            "\\\\server\\share\\x",
            "//server/share",
            "a\0b",
        ] {
            assert!(split_relative(raw).is_err(), "{raw}");
        }
    }

    #[test]
    fn checks_inside() {
        assert!(is_inside(
            Path::new("/home/me/project"),
            Path::new("/home/me/project")
        ));
        assert!(is_inside(
            Path::new("/home/me/project"),
            Path::new("/home/me/project/src/a")
        ));
        assert!(!is_inside(
            Path::new("/home/me/project"),
            Path::new("/home/me/project-other")
        ));
        assert!(!is_inside(
            Path::new("/home/me/project"),
            Path::new("/home/me")
        ));
    }

    #[test]
    fn deny_list() {
        let reason = |parts: &[&str], env: bool| denied_reason(parts, env);
        assert!(
            reason(&[".ssh", "id_ed25519"], false)
                .unwrap()
                .contains(".ssh")
        );
        assert!(reason(&["home", ".SSH"], true).unwrap().contains(".ssh"));
        assert!(
            reason(&[".aws", "credentials"], true)
                .unwrap()
                .contains(".aws")
        );
        assert!(
            reason(&["Library", "Keychains", "login.keychain-db"], true)
                .unwrap()
                .contains("keychains")
        );
        assert!(
            reason(&["AppData", "Local", "Google", "Chrome", "User Data"], true)
                .unwrap()
                .contains("google/chrome")
        );
        assert!(
            reason(&[".config", "gcloud", "credentials.db"], true)
                .unwrap()
                .contains("gcloud")
        );
        assert!(reason(&["app", ".env"], false).unwrap().contains(".env"));
        assert!(reason(&["app", ".env.local"], false).is_some());
        assert_eq!(reason(&["app", ".env"], true), None);
        assert_eq!(reason(&["src", "environment.ts"], false), None);
        assert_eq!(reason(&["google"], false), None);
    }

    #[test]
    fn resolves_existing_paths() {
        let f = fixture();
        let resolved = resolve_existing(&f.grant, "src/a.txt").unwrap();
        assert_eq!(resolved.display, "src/a.txt");
        assert_eq!(resolved.abs, f.root.join("src").join("a.txt"));
        assert!(tool_error(resolve_existing(&f.grant, "missing.txt")).contains("doesn't exist"));
        assert!(
            tool_error(resolve_existing(&f.grant, "../outside/secret.txt")).contains("outside")
        );
    }

    #[cfg(unix)]
    #[test]
    fn links_out_of_the_root_are_refused() {
        let f = fixture();
        std::os::unix::fs::symlink(&f.outside, f.root.join("escape")).unwrap();
        std::os::unix::fs::symlink(f.outside.join("secret.txt"), f.root.join("secret-link"))
            .unwrap();
        assert!(
            tool_error(resolve_existing(&f.grant, "escape/secret.txt"))
                .contains("outside the shared folder")
        );
        assert!(
            tool_error(resolve_existing(&f.grant, "secret-link"))
                .contains("outside the shared folder")
        );
        match resolve_for_write(&f.grant, "escape/new.txt") {
            Err(ToolOrIo::Tool(ToolError(message))) => assert!(message.contains("outside")),
            other => panic!("{other:?}"),
        }
        // A link inside the root to a denied name is refused by where it lands.
        fs::create_dir_all(f.root.join(".ssh")).unwrap();
        fs::write(f.root.join(".ssh").join("id"), "key").unwrap();
        std::os::unix::fs::symlink(f.root.join(".ssh"), f.root.join("keys")).unwrap();
        assert!(tool_error(resolve_existing(&f.grant, "keys/id")).contains(".ssh"));
    }

    #[test]
    fn resolves_paths_for_writing() {
        let f = fixture();
        let (resolved, exists) = resolve_for_write(&f.grant, "src/new/deep.txt").unwrap();
        assert!(!exists);
        assert_eq!(
            resolved.abs,
            f.root.join("src").join("new").join("deep.txt")
        );
        let (_, exists) = resolve_for_write(&f.grant, "src/a.txt").unwrap();
        assert!(exists);
        assert!(matches!(
            resolve_for_write(&f.grant, "."),
            Err(ToolOrIo::Tool(_))
        ));
        assert!(matches!(
            resolve_for_write(&f.grant, "app/.env"),
            Err(ToolOrIo::Tool(_))
        ));
        for git in [".git/config", ".git/hooks/pre-commit", "sub/.GIT/config"] {
            assert!(
                tool_error(resolve_for_write(&f.grant, git).map(|(r, _)| r)).contains(".git"),
                "{git}"
            );
        }
        // A link that lands in .git is refused by where it lands.
        fs::create_dir_all(f.root.join(".git")).unwrap();
        std::os::unix::fs::symlink(f.root.join(".git"), f.root.join("meta")).unwrap();
        assert!(
            tool_error(resolve_for_write(&f.grant, "meta/config").map(|(r, _)| r)).contains(".git")
        );
    }

    #[test]
    fn a_missing_root_says_so() {
        let f = fixture();
        let mut grant = f.grant.clone();
        grant.path = f.base.join("gone");
        assert!(
            tool_error(resolve_existing(&grant, ".")).contains("isn't on this computer anymore")
        );
    }
}
