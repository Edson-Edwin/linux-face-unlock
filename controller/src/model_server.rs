//! Optional cache of deserialized public inference weights. The parent never reads
//! enrollment data or touches a camera. Every decision is made by a fresh child.
use super::{Engine, engine_paths, guard, load_engine, recognize, validate_username};
use std::fs;
use std::io::{self, ErrorKind, Read, Write};
use std::os::fd::{AsRawFd, FromRawFd, OwnedFd, RawFd};
use std::os::linux::net::SocketAddrExt;
use std::os::unix::ffi::OsStrExt;
use std::os::unix::fs::{FileTypeExt, MetadataExt};
use std::os::unix::net::{SocketAddr, UnixDatagram, UnixListener, UnixStream};
use std::path::Path;
use std::time::Duration;

const PERSISTENT: &str = "/run/facelock-models-persistent.sock";
const ONDEMAND: &str = "/run/facelock-models-ondemand.sock";
const IDLE_MS: i32 = 30_000;
const UNAVAILABLE: i32 = 14;

fn invalid() -> io::Error {
    io::Error::other("invalid model service state")
}

fn peer_uid(stream: &UnixStream) -> io::Result<libc::uid_t> {
    let mut peer: libc::ucred = unsafe { std::mem::zeroed() };
    let mut size = std::mem::size_of_val(&peer) as libc::socklen_t;
    let rc = unsafe {
        libc::getsockopt(
            stream.as_raw_fd(),
            libc::SOL_SOCKET,
            libc::SO_PEERCRED,
            (&mut peer as *mut libc::ucred).cast(),
            &mut size,
        )
    };
    if rc == 0 && size as usize == std::mem::size_of_val(&peer) {
        Ok(peer.uid)
    } else {
        Err(invalid())
    }
}

// A replacement or separately built recognizer must never use an older daemon's
// engine, compile-time policy or paths. The fixed header is local-machine only.
fn build_header() -> io::Result<[u8; 20]> {
    let executable = fs::metadata("/proc/self/exe")?;
    let mut header = [0; 20];
    header[..4].copy_from_slice(b"FLM1");
    header[4..12].copy_from_slice(&executable.dev().to_le_bytes());
    header[12..20].copy_from_slice(&executable.ino().to_le_bytes());
    Ok(header)
}

fn exchange(mut peer: UnixStream, user: &str) -> io::Result<u8> {
    if peer_uid(&peer)? != 0 {
        return Err(invalid());
    }
    peer.set_write_timeout(Some(Duration::from_secs(2)))?;
    peer.write_all(&build_header()?)?;
    peer.write_all(&(user.len() as u16).to_le_bytes())?;
    peer.write_all(user.as_bytes())?;
    let mut status = [UNAVAILABLE as u8];
    peer.read_exact(&mut status)?;
    Ok(status[0])
}

pub(super) fn request(user: &str) -> Option<Result<(), i32>> {
    if option_env!("FACE_BUILD_MODE") != Some("standalone") || unsafe { libc::geteuid() } != 0 {
        return None;
    }
    for path in [PERSISTENT, ONDEMAND] {
        match fs::symlink_metadata(path) {
            Err(e) if e.kind() == ErrorKind::NotFound => continue,
            Ok(m) if m.file_type().is_socket() && m.uid() == 0 && m.mode() & 0o777 == 0o600 => (),
            _ => return Some(Err(UNAVAILABLE)),
        }
        // Includes socket activation, waiting for capture and maximum supported
        // 60-second recognition timeout. The child also has its own watchdog.
        unsafe {
            libc::alarm(80);
        }
        return Some(
            match UnixStream::connect(path).and_then(|s| exchange(s, user)) {
                Ok(0) => Ok(()),
                Ok(code @ (10 | 11 | 13 | 14)) => Err(i32::from(code)),
                _ => Err(UNAVAILABLE),
            },
        );
    }
    None
}

