//! Runs a command line with the user's shell in a shared folder, and describes how it went.

use std::collections::HashMap;
use std::path::Path;
use std::process::Stdio;
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};

use tokio::io::{AsyncRead, AsyncReadExt};
use tokio::process::{Child, Command};
use tokio_util::sync::CancellationToken;

pub const DEFAULT_TIMEOUT_SECONDS: u64 = 120;
pub const MAX_TIMEOUT_SECONDS: u64 = 600;
/// Output kept from the start and from the end of a long run. Both fit in one channel result.
pub const HEAD_BYTES: usize = 96 * 1024;
pub const TAIL_BYTES: usize = 96 * 1024;
const KILL_GRACE: Duration = Duration::from_secs(2);
/// How long to wait for output still in the pipes after the shell exits.
const DRAIN: Duration = Duration::from_millis(500);

/// Shells that take `-l -c`, so the command sees the PATH the user's login sets up.
const LOGIN_SHELLS: &[&str] = &["sh", "bash", "zsh", "fish", "dash", "ksh"];

/// Variables of the app's own that a command must not inherit.
const OWN_PREFIXES: &[&str] = &["OMNI_", "TAURI_", "WEBKIT_"];
/// Set by an AppImage launcher for the app, not for programs it starts.
const APPIMAGE_VARIABLES: &[&str] = &["APPIMAGE", "APPDIR", "ARGV0", "OWD"];

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct ShellCommand {
    pub file: String,
    pub args: Vec<String>,
    /// cmd.exe parses the rest of its command line itself, so it gets it unquoted.
    pub verbatim: bool,
}

/// How to run a command line with the user's shell.
pub fn shell_command(command: &str, windows: bool, env: &HashMap<String, String>) -> ShellCommand {
    if windows {
        return ShellCommand {
            file: env
                .get("ComSpec")
                .cloned()
                .unwrap_or_else(|| "cmd.exe".into()),
            args: vec![
                "/d".into(),
                "/s".into(),
                "/c".into(),
                format!("\"{command}\""),
            ],
            verbatim: true,
        };
    }
    let shell = env
        .get("SHELL")
        .filter(|s| Path::new(s).is_absolute())
        .cloned()
        .unwrap_or_else(|| "/bin/sh".into());
    let name = Path::new(&shell)
        .file_name()
        .map(|n| n.to_string_lossy().into_owned())
        .unwrap_or_default();
    let mut args = Vec::new();
    if LOGIN_SHELLS.contains(&name.as_str()) {
        args.push("-l".into());
    }
    args.push("-c".into());
    args.push(command.into());
    ShellCommand {
        file: shell,
        args,
        verbatim: false,
    }
}

/// The app's environment without anything of its own, and with prompts for input turned off. Inside
/// an AppImage, variables that point into the image (its libraries, GTK modules) are dropped too.
pub fn child_env(env: &HashMap<String, String>) -> HashMap<String, String> {
    let appdir = env.get("APPDIR").filter(|dir| dir.len() > 1).cloned();
    let mut out: HashMap<String, String> = env
        .iter()
        .filter(|(name, value)| {
            !OWN_PREFIXES.iter().any(|prefix| name.starts_with(prefix))
                && !APPIMAGE_VARIABLES.contains(&name.as_str())
                && !appdir
                    .as_ref()
                    .is_some_and(|dir| value.contains(dir.as_str()))
        })
        .map(|(name, value)| (name.clone(), value.clone()))
        .collect();
    out.insert("GIT_TERMINAL_PROMPT".into(), "0".into());
    out
}

/// Keeps the first and last bytes of a stream of output, and counts what was dropped between them.
#[derive(Debug)]
pub struct OutputCapture {
    head: Vec<u8>,
    tail: std::collections::VecDeque<u8>,
    total: usize,
    head_limit: usize,
    tail_limit: usize,
}

impl Default for OutputCapture {
    fn default() -> Self {
        OutputCapture::new(HEAD_BYTES, TAIL_BYTES)
    }
}

impl OutputCapture {
    pub fn new(head_limit: usize, tail_limit: usize) -> OutputCapture {
        OutputCapture {
            head: Vec::new(),
            tail: Default::default(),
            total: 0,
            head_limit,
            tail_limit,
        }
    }

