//! The workspace's files: what the agent made (`file-read`) and what the user gave it
//! (`inputs-write`, `inputs-list`). Links are never followed.

use std::ffi::CString;
use std::fs;
use std::io::{self, Read};
use std::os::fd::{AsRawFd, FromRawFd, OwnedFd};
use std::os::unix::ffi::OsStrExt;
use std::os::unix::fs::{DirBuilderExt, MetadataExt, OpenOptionsExt, PermissionsExt};
use std::path::{Component, Path, PathBuf};

use base64::Engine;
use serde_json::{json, Map, Value};
use sha2::{Digest, Sha256};

use crate::{emit, state_dir, workspace, Fail};

/// As skill-executor's hermes_snapshots.EXCLUDED: secrets and per-user state.
pub const EXCLUDED: &[&str] = &[
    ".aurum",
    ".hermes/config.yaml",
    ".hermes/backups",
    ".hermes/.env",
    ".hermes/auth.json",
    ".hermes/logs",
    ".hermes/memories",
    ".hermes/skills",
    // Package caches (pip, npm): a second copy of what is installed.
    ".cache",
];
pub const FILE_MAX_BYTES: u64 = 20 * 1024 * 1024;
/// Base64 of a chunk, in its JSON line, stays well below the line limit.
const FILE_CHUNK: usize = 96 * 1024;
const INPUTS_MAX: usize = 100;

pub fn is_dir(path: &Path) -> bool {
    fs::symlink_metadata(path)
        .map(|info| info.is_dir())
        .unwrap_or(false)
}

/// Lexical normalization of an absolute path (links are not resolved), as `os.path.abspath`.
pub fn abspath(path: &Path) -> PathBuf {
    let mut absolute = if path.is_absolute() {
        PathBuf::new()
    } else {
        std::env::current_dir().unwrap_or_default()
    };
    for component in path.components() {
        match component {
            Component::ParentDir => {
                absolute.pop();
            }
            Component::CurDir => {}
            other => absolute.push(other.as_os_str()),
        }
    }
    absolute
}

/// Remove a path the agent may have replaced: a link or file is unlinked, never followed; a
/// directory is made writable again, as its owner, and removed.
pub fn remove(path: &Path) -> io::Result<()> {
    if !fs::symlink_metadata(path)?.is_dir() {
        return fs::remove_file(path);
    }
    fs::set_permissions(path, fs::Permissions::from_mode(0o700))?;
    for entry in fs::read_dir(path)?.collect::<Result<Vec<_>, _>>()? {
        remove(&entry.path())?;
    }
    fs::remove_dir(path)
}

fn open_flags() -> i32 {
    libc::O_CLOEXEC
}

fn open_at(directory: Option<&OwnedFd>, name: &Path, flags: i32) -> io::Result<OwnedFd> {
    let name = CString::new(name.as_os_str().as_bytes())
        .map_err(|_| io::Error::from(io::ErrorKind::InvalidInput))?;
    let at = directory.map(AsRawFd::as_raw_fd).unwrap_or(libc::AT_FDCWD);
    // SAFETY: `name` is a valid C string and `at` is an open descriptor or AT_FDCWD.
    let descriptor = unsafe { libc::openat(at, name.as_ptr(), flags | open_flags()) };
    if descriptor < 0 {
        return Err(io::Error::last_os_error());
    }
    // SAFETY: openat returned a new descriptor that nothing else owns.
    Ok(unsafe { OwnedFd::from_raw_fd(descriptor) })
}

