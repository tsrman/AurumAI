//! The agent's skills (`skills-read`) and the platform's (`skills-hydrate`).

use std::collections::BTreeMap;
use std::fs;
use std::io::{self, Read};
use std::os::unix::fs::{DirBuilderExt, MetadataExt, OpenOptionsExt, PermissionsExt};
use std::path::{Path, PathBuf};

use serde_json::{json, Value};

use crate::files::{abspath, is_dir, remove};
use crate::{emit, emit_object, hermes_home, state_dir, Fail};

// business-backend's hermes_skill_drafts keeps to the same bounds.
const SKILLS_MAX: usize = 16;
const SKILL_MAX_FILES: usize = 32;
const SKILL_FILE_MAX_BYTES: usize = 64 * 1024;
const SKILL_MAX_BYTES: usize = 96 * 1024;
const SKILL_MAX_DEPTH: usize = 4;
/// Skill directories looked at, bundled ones included (Hermes 0.22.5 ships 58).
const SKILL_DIRS_MAX: usize = 512;

/// Caches and environments, which Hermes's skill scanners skip too.
const IGNORED: &[&str] = &["__pycache__", "node_modules", "venv", "site-packages"];

/// A skill that is not a bounded set of text files, or a read that failed.
enum Bad {
    Unusable,
    Io(io::Error),
}

impl From<io::Error> for Bad {
    fn from(error: io::Error) -> Self {
        Bad::Io(error)
    }
}

type Files = Vec<(String, String)>;

fn bundled_root() -> PathBuf {
    PathBuf::from(
        std::env::var("HERMES_RELAY_BUNDLED_SKILLS")
            .unwrap_or_else(|_| "/opt/hermes/skills".into()),
    )
}

/// One of Hermes's skills.external_dirs; skill-executor creates it with the config.
fn platform_skills() -> PathBuf {
    state_dir().join("platform-skills")
}

fn is_part(name: &str) -> bool {
    let mut chars = name.chars();
    name.len() <= 64
        && chars.next().is_some_and(|c| c.is_ascii_alphanumeric())
        && chars.all(|c| c.is_ascii_alphanumeric() || matches!(c, '.' | '_' | '-'))
}

fn ignored(name: &str) -> bool {
    name.starts_with('.') || IGNORED.contains(&name)
}

fn entries(path: &Path) -> io::Result<Vec<(String, PathBuf)>> {
    let mut found = Vec::new();
    for entry in fs::read_dir(path)? {
        let entry = entry?;
        found.push((
            entry.file_name().to_string_lossy().into_owned(),
            entry.path(),
        ));
    }
    found.sort_by(|left, right| left.0.cmp(&right.0));
    Ok(found)
}

fn is_control(c: char) -> bool {
    matches!(c, '\0'..='\x08' | '\x0b' | '\x0c' | '\x0e'..='\x1f' | '\x7f')
}

fn text_file(path: &Path) -> Result<String, Bad> {
    let mut file = fs::OpenOptions::new()
        .read(true)
        .custom_flags(libc::O_NOFOLLOW | libc::O_NONBLOCK)
        .open(path)
        .map_err(|_| Bad::Unusable)?;
    if !file.metadata().map_err(|_| Bad::Unusable)?.is_file() {
        return Err(Bad::Unusable);
    }
    let mut data = Vec::new();
    (&mut file)
        .take(SKILL_FILE_MAX_BYTES as u64 + 1)
        .read_to_end(&mut data)?;
    let text = String::from_utf8(data).map_err(|_| Bad::Unusable)?;
    if text.len() > SKILL_FILE_MAX_BYTES || text.chars().any(is_control) {
        return Err(Bad::Unusable);
    }
    Ok(text)
}

fn skill_files(directory: &Path) -> Result<Files, Bad> {
    fn walk(
        path: &Path,
        prefix: &str,
        depth: usize,
        files: &mut Files,
        size: &mut usize,
    ) -> Result<(), Bad> {
        for (name, entry) in entries(path)? {
            if ignored(&name) {
                continue;
            }
            let relative = format!("{prefix}{name}");
            if !is_part(&name) || depth > SKILL_MAX_DEPTH {
                return Err(Bad::Unusable);
            }
            if fs::symlink_metadata(&entry)?.is_dir() {
                walk(&entry, &format!("{relative}/"), depth + 1, files, size)?;
                continue;
            }
            let text = text_file(&entry)?;
            *size += text.len();
            files.push((relative, text));
            if files.len() > SKILL_MAX_FILES || *size > SKILL_MAX_BYTES {
                return Err(Bad::Unusable);
            }
        }
        Ok(())
    }
    let (mut files, mut size) = (Vec::new(), 0);
    walk(directory, "", 1, &mut files, &mut size)?;
    Ok(files)
}

