//! Sandbox executor — restricts filesystem and network access then exec's user command.
//!
//! Usage: sandbox-exec <chat_dir> <temp_dir> -- <command...>
//!
//! Uses Linux Landlock (kernel 5.13+) to restrict the calling process and all
//! its children to a minimal set of filesystem paths before exec'ing the
//! user-supplied command. A seccomp filter then stops them from opening network
//! sockets, so user code can't reach other services on the sandbox's network.

use std::ffi::CString;
use std::path::Path;

#[cfg(target_os = "linux")]
use nix::libc;

#[cfg(target_os = "linux")]
use landlock::{
    ABI, Access, AccessFs, Ruleset, RulesetAttr, RulesetCreatedAttr, path_beneath_rules,
};

fn main() {
    if let Err(e) = run() {
        eprintln!("sandbox-exec: {e}");
        std::process::exit(1);
    }
}

fn run() -> Result<(), Box<dyn std::error::Error>> {
    let args: Vec<String> = std::env::args().collect();

    // Parse: sandbox-exec <chat_dir> <temp_dir> -- <command...>
    let sep = args
        .iter()
        .position(|a| a == "--")
        .ok_or("Usage: sandbox-exec <chat_dir> <temp_dir> -- <command...>")?;

    if sep != 3 {
        return Err("Usage: sandbox-exec <chat_dir> <temp_dir> -- <command...>".into());
    }

    let chat_dir = &args[1];
    let temp_dir = &args[2];
    let command = &args[sep + 1..];

    if command.is_empty() {
        return Err("No command specified after --".into());
    }

    for dir in [chat_dir, temp_dir] {
        if !Path::new(dir).is_dir() {
            return Err(format!("Directory does not exist: {dir}").into());
        }
    }

    // 1. Set no-new-privileges (required by Landlock)
    // Safety: prctl with PR_SET_NO_NEW_PRIVS is a simple flag set
    #[cfg(target_os = "linux")]
    {
        let ret = unsafe { libc::prctl(libc::PR_SET_NO_NEW_PRIVS, 1, 0, 0, 0) };
        if ret != 0 {
            return Err("prctl(PR_SET_NO_NEW_PRIVS) failed".into());
        }

        // 2. Build Landlock ruleset
        let read_access = AccessFs::Execute | AccessFs::ReadFile | AccessFs::ReadDir;
        let all_access = AccessFs::from_all(ABI::V3);

        let read_only_paths: Vec<&str> = [
            "/usr",
            "/lib",
            "/bin",
            "/etc",
            "/lib64",
            "/opt/omni/component-sdk",
        ]
        .iter()
        .copied()
        .filter(|p| Path::new(p).exists())
        .collect();

        // Every chat runs as the same user, so a path in this list is shared unless it belongs
        // to one chat. That's why /tmp and /dev as a whole aren't here.
        let rw_paths = [chat_dir.as_str(), temp_dir.as_str()];
        let devices: Vec<&str> = [
            "/dev/null",
            "/dev/zero",
            "/dev/full",
            "/dev/random",
            "/dev/urandom",
            "/dev/tty",
        ]
        .into_iter()
        .filter(|p| Path::new(p).exists())
        .collect();

        Ruleset::default()
            .handle_access(all_access)?
            .create()?
            .add_rules(path_beneath_rules(&read_only_paths, read_access))?
            .add_rules(path_beneath_rules(rw_paths, all_access))?
            .add_rules(path_beneath_rules(
                &devices,
                AccessFs::ReadFile | AccessFs::WriteFile | AccessFs::Truncate,
            ))?
            // LibreOffice always puts a socket in /tmp. These rights don't allow listing the
            // folder, or keeping or reading files in it.
            .add_rules(path_beneath_rules(
                ["/tmp"],
                AccessFs::MakeSock | AccessFs::RemoveFile,
            ))?
            .restrict_self()?;

        // 3. Block network sockets
        block_network()?;
    }

    // 4. Set up environment and exec
    std::env::set_current_dir(chat_dir)?;
    // TODO: Audit that the environment access only happens in single-threaded code.
    unsafe { std::env::set_var("HOME", chat_dir) };
    // TODO: Audit that the environment access only happens in single-threaded code.
    unsafe { std::env::set_var("TMPDIR", temp_dir) };
    // TODO: Audit that the environment access only happens in single-threaded code.
    unsafe { std::env::set_var("PATH", "/usr/local/bin:/usr/bin:/bin") };
    // TODO: Audit that the environment access only happens in single-threaded code.
    unsafe { std::env::set_var("PYTHONDONTWRITEBYTECODE", "1") };

    // 5. execvp
    let program = CString::new(command[0].as_str())?;
    let c_args: Vec<CString> = command
        .iter()
        .map(|a| CString::new(a.as_str()).unwrap())
        .collect();

    nix::unistd::execvp(&program, &c_args)?;

    // execvp never returns on success
    unreachable!()
}

