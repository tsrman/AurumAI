//! The session database of a workspace Hermes Agent wrote (`migrate-state`).

use std::fs;
use std::path::Path;
use std::process::{Command, Stdio};
use std::time::Duration;

use rusqlite::backup::Backup;
use rusqlite::Connection;

use crate::Fail;

impl From<rusqlite::Error> for Fail {
    fn from(error: rusqlite::Error) -> Self {
        Fail::Value(error.to_string())
    }
}

/// For hsr only. It opens the schema 32 database Hermes Agent wrote read-only, so every run of
/// such a workspace would fail: its own command writes a migrated copy, which takes the
/// database's place. The original stays as `state.db.v32`.
pub fn migrate(path: &str) -> Result<i32, Fail> {
    let source = Connection::open(path)?;
    let version: i64 =
        source.query_row("SELECT version FROM schema_version", [], |row| row.get(0))?;
    if version != 32 {
        return Ok(0);
    }
    let copy = format!("{path}.migrated");
    if Path::new(&copy).exists() {
        fs::remove_file(&copy)?;
    }
    let migrated = Command::new("hermes")
        .args(["sessions", "migrate", "--output", &copy])
        .stdout(Stdio::null())
        .status()?;
    if !migrated.success() {
        if Path::new(&copy).exists() {
            fs::remove_file(&copy)?;
        }
        return Ok(1);
    }
    let mut original = Connection::open(format!("{path}.v32"))?;
    Backup::new(&source, &mut original)?.run_to_completion(1024, Duration::ZERO, None)?;
    original.close().map_err(|(_, error)| error)?;
    // Leaves no write-ahead log that SQLite could apply to the new database.
    source.query_row("PRAGMA journal_mode=DELETE", [], |row| {
        row.get::<_, String>(0)
    })?;
    source.close().map_err(|(_, error)| error)?;
    fs::rename(&copy, path)?;
    Ok(0)
}