struct Refused(&'static str);

/// The path's components below the workspace; nothing that leaves it.
fn workspace_parts(path: &str) -> Result<Vec<String>, Refused> {
    const NOT_ALLOWED: Refused = Refused("file_not_allowed");
    if path.is_empty() || path.chars().count() > 1024 {
        return Err(NOT_ALLOWED);
    }
    let mut path = path.to_string();
    if path.starts_with('/') {
        let root = workspace()
            .to_string_lossy()
            .trim_end_matches('/')
            .to_string()
            + "/";
        match path.strip_prefix(&root) {
            Some(rest) => path = rest.to_string(),
            None => return Err(NOT_ALLOWED),
        }
    }
    let parts: Vec<String> = path
        .split('/')
        .filter(|part| !part.is_empty() && *part != ".")
        .map(String::from)
        .collect();
    if parts.is_empty() || parts.iter().any(|part| part == "..") {
        return Err(NOT_ALLOWED);
    }
    let relative = parts.join("/");
    if EXCLUDED
        .iter()
        .any(|item| relative == *item || relative.starts_with(&format!("{item}/")))
    {
        return Err(NOT_ALLOWED);
    }
    Ok(parts)
}

/// Each component opened relative to the last, links never followed.
fn open_in_workspace(parts: &[String]) -> Result<Result<fs::File, Refused>, Fail> {
    let mut directory = open_at(None, &workspace(), libc::O_RDONLY | libc::O_DIRECTORY)?;
    let refuse = |error: io::Error| {
        Refused(if error.kind() == io::ErrorKind::NotFound {
            "file_not_found"
        } else {
            "file_not_allowed"
        })
    };
    let (last, parents) = parts.split_last().expect("parts are not empty");
    for part in parents {
        match open_at(
            Some(&directory),
            Path::new(part),
            libc::O_RDONLY | libc::O_DIRECTORY | libc::O_NOFOLLOW,
        ) {
            Ok(child) => directory = child,
            Err(error) => return Ok(Err(refuse(error))),
        }
    }
    Ok(open_at(
        Some(&directory),
        Path::new(last),
        libc::O_RDONLY | libc::O_NOFOLLOW | libc::O_NONBLOCK,
    )
    .map(fs::File::from)
    .map_err(refuse))
}

/// Fill the buffer unless the file ends first, as Python's buffered `read(n)` does.
fn read_chunk(source: &mut impl Read, buffer: &mut [u8]) -> io::Result<usize> {
    let mut filled = 0;
    while filled < buffer.len() {
        match source.read(&mut buffer[filled..]) {
            Ok(0) => break,
            Ok(count) => filled += count,
            Err(error) if error.kind() == io::ErrorKind::Interrupted => {}
            Err(error) => return Err(error),
        }
    }
    Ok(filled)
}

pub fn file_read(path: &str) -> Result<i32, Fail> {
    let refused = |code: &str| {
        emit("file-refused", vec![("code", json!(code))]);
        Ok(1)
    };
    let parts = match workspace_parts(path) {
        Ok(parts) => parts,
        Err(Refused(code)) => return refused(code),
    };
    let mut source = match open_in_workspace(&parts)? {
        Ok(file) => file,
        Err(Refused(code)) => return refused(code),
    };
    let info = source.metadata()?;
    // A hard link could name an excluded file under another path.
    if !info.is_file() || info.nlink() != 1 {
        return refused("file_not_allowed");
    }
    if info.len() > FILE_MAX_BYTES {
        return refused("file_too_large");
    }
    let mut digest = Sha256::new();
    let mut size = 0u64;
    let mut buffer = vec![0u8; FILE_CHUNK];
    loop {
        let count = read_chunk(&mut source, &mut buffer)?;
        if count == 0 {
            break;
        }
        size += count as u64;
        if size > FILE_MAX_BYTES {
            return refused("file_too_large");
        }
        digest.update(&buffer[..count]);
        emit(
            "chunk",
            vec![(
                "data",
                json!(base64::engine::general_purpose::STANDARD.encode(&buffer[..count])),
            )],
        );
    }
    emit(
        "file",
        vec![
            ("size", json!(size)),
            ("sha256", json!(format!("{:x}", digest.finalize()))),
        ],
    );
    Ok(0)
}

fn sorted_entries(path: &Path) -> io::Result<Vec<fs::DirEntry>> {
    let mut entries = fs::read_dir(path)?.collect::<Result<Vec<_>, _>>()?;
    entries.sort_by_key(|entry| entry.file_name().to_string_lossy().into_owned());
    Ok(entries)
}

fn inputs_dir() -> PathBuf {
    workspace().join("inputs")
}

pub fn inputs_list() -> Result<i32, Fail> {
    let mut files = Map::new();
    if is_dir(&inputs_dir()) {
        for entry in sorted_entries(&inputs_dir())?.into_iter().take(INPUTS_MAX) {
            let info = fs::symlink_metadata(entry.path())?;
            if !info.is_file() || info.nlink() != 1 || info.len() > FILE_MAX_BYTES {
                continue;
            }
            let Ok(mut source) = fs::OpenOptions::new()
                .read(true)
                .custom_flags(libc::O_NOFOLLOW | libc::O_NONBLOCK)
                .open(entry.path())
            else {
                continue;
            };
            let mut digest = Sha256::new();
            let mut buffer = vec![0u8; FILE_CHUNK];
            loop {
                let count = read_chunk(&mut source, &mut buffer)?;
                if count == 0 {
                    break;
                }
                digest.update(&buffer[..count]);
            }
            files.insert(
                entry.file_name().to_string_lossy().into_owned(),
                json!(format!("{:x}", digest.finalize())),
            );
        }
    }
    emit("inputs", vec![("files", Value::Object(files))]);
    Ok(0)
}

fn input_name(name: &str) -> bool {
    !name.is_empty()
        && name.len() <= 255
        && name != "."
        && name != ".."
        && !name.contains('/')
        && !name.contains('\0')
}

/// The inputs folder stays a real directory the platform fills; what the agent wrote there
/// besides the uploads is left alone.
pub fn inputs_write(staging: &str) -> Result<i32, Fail> {
    // The agent can replace .aurum itself: nothing is removed through a link.
    let root = state_dir().join("inputs");
    let staging = Path::new(staging);
    if !(is_dir(&state_dir()) && is_dir(&root) && is_dir(staging))
        || abspath(staging).parent() != Some(abspath(&root).as_path())
    {
        emit(
            "error",
            vec![("code", json!("hermes_inputs_staging_invalid"))],
        );
        return Ok(3);
    }
    // Staging left by an earlier write that failed would fill the workspace.
    for entry in fs::read_dir(&root)?.collect::<Result<Vec<_>, _>>()? {
        if abspath(&entry.path()) != abspath(staging) {
            remove(&entry.path())?;
        }
    }
    let inputs = inputs_dir();
    if fs::symlink_metadata(&inputs).is_ok() && !is_dir(&inputs) {
        fs::remove_file(&inputs)?;
    }
    fs::DirBuilder::new()
        .recursive(true)
        .mode(0o755)
        .create(&inputs)?;
    let mut written = 0;
    for entry in fs::read_dir(staging)?.collect::<Result<Vec<_>, _>>()? {
        let name = entry.file_name().to_string_lossy().into_owned();
        if !(input_name(&name) && fs::symlink_metadata(entry.path())?.is_file()) {
            continue;
        }
        let target = inputs.join(&name);
        if fs::symlink_metadata(&target).is_ok() {
            remove(&target)?;
        }
        fs::rename(entry.path(), &target)?;
        fs::set_permissions(&target, fs::Permissions::from_mode(0o444))?;
        written += 1;
    }
    remove(staging)?;
    emit("inputs-written", vec![("count", json!(written))]);
    Ok(0)
}