fn read_request(stream: &mut UnixStream) -> io::Result<String> {
    stream.set_read_timeout(Some(Duration::from_secs(2)))?;
    let mut header = [0; 20];
    stream.read_exact(&mut header)?;
    if header != build_header()? {
        return Err(invalid());
    }
    let mut length = [0; 2];
    stream.read_exact(&mut length)?;
    let length = usize::from(u16::from_le_bytes(length));
    if !(1..=256).contains(&length) {
        return Err(invalid());
    }
    let mut buf = vec![0; length];
    stream.read_exact(&mut buf)?;
    let user = String::from_utf8(buf).map_err(|_| invalid())?;
    validate_username(&user).map_err(|_| invalid())?;
    Ok(user)
}

fn poll(fds: &mut [libc::pollfd], ms: i32) -> io::Result<bool> {
    loop {
        let rc = unsafe { libc::poll(fds.as_mut_ptr(), fds.len() as _, ms) };
        if rc >= 0 {
            return Ok(rc != 0);
        }
        let error = io::Error::last_os_error();
        if error.kind() != ErrorKind::Interrupted {
            return Err(error);
        }
    }
}

fn watch(fd: RawFd) -> libc::pollfd {
    libc::pollfd {
        fd,
        events: libc::POLLIN,
        revents: 0,
    }
}

fn single_threaded() -> io::Result<()> {
    if fs::read_dir("/proc/self/task")?.count() == 1 {
        Ok(())
    } else {
        Err(invalid())
    }
}

// The server only ever deserializes public models and blocks in poll. Refuse
// to fork if this particular native-library build introduced background threads.
fn child_status(
    peer: &UnixStream,
    listener: &UnixListener,
    engine: &Engine,
    user: &str,
) -> io::Result<u8> {
    single_threaded()?;
    let parent = std::process::id().to_string();
    let pid = unsafe { libc::fork() };
    if pid == -1 {
        return Err(io::Error::last_os_error());
    }
    if pid == 0 {
        unsafe {
            libc::close(listener.as_raw_fd());
            libc::close(peer.as_raw_fd());
        }
        let result =
            guard(&parent).and_then(|_| recognize(user, &mut None, &mut None, Some(engine)));
        unsafe {
            libc::_exit(result.err().unwrap_or(0));
        }
    }
    supervise_child(peer, pid)
}

fn supervise_child(peer: &UnixStream, pid: libc::pid_t) -> io::Result<u8> {
    // Wait without periodic wakeups. A closed client means PAM was cancelled.
    // The previously forked PID is unreaped and cannot be reused until waitpid.
    let fd = unsafe { libc::syscall(libc::SYS_pidfd_open, pid, 0) } as i32;
    let completed = if fd < 0 {
        false
    } else {
        let child = unsafe { OwnedFd::from_raw_fd(fd) };
        let mut fds = [watch(peer.as_raw_fd()), watch(child.as_raw_fd())];
        poll(&mut fds, 75_000).unwrap_or(false)
            && fds[0].revents == 0
            && fds[1].revents & libc::POLLIN != 0
    };
    if !completed {
        unsafe {
            libc::kill(pid, libc::SIGKILL);
        }
    }
    let mut status = 0;
    loop {
        if unsafe { libc::waitpid(pid, &mut status, 0) } == pid {
            break;
        }
        let error = io::Error::last_os_error();
        if error.kind() != ErrorKind::Interrupted {
            return Err(error);
        }
    }
    if completed && libc::WIFEXITED(status) {
        Ok(libc::WEXITSTATUS(status) as u8)
    } else {
        Ok(UNAVAILABLE as u8)
    }
}

fn identity(path: &Path) -> io::Result<(u64, u64, i64, i64)> {
    let meta = fs::metadata(path)?;
    Ok((meta.dev(), meta.ino(), meta.ctime(), meta.ctime_nsec()))
}

fn notify_ready() -> io::Result<()> {
    let Some(path) = std::env::var_os("NOTIFY_SOCKET") else {
        return Ok(());
    };
    let address = if let Some(name) = path.as_bytes().strip_prefix(b"@") {
        SocketAddr::from_abstract_name(name)?
    } else {
        SocketAddr::from_pathname(path)?
    };
    UnixDatagram::unbound()?.send_to_addr(b"READY=1", &address)?;
    Ok(())
}