#[cfg(all(target_os = "linux", target_arch = "x86_64"))]
const AUDIT_ARCH: u32 = 0xC000_003E;
#[cfg(all(target_os = "linux", target_arch = "aarch64"))]
const AUDIT_ARCH: u32 = 0xC000_00B7;

/// Makes `socket` fail with EACCES for everything except Unix sockets, which
/// LibreOffice and Python's multiprocessing use locally. The filter can't be
/// removed and is inherited by every child process.
#[cfg(target_os = "linux")]
fn block_network() -> Result<(), Box<dyn std::error::Error>> {
    // Offsets into struct seccomp_data. The first argument's low half comes
    // first because both supported architectures are little-endian.
    const NR: u32 = 0;
    const ARCH: u32 = 4;
    const ARG0: u32 = 16;
    // Set on x32 system calls, which report the x86_64 architecture.
    const X32_BIT: u32 = 0x4000_0000;
    const DENY: u32 = libc::SECCOMP_RET_ERRNO | libc::EACCES as u32;

    let load = |offset: u32| libc::sock_filter {
        code: (libc::BPF_LD | libc::BPF_W | libc::BPF_ABS) as u16,
        jt: 0,
        jf: 0,
        k: offset,
    };
    let jump = |op: u32, k: u32, jt: u8, jf: u8| libc::sock_filter {
        code: (libc::BPF_JMP | op | libc::BPF_K) as u16,
        jt,
        jf,
        k,
    };
    let ret = |k: u32| libc::sock_filter {
        code: (libc::BPF_RET | libc::BPF_K) as u16,
        jt: 0,
        jf: 0,
        k,
    };

    // jt and jf count the instructions to skip.
    let mut filter = [
        load(ARCH),
        jump(libc::BPF_JEQ, AUDIT_ARCH, 0, 7),
        load(NR),
        jump(libc::BPF_JGE, X32_BIT, 5, 0),
        // io_uring can create sockets without calling `socket`.
        jump(libc::BPF_JEQ, libc::SYS_io_uring_setup as u32, 4, 0),
        jump(libc::BPF_JEQ, libc::SYS_socket as u32, 0, 2),
        load(ARG0),
        jump(libc::BPF_JEQ, libc::AF_UNIX as u32, 0, 1),
        ret(libc::SECCOMP_RET_ALLOW),
        ret(DENY),
    ];
    let program = libc::sock_fprog {
        len: filter.len() as u16,
        filter: filter.as_mut_ptr(),
    };

    // Safety: `program` points to a valid filter that outlives the call, and the
    // kernel copies it. PR_SET_NO_NEW_PRIVS is already set.
    let ret = unsafe {
        libc::prctl(
            libc::PR_SET_SECCOMP,
            libc::SECCOMP_MODE_FILTER as libc::c_ulong,
            &program as *const libc::sock_fprog,
        )
    };
    if ret != 0 {
        return Err(format!(
            "cannot block network access: {}",
            std::io::Error::last_os_error()
        )
        .into());
    }
    Ok(())
}