/// Directories holding a SKILL.md; a skill's own subdirectories belong to it. At most `limit`.
fn skill_dirs(root: &Path, limit: usize) -> io::Result<Vec<(String, PathBuf)>> {
    fn walk(
        path: &Path,
        prefix: &str,
        depth: usize,
        limit: usize,
        found: &mut Vec<(String, PathBuf)>,
    ) -> io::Result<()> {
        for (name, entry) in entries(path)? {
            if found.len() >= limit {
                return Ok(());
            }
            if ignored(&name) || !is_part(&name) || !fs::symlink_metadata(&entry)?.is_dir() {
                continue;
            }
            let relative = format!("{prefix}{name}");
            if fs::symlink_metadata(entry.join("SKILL.md")).is_ok() {
                found.push((relative, entry));
            } else if depth < SKILL_MAX_DEPTH {
                walk(&entry, &format!("{relative}/"), depth + 1, limit, found)?;
            }
        }
        Ok(())
    }
    let mut found = Vec::new();
    walk(root, "", 1, limit, &mut found)?;
    Ok(found)
}

fn bundled(relative: &str) -> Result<Option<Files>, io::Error> {
    let directory = bundled_root().join(relative);
    if !is_dir(&directory) {
        return Ok(None);
    }
    match skill_files(&directory) {
        Ok(files) => Ok(Some(files)),
        Err(Bad::Unusable) => Ok(None),
        Err(Bad::Io(error)) => Err(error),
    }
}

/// Every file of a skill with its size, read without opening any, or None when the tree is not
/// plain files (a link, a device) or is deeper or larger than the bounds allow.
fn listing(directory: &Path) -> Option<BTreeMap<String, u64>> {
    fn walk(
        path: &Path,
        prefix: &str,
        depth: usize,
        sizes: &mut BTreeMap<String, u64>,
    ) -> Result<(), Bad> {
        for (name, entry) in entries(path)? {
            if ignored(&name) {
                continue;
            }
            if depth > SKILL_MAX_DEPTH || sizes.len() > SKILL_DIRS_MAX {
                return Err(Bad::Unusable);
            }
            let info = fs::symlink_metadata(&entry)?;
            if info.is_dir() {
                walk(&entry, &format!("{prefix}{name}/"), depth + 1, sizes)?;
            } else if info.is_file() {
                sizes.insert(format!("{prefix}{name}"), info.len());
            } else {
                return Err(Bad::Unusable);
            }
        }
        Ok(())
    }
    let mut sizes = BTreeMap::new();
    walk(directory, "", 1, &mut sizes).ok()?;
    Some(sizes)
}

/// A skill too big to read that still lists the same files, sizes included, as the image's own
/// copy: Hermes ships some, and they are not the agent's work.
fn unchanged_bundled(relative: &str, directory: &Path) -> bool {
    let own = bundled_root().join(relative);
    if !is_dir(&own) {
        return false;
    }
    match listing(directory) {
        Some(sizes) => Some(sizes) == listing(&own),
        None => false,
    }
}

/// The latest change in a skill's tree, links not followed.
fn newest(directory: &Path, depth: usize) -> f64 {
    fn stamp(info: &fs::Metadata) -> f64 {
        info.mtime() as f64 + info.mtime_nsec() as f64 / 1e9
    }
    let attempt = || -> io::Result<f64> {
        let mut newest_change = stamp(&fs::symlink_metadata(directory)?);
        for entry in fs::read_dir(directory)? {
            let entry = entry?;
            if ignored(&entry.file_name().to_string_lossy()) {
                continue;
            }
            let info = fs::symlink_metadata(entry.path())?;
            newest_change = newest_change.max(stamp(&info));
            if depth < SKILL_MAX_DEPTH && info.is_dir() {
                newest_change = newest_change.max(newest(&entry.path(), depth + 1));
            }
        }
        Ok(newest_change)
    };
    // Changed while read; the skill is read, or skipped, after the others.
    attempt().unwrap_or(0.0)
}

fn as_map(files: &Files) -> BTreeMap<&str, &str> {
    files
        .iter()
        .map(|(name, text)| (name.as_str(), text.as_str()))
        .collect()
}

fn platform_copies() -> Result<Vec<Files>, io::Error> {
    if !is_dir(&platform_skills()) {
        return Ok(Vec::new());
    }
    let mut copies = Vec::new();
    for (_, directory) in skill_dirs(&platform_skills(), usize::MAX)? {
        match skill_files(&directory) {
            Ok(files) => copies.push(files),
            Err(Bad::Unusable) => continue,
            Err(Bad::Io(error)) => return Err(error),
        }
    }
    Ok(copies)
}