pub(super) fn serve(mode: &str) -> io::Result<()> {
    let (path, idle_ms) = match mode {
        "persistent" => (PERSISTENT, -1),
        "ondemand" => (ONDEMAND, IDLE_MS),
        _ => return Err(invalid()),
    };
    if option_env!("FACE_BUILD_MODE") != Some("standalone")
        || unsafe { libc::geteuid() } != 0
        || std::env::var("LISTEN_PID").ok().as_deref() != Some(&std::process::id().to_string())
        || std::env::var("LISTEN_FDS").ok().as_deref() != Some("1")
    {
        return Err(invalid());
    }
    let listener = unsafe { UnixListener::from_raw_fd(3) };
    if listener.local_addr()?.as_pathname() != Some(Path::new(path)) {
        return Err(invalid());
    }
    let paths = engine_paths().map_err(|_| invalid())?;
    let signatures = || -> io::Result<_> {
        Ok([
            identity(&paths[0])?,
            identity(&paths[1])?,
            identity(&paths[2])?,
        ])
    };
    let installed_executable = std::env::current_exe()?;
    let running_identity = identity(Path::new("/proc/self/exe"))?;
    let original = signatures()?;
    let engine = load_engine(&paths).map_err(|_| invalid())?;
    if signatures()? != original {
        return Err(invalid());
    }
    single_threaded()?;
    notify_ready()?;
    loop {
        if !poll(&mut [watch(listener.as_raw_fd())], idle_ms)? {
            return Ok(());
        }
        // systemd retains the listening socket. On an atomic upgrade leave the
        // request queued: the next service instance answers with the new build.
        if identity(&installed_executable)? != running_identity || signatures()? != original {
            return Ok(());
        }
        let (mut peer, _) = listener.accept()?;
        if peer_uid(&peer)? != 0 {
            continue;
        }
        let code = read_request(&mut peer)
            .and_then(|user| child_status(&peer, &listener, &engine, &user))
            .unwrap_or(UNAVAILABLE as u8);
        let _ = peer.write_all(&[code]);
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::process::Command;

    #[test]
    fn cancellation_reaps_worker_and_discards_result() {
        let (peer, client) = UnixStream::pair().unwrap();
        let child = Command::new("sleep").arg("30").spawn().unwrap();
        drop(client);
        let pid = child.id() as libc::pid_t;
        assert_eq!(supervise_child(&peer, pid).unwrap(), UNAVAILABLE as u8);
        assert_eq!(
            unsafe { libc::waitpid(pid, std::ptr::null_mut(), libc::WNOHANG) },
            -1
        );
        assert_eq!(
            io::Error::last_os_error().raw_os_error(),
            Some(libc::ECHILD)
        );
    }

    #[test]
    fn completed_child_returns_only_its_own_status() {
        for status in [0, 11, 14] {
            let (peer, _client) = UnixStream::pair().unwrap();
            let child = Command::new("sh")
                .args(["-c", &format!("exit {status}")])
                .spawn()
                .unwrap();
            assert_eq!(
                supervise_child(&peer, child.id() as libc::pid_t).unwrap(),
                status
            );
        }
    }

    #[test]
    fn protocol_rejects_invalid_names_or_incompatible_process_build() {
        for (name, compatible, allowed) in [
            ("synthetic", true, true),
            ("synthetic", false, false),
            ("../other", true, false),
        ] {
            let (mut peer, mut client) = UnixStream::pair().unwrap();
            let mut header = build_header().unwrap();
            if !compatible {
                header[0] = 0;
            }
            client.write_all(&header).unwrap();
            client
                .write_all(&(name.len() as u16).to_le_bytes())
                .unwrap();
            client.write_all(name.as_bytes()).unwrap();
            assert_eq!(read_request(&mut peer).is_ok(), allowed);
        }
    }
}