    pub fn push(&mut self, mut chunk: &[u8]) {
        self.total += chunk.len();
        if self.head.len() < self.head_limit {
            let take = chunk.len().min(self.head_limit - self.head.len());
            self.head.extend_from_slice(&chunk[..take]);
            chunk = &chunk[take..];
        }
        self.tail.extend(chunk);
        let excess = self.tail.len().saturating_sub(self.tail_limit);
        self.tail.drain(..excess);
    }

    pub fn total_bytes(&self) -> usize {
        self.total
    }

    pub fn text(&self) -> String {
        let tail: Vec<u8> = self.tail.iter().copied().collect();
        let dropped = self.total - self.head.len() - tail.len();
        if dropped == 0 {
            return String::from_utf8_lossy(&[self.head.as_slice(), tail.as_slice()].concat())
                .into_owned();
        }
        let kb = (dropped as f64 / 1024.0).round() as usize;
        let size = if kb > 0 {
            format!("{kb} KB")
        } else {
            format!("{dropped} bytes")
        };
        format!(
            "{}\n\n[… {size} of output left out …]\n\n{}",
            String::from_utf8_lossy(&self.head),
            String::from_utf8_lossy(&tail)
        )
    }
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum CommandEnd {
    Exited(i32),
    Signal(String),
    TimedOut,
    Stopped,
    FailedToStart(String),
}

#[derive(Debug, Clone)]
pub struct CommandRun {
    pub end: CommandEnd,
    pub output: String,
    pub output_bytes: usize,
    pub duration: Duration,
}

/// Commands running now, by process id, so they can be ended when the app quits.
static RUNNING: Mutex<Vec<u32>> = Mutex::new(Vec::new());

/// Ends every running command now. The app is quitting, so their own tasks won't get to.
pub fn end_all() {
    let pids: Vec<u32> = RUNNING.lock().expect("running lock").clone();
    for pid in &pids {
        kill_tree(*pid);
    }
    #[cfg(unix)]
    if !pids.is_empty() {
        // The follow-up kill in kill_tree runs on a thread that won't outlive the app.
        std::thread::sleep(KILL_GRACE.min(Duration::from_secs(1)));
        for pid in pids {
            // SAFETY: kill takes no pointers. The group may be gone already, which is fine.
            unsafe { libc::kill(-(pid as i32), libc::SIGKILL) };
        }
    }
}

/// Ends the process and everything it started.
fn kill_tree(pid: u32) {
    #[cfg(unix)]
    {
        let group = -(pid as i32);
        // SAFETY: kill takes no pointers; the group is the one the child leads.
        if unsafe { libc::kill(group, libc::SIGTERM) } != 0 {
            return;
        }
        std::thread::spawn(move || {
            std::thread::sleep(KILL_GRACE);
            // SAFETY: as above. The group may be gone already, which is fine.
            unsafe { libc::kill(group, libc::SIGKILL) };
        });
    }
    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        const CREATE_NO_WINDOW: u32 = 0x0800_0000;
        let _ = std::process::Command::new("taskkill")
            .args(["/pid", &pid.to_string(), "/T", "/F"])
            .creation_flags(CREATE_NO_WINDOW)
            .stdin(Stdio::null())
            .stdout(Stdio::null())
            .stderr(Stdio::null())
            .spawn();
    }
}

fn spawn(shell: &ShellCommand, cwd: &Path, env: HashMap<String, String>) -> std::io::Result<Child> {
    let mut command = Command::new(&shell.file);
    command
        .current_dir(cwd)
        .env_clear()
        .envs(env)
        .stdin(Stdio::null())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped());
    #[cfg(unix)]
    {
        // Its own process group, so the whole tree can be ended at once.
        command.process_group(0);
        command.args(&shell.args);
    }
    #[cfg(windows)]
    {
        const CREATE_NO_WINDOW: u32 = 0x0800_0000;
        command.creation_flags(CREATE_NO_WINDOW);
        for arg in &shell.args {
            if shell.verbatim {
                command.raw_arg(arg)
            } else {
                command.arg(arg)
            };
        }
    }
    command.spawn()
}