pub fn read() -> Result<i32, Fail> {
    let root = hermes_home().join("skills");
    let (mut count, mut skipped) = (0, 0);
    let platform = platform_copies()?;
    if is_dir(&root) {
        let mut found: Vec<(String, PathBuf, f64)> = skill_dirs(&root, SKILL_DIRS_MAX)?
            .into_iter()
            .map(|(relative, directory)| {
                let changed = newest(&directory, 1);
                (relative, directory, changed)
            })
            .collect();
        // Most recently changed first: skills drafted on earlier turns, read again every turn,
        // do not crowd out a new one.
        found.sort_by(|left, right| {
            right
                .2
                .partial_cmp(&left.2)
                .unwrap_or(std::cmp::Ordering::Equal)
        });
        for (relative, directory, _) in found {
            let files = match skill_files(&directory) {
                Ok(files) => files,
                Err(Bad::Unusable) => {
                    if !unchanged_bundled(&relative, &directory) {
                        skipped += 1;
                    }
                    continue;
                }
                Err(Bad::Io(error)) => return Err(error.into()),
            };
            // Copied from the image or the platform unchanged: not the agent's.
            let mine = as_map(&files);
            if bundled(&relative)?.is_some_and(|own| as_map(&own) == mine)
                || platform.iter().any(|copy| as_map(copy) == mine)
            {
                continue;
            }
            if count == SKILLS_MAX {
                skipped += 1;
                continue;
            }
            count += 1;
            let listed: Vec<Value> = files
                .iter()
                .map(|(name, text)| json!({"path": name, "content": text}))
                .collect();
            emit_object(json!({"type": "skill", "path": relative, "files": listed}));
        }
    }
    emit(
        "skills",
        vec![("count", json!(count)), ("skipped", json!(skipped))],
    );
    Ok(0)
}

fn read_only(path: &Path) -> io::Result<()> {
    for entry in fs::read_dir(path)?.collect::<Result<Vec<_>, _>>()? {
        let info = fs::symlink_metadata(entry.path())?;
        if info.is_dir() {
            read_only(&entry.path())?;
        } else if info.is_file() {
            let mode = if info.mode() & 0o111 != 0 {
                0o555
            } else {
                0o444
            };
            fs::set_permissions(entry.path(), fs::Permissions::from_mode(mode))?;
        } else {
            fs::remove_file(entry.path())?;
        }
    }
    fs::set_permissions(path, fs::Permissions::from_mode(0o555))
}

/// Hermes reads the platform skills as an external directory, whose real path it keeps: the
/// directory stays, its entries are replaced.
pub fn hydrate(staging: &str) -> Result<i32, Fail> {
    // The agent can replace .aurum itself: nothing is removed through a link.
    let hydrate = state_dir().join("hydrate");
    let staging = Path::new(staging);
    if !(is_dir(&state_dir()) && is_dir(&hydrate) && is_dir(staging))
        || abspath(staging).parent() != Some(abspath(&hydrate).as_path())
    {
        emit(
            "error",
            vec![("code", json!("hermes_skills_staging_invalid"))],
        );
        return Ok(3);
    }
    // Staging left by an earlier hydration that failed would fill the workspace.
    for entry in fs::read_dir(&hydrate)?.collect::<Result<Vec<_>, _>>()? {
        if abspath(&entry.path()) != abspath(staging) {
            remove(&entry.path())?;
        }
    }
    let target = platform_skills();
    if fs::symlink_metadata(&target).is_ok() && !is_dir(&target) {
        fs::remove_file(&target)?;
    }
    fs::DirBuilder::new()
        .recursive(true)
        .mode(0o755)
        .create(&target)?;
    for entry in fs::read_dir(&target)?.collect::<Result<Vec<_>, _>>()? {
        remove(&entry.path())?;
    }
    let mut names = Vec::new();
    for entry in fs::read_dir(staging)?.collect::<Result<Vec<_>, _>>()? {
        let name = entry.file_name().to_string_lossy().into_owned();
        if is_part(&name) && fs::symlink_metadata(entry.path())?.is_dir() {
            names.push(name);
        }
    }
    for name in &names {
        fs::rename(staging.join(name), target.join(name))?;
        read_only(&target.join(name))?;
    }
    remove(staging)?;
    emit("skills-hydrated", vec![("count", json!(names.len()))]);
    Ok(0)
}