async fn pump(mut stream: impl AsyncRead + Unpin, capture: Arc<Mutex<OutputCapture>>) {
    let mut buf = vec![0u8; 16 * 1024];
    loop {
        match stream.read(&mut buf).await {
            Ok(0) | Err(_) => return,
            Ok(n) => capture.lock().expect("capture lock").push(&buf[..n]),
        }
    }
}

#[cfg(unix)]
fn signal_end(status: std::process::ExitStatus) -> CommandEnd {
    use std::os::unix::process::ExitStatusExt;
    match status.code() {
        Some(code) => CommandEnd::Exited(code),
        None => CommandEnd::Signal(
            status
                .signal()
                .map(signal_name)
                .unwrap_or_else(|| "unknown".into()),
        ),
    }
}

#[cfg(unix)]
fn signal_name(signal: i32) -> String {
    match signal {
        libc::SIGTERM => "SIGTERM".into(),
        libc::SIGKILL => "SIGKILL".into(),
        libc::SIGINT => "SIGINT".into(),
        libc::SIGHUP => "SIGHUP".into(),
        libc::SIGSEGV => "SIGSEGV".into(),
        libc::SIGABRT => "SIGABRT".into(),
        libc::SIGPIPE => "SIGPIPE".into(),
        other => format!("{other}"),
    }
}

#[cfg(not(unix))]
fn signal_end(status: std::process::ExitStatus) -> CommandEnd {
    CommandEnd::Exited(status.code().unwrap_or(-1))
}

/// Runs a command line with the user's shell in `cwd`, without a terminal or input. Anything still
/// running when the shell exits is ended too, so a command can't leave background processes behind.
pub async fn run_command(
    command: &str,
    cwd: &Path,
    timeout_seconds: u64,
    stop: &CancellationToken,
    env: &HashMap<String, String>,
) -> CommandRun {
    let started = Instant::now();
    let capture = Arc::new(Mutex::new(OutputCapture::default()));
    let shell = shell_command(command, cfg!(windows), env);
    let finish = |end: CommandEnd| {
        let capture = capture.lock().expect("capture lock");
        CommandRun {
            end,
            output: capture.text(),
            output_bytes: capture.total_bytes(),
            duration: started.elapsed(),
        }
    };

    let mut child = match spawn(&shell, cwd, child_env(env)) {
        Ok(child) => child,
        Err(err) => return finish(CommandEnd::FailedToStart(err.to_string())),
    };
    let pid = child.id();
    if let Some(pid) = pid {
        RUNNING.lock().expect("running lock").push(pid);
    }
    let readers = [
        child
            .stdout
            .take()
            .map(|out| tokio::spawn(pump(out, capture.clone()))),
        child
            .stderr
            .take()
            .map(|err| tokio::spawn(pump(err, capture.clone()))),
    ];

    let deadline = tokio::time::sleep(Duration::from_secs(timeout_seconds));
    let mut ending = None;
    let status = tokio::select! {
        status = child.wait() => status,
        () = deadline => { ending = Some(CommandEnd::TimedOut); child_wait_after_kill(&mut child, pid).await }
        () = stop.cancelled() => { ending = Some(CommandEnd::Stopped); child_wait_after_kill(&mut child, pid).await }
    };
    let end = match (ending, status) {
        (Some(end), _) => end,
        (None, Ok(status)) => signal_end(status),
        (None, Err(err)) => CommandEnd::FailedToStart(err.to_string()),
    };
    // Background processes the command started would keep the pipes open.
    if let Some(pid) = pid {
        kill_tree(pid);
        RUNNING.lock().expect("running lock").retain(|p| *p != pid);
    }
    let drain = async {
        for reader in readers.into_iter().flatten() {
            let _ = reader.await;
        }
    };
    let _ = tokio::time::timeout(DRAIN, drain).await;
    finish(end)
}

async fn child_wait_after_kill(
    child: &mut Child,
    pid: Option<u32>,
) -> std::io::Result<std::process::ExitStatus> {
    if let Some(pid) = pid {
        kill_tree(pid);
    }
    child.wait().await
}

fn seconds(duration: Duration) -> String {
    let ms = duration.as_millis();
    if ms < 10_000 {
        format!("{:.1} s", ms as f64 / 1000.0)
    } else {
        format!("{} s", (ms as f64 / 1000.0).round())
    }
}

/// What the model is told about a run.
pub fn describe_run(run: &CommandRun, timeout_seconds: u64) -> String {
    let body = if run.output.is_empty() {
        "(no output)"
    } else {
        run.output.trim_end()
    };
    let status = match &run.end {
        CommandEnd::Exited(code) => format!("Exit code {code}"),
        CommandEnd::Signal(signal) => format!("Ended by signal {signal}"),
        CommandEnd::TimedOut => {
            format!("Stopped after {timeout_seconds} seconds because it took too long")
        }
        CommandEnd::Stopped => "Stopped by the user".into(),
        CommandEnd::FailedToStart(message) => format!("Couldn't start the shell: {message}"),
    };
    format!("{body}\n\n[{status}, after {}.]", seconds(run.duration))
}

#[cfg(test)]
pub(crate) mod tests {
    use super::*;

    pub fn quick_env() -> HashMap<String, String> {
        let mut env: HashMap<String, String> = std::env::vars().collect();
        env.insert("SHELL".into(), "/bin/sh".into());
        env
    }

    pub fn temp_dir() -> std::path::PathBuf {
        let dir = std::env::temp_dir().join(format!("omni-cmd-{}", uuid::Uuid::new_v4()));
        std::fs::create_dir_all(&dir).unwrap();
        crate::local::paths::realpath(&dir).unwrap()
    }

    fn env(pairs: &[(&str, &str)]) -> HashMap<String, String> {
        pairs
            .iter()
            .map(|(k, v)| (k.to_string(), v.to_string()))
            .collect()
    }

    #[test]
    fn uses_the_login_shell_on_macos_and_linux_and_cmd_on_windows() {
        assert_eq!(
            shell_command("git status", false, &env(&[("SHELL", "/bin/zsh")])),
            ShellCommand {
                file: "/bin/zsh".into(),
                args: vec!["-l".into(), "-c".into(), "git status".into()],
                verbatim: false
            }
        );
        assert_eq!(
            shell_command("ls", false, &env(&[("SHELL", "/usr/local/bin/nu")])).args,
            ["-c", "ls"]
        );
        assert_eq!(shell_command("ls", false, &env(&[])).file, "/bin/sh");
        assert_eq!(
            shell_command("ls", false, &env(&[("SHELL", "zsh")])).file,
            "/bin/sh"
        );
        assert_eq!(
            shell_command(
                "npm test",
                true,
                &env(&[("ComSpec", "C:\\Windows\\system32\\cmd.exe")])
            ),
            ShellCommand {
                file: "C:\\Windows\\system32\\cmd.exe".into(),
                args: vec!["/d".into(), "/s".into(), "/c".into(), "\"npm test\"".into()],
                verbatim: true
            }
        );
    }

    #[test]
    fn strips_the_apps_own_variables_from_the_childs_environment() {
        let out = child_env(&env(&[
            ("PATH", "/usr/bin"),
            ("HOME", "/home/me"),
            ("OMNI_WORKSPACE_URL", "https://x"),
            ("TAURI_ENV_DEBUG", "1"),
            ("WEBKIT_DISABLE_DMABUF_RENDERER", "1"),
            ("APPIMAGE", "/opt/Omni.AppImage"),
            ("APPDIR", "/tmp/.mount_Omni"),
            (
                "GDK_PIXBUF_MODULE_FILE",
                "/tmp/.mount_Omni/usr/lib/loaders.cache",
            ),
            ("LD_LIBRARY_PATH", "/tmp/.mount_Omni/usr/lib:/usr/lib"),
        ]));
        assert_eq!(
            out,
            env(&[
                ("PATH", "/usr/bin"),
                ("HOME", "/home/me"),
                ("GIT_TERMINAL_PROMPT", "0")
            ])
        );
    }

    #[test]
    fn output_keeps_the_head_and_the_tail() {
        let mut capture = OutputCapture::new(10, 10);
        capture.push(b"0123456789abcdef");
        capture.push(b"ghijklmnopqrstuvwxyz");
        assert_eq!(capture.total_bytes(), 36);
        assert_eq!(
            capture.text(),
            "0123456789\n\n[… 16 bytes of output left out …]\n\nqrstuvwxyz"
        );
        let mut small = OutputCapture::new(10, 10);
        small.push(b"short");
        assert_eq!(small.text(), "short");
    }

    #[cfg(unix)]
    async fn run(command: &str, dir: &Path, timeout: u64, stop: &CancellationToken) -> CommandRun {
        run_command(command, dir, timeout, stop, &quick_env()).await
    }

    #[cfg(unix)]
    fn alive(pid: i32) -> bool {
        // SAFETY: signal 0 only checks that the process exists.
        unsafe { libc::kill(pid, 0) == 0 }
    }

    #[cfg(unix)]
    fn pid_in(dir: &Path) -> i32 {
        std::fs::read_to_string(dir.join("pid"))
            .unwrap()
            .trim()
            .parse()
            .unwrap()
    }

    #[cfg(unix)]
    #[tokio::test]
    async fn runs_in_the_folder_reports_the_exit_code_and_mixes_stdout_and_stderr() {
        let dir = temp_dir();
        let run = run(
            "pwd; echo out; echo err >&2; exit 3",
            &dir,
            10,
            &CancellationToken::new(),
        )
        .await;
        assert_eq!(run.end, CommandEnd::Exited(3));
        assert_eq!(run.output, format!("{}\nout\nerr\n", dir.display()));
        std::fs::remove_dir_all(dir).unwrap();
    }

    #[cfg(unix)]
    #[tokio::test]
    async fn has_no_terminal_and_no_input() {
        let dir = temp_dir();
        let command = "if [ -t 0 ] || [ -t 1 ]; then echo tty; else echo no-tty; fi; read line; echo \"read:$?\"";
        let run = run(command, &dir, 10, &CancellationToken::new()).await;
        assert_eq!(run.output, "no-tty\nread:1\n");
        std::fs::remove_dir_all(dir).unwrap();
    }

    #[cfg(unix)]
    #[tokio::test]
    async fn a_timeout_ends_the_whole_process_tree() {
        let dir = temp_dir();
        let run = run(
            "sleep 30 & echo $! > pid; wait",
            &dir,
            1,
            &CancellationToken::new(),
        )
        .await;
        assert_eq!(run.end, CommandEnd::TimedOut);
        assert!(run.duration < Duration::from_secs(5));
        tokio::time::sleep(Duration::from_millis(300)).await;
        assert!(!alive(pid_in(&dir)));
        std::fs::remove_dir_all(dir).unwrap();
    }

    #[cfg(unix)]
    #[tokio::test]
    async fn stop_ends_the_whole_process_tree() {
        let dir = temp_dir();
        let stop = CancellationToken::new();
        let stopper = stop.clone();
        tokio::spawn(async move {
            tokio::time::sleep(Duration::from_millis(300)).await;
            stopper.cancel();
        });
        let run = run(
            "sh -c 'sleep 30' & echo $! > pid; sleep 30",
            &dir,
            60,
            &stop,
        )
        .await;
        assert_eq!(run.end, CommandEnd::Stopped);
        tokio::time::sleep(Duration::from_millis(300)).await;
        assert!(!alive(pid_in(&dir)));
        std::fs::remove_dir_all(dir).unwrap();
    }

    #[cfg(unix)]
    #[tokio::test]
    async fn background_processes_die_when_the_command_exits() {
        let dir = temp_dir();
        let run = run(
            "sleep 30 & echo $! > pid; echo started",
            &dir,
            10,
            &CancellationToken::new(),
        )
        .await;
        assert_eq!(run.end, CommandEnd::Exited(0));
        assert!(run.duration < Duration::from_secs(3));
        tokio::time::sleep(Duration::from_millis(300)).await;
        assert!(!alive(pid_in(&dir)));
        std::fs::remove_dir_all(dir).unwrap();
    }

    #[cfg(unix)]
    #[tokio::test]
    async fn long_output_is_cut_to_the_head_and_the_tail() {
        let dir = temp_dir();
        let run = run("seq 1 200000", &dir, 20, &CancellationToken::new()).await;
        assert!(run.output_bytes > 1_000_000);
        assert!(run.output.len() < 200 * 1024);
        assert!(run.output.starts_with("1\n2\n3\n"));
        assert!(run.output.ends_with("199999\n200000\n"));
        assert!(run.output.contains("KB of output left out"));
        std::fs::remove_dir_all(dir).unwrap();
    }
}
