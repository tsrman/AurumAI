//! hermes-relay: the only interface skill-executor uses to talk to Hermes in its sandbox.
//!
//! The Rust twin of `hermes_relay.py`, for the image that has no CPython. It runs through
//! `docker exec`, so the sandbox opens no port to the platform. It speaks to Hermes's API
//! server on 127.0.0.1 and prints one JSON object per line. Everything Hermes says is data
//! for the caller to check, not trusted: the agent can stop the server and answer in its place.
//! The same tests (`scripts/tests/test_hermes_sandbox_image.py`) run against both.

mod files;
mod http;
mod skills;
mod state;

use std::fs;
use std::io::{self, Read, Write};
use std::net::{Shutdown, TcpStream};
use std::os::unix::fs::{DirBuilderExt, MetadataExt, OpenOptionsExt};
use std::path::{Path, PathBuf};
use std::process::ExitCode;
use std::time::{Duration, SystemTime, UNIX_EPOCH};

use serde_json::{json, Map, Value};
use sha2::{Digest, Sha256};

pub const MAX_LINE: usize = 256 * 1024;
const TERMINAL: &[&str] = &[
    "run.completed",
    "run.failed",
    "run.cancelled",
    "run.interrupted",
];
const ACTIVE: &[&str] = &["queued", "running", "waiting_for_approval"];
/// A run not yet settled: still active, or asked to stop.
const UNSETTLED: &[&str] = &["queued", "running", "waiting_for_approval", "stopping"];
/// Only runs started within the longest turn deadline, newest first, are asked about.
const RECENT_SECONDS: f64 = 86400.0;
const RECENT_RUNS: usize = 32;
const MEMORY_MAX_BYTES: usize = 32 * 1024;

/// What can go wrong; `main` reports it as the Python relay does.
#[derive(Debug)]
pub enum Fail {
    Http(u16),
    Io(io::Error),
    Key(String),
    Value(String),
}

impl From<io::Error> for Fail {
    fn from(error: io::Error) -> Self {
        Fail::Io(error)
    }
}

impl From<serde_json::Error> for Fail {
    fn from(error: serde_json::Error) -> Self {
        Fail::Value(error.to_string())
    }
}

fn env_or(name: &str, default: &str) -> String {
    std::env::var(name).unwrap_or_else(|_| default.to_string())
}

pub fn hermes_home() -> PathBuf {
    PathBuf::from(env_or("HERMES_HOME", "/workspace/.hermes"))
}

pub fn state_dir() -> PathBuf {
    PathBuf::from(env_or("HERMES_RELAY_STATE", "/workspace/.aurum"))
}

pub fn workspace() -> PathBuf {
    match std::env::var("HERMES_RELAY_WORKSPACE") {
        Ok(value) => PathBuf::from(value),
        Err(_) => hermes_home()
            .parent()
            .map(Path::to_path_buf)
            .unwrap_or_default(),
    }
}

pub fn api_base() -> String {
    env_or("HERMES_RELAY_API", "http://127.0.0.1:8642")
}

fn poll_seconds() -> f64 {
    env_or("HERMES_RELAY_POLL_SECONDS", "2")
        .parse()
        .unwrap_or(2.0)
}

pub fn emit(kind: &str, fields: Vec<(&str, Value)>) {
    let mut line = Map::new();
    line.insert("type".into(), json!(kind));
    for (name, value) in fields {
        line.insert(name.into(), value);
    }
    emit_object(Value::Object(line));
}

pub fn emit_object(line: Value) {
    let mut out = io::stdout().lock();
    let _ = writeln!(out, "{line}");
    let _ = out.flush();
}

pub fn api_key() -> Result<String, Fail> {
    let config: Value = serde_json::from_slice(&fs::read(hermes_home().join("config.yaml"))?)?;
    match config.pointer("/platforms/api_server/extra/key") {
        Some(Value::String(key)) => Ok(key.clone()),
        Some(other) => Ok(other.to_string()),
        None => Err(Fail::Key("key".into())),
    }
}

fn request(
    method: &str,
    path: &str,
    body: Option<&Value>,
    timeout: Option<Duration>,
) -> Result<http::Response, Fail> {
    http::send(
        method,
        path,
        body,
        true,
        Some(timeout.unwrap_or(Duration::from_secs(30))),
    )
}

/// A body that is read as it arrives: no timeout.
fn request_stream(method: &str, path: &str) -> Result<http::Response, Fail> {
    http::send(method, path, None, true, None)
}

pub fn write_atomic(path: &Path, text: &str) -> Result<(), Fail> {
    if let Some(parent) = path.parent() {
        fs::DirBuilder::new()
            .recursive(true)
            .mode(0o700)
            .create(parent)?;
    }
    let mut temporary = path.as_os_str().to_owned();
    temporary.push(format!(".{}.tmp", std::process::id()));
    let temporary = PathBuf::from(temporary);
    let mut out = fs::OpenOptions::new()
        .write(true)
        .create(true)
        .truncate(true)
        .mode(0o600)
        .open(&temporary)?;
    out.write_all(text.as_bytes())?;
    drop(out);
    fs::rename(&temporary, path)?;
    Ok(())
}

fn string_of(value: &Value) -> String {
    match value {
        Value::String(text) => text.clone(),
        other => other.to_string(),
    }
}

fn run_status(run_id: &str) -> Result<Value, Fail> {
    request("GET", &format!("/v1/runs/{run_id}"), None, None)?.json()
}

fn status_of(value: &Value) -> Option<&str> {
    value.get("status").and_then(Value::as_str)
}

/// Hermes hands a run's events to one subscriber, once, and drops the queue when that
/// subscriber leaves: a reattach finds no events (404), or a queue an earlier subscriber
/// still reads, so only keepalives arrive. Either way the run's status decides when it is over.
fn stream_events(run_id: &str) -> Result<(), Fail> {
    let mut stream = match request_stream("GET", &format!("/v1/runs/{run_id}/events")) {
        Ok(stream) => stream,
        Err(Fail::Http(404)) => return Ok(()),
        Err(other) => return Err(other),
    };
    while let Some(raw) = stream.read_line(MAX_LINE)? {
        let line = String::from_utf8_lossy(&raw).into_owned();
        if line == ": keepalive"
            && !status_of(&run_status(run_id)?).is_some_and(|s| UNSETTLED.contains(&s))
        {
            return Ok(());
        }
        let Some(data) = line.strip_prefix("data:") else {
            continue;
        };
        let Ok(event) = serde_json::from_str::<Value>(data) else {
            continue;
        };
        if event.is_object() {
            let ended = event
                .get("event")
                .and_then(Value::as_str)
                .is_some_and(|name| TERMINAL.contains(&name));
            emit("event", vec![("event", event)]);
            if ended {
                return Ok(());
            }
        }
    }
    Ok(())
}

fn follow(run_id: &str) -> Result<i32, Fail> {
    stream_events(run_id)?;
    let mut status = run_status(run_id)?;
    while status_of(&status).is_some_and(|s| UNSETTLED.contains(&s)) {
        std::thread::sleep(Duration::from_secs_f64(poll_seconds()));
        status = run_status(run_id)?;
    }
    emit(
        "result",
        vec![
            ("run_id", json!(run_id)),
            (
                "status",
                status.get("status").cloned().unwrap_or(Value::Null),
            ),
            (
                "output",
                status.get("output").cloned().unwrap_or(Value::Null),
            ),
            ("usage", status.get("usage").cloned().unwrap_or(Value::Null)),
        ],
    );
    Ok(0)
}

fn read_json_and_remove(path: &str) -> Result<Value, Fail> {
    let body = serde_json::from_slice(&fs::read(path)?)?;
    fs::remove_file(path)?;
    Ok(body)
}

fn require<'a>(body: &'a Value, name: &str) -> Result<&'a Value, Fail> {
    body.get(name).ok_or_else(|| Fail::Key(name.into()))
}

fn truthy(value: &Value) -> bool {
    match value {
        Value::Null => false,
        Value::Bool(flag) => *flag,
        Value::Number(number) => number.as_f64() != Some(0.0),
        Value::String(text) => !text.is_empty(),
        Value::Array(items) => !items.is_empty(),
        Value::Object(items) => !items.is_empty(),
    }
}

fn run(path: &str) -> Result<i32, Fail> {
    let body = read_json_and_remove(path)?;
    let key = string_of(require(&body, "key")?);
    let marker = state_dir()
        .join("runs")
        .join(format!("{:x}", Sha256::digest(key.as_bytes())));
    let run_id = match fs::read_to_string(&marker) {
        Ok(existing) => existing.trim().to_string(),
        Err(error) if error.kind() == io::ErrorKind::NotFound => {
            let mut payload = json!({"input": require(&body, "input")?, "session_id": require(&body, "session_id")?});
            if let Some(history) = body
                .get("conversation_history")
                .filter(|value| truthy(value))
            {
                payload["conversation_history"] = history.clone();
            }
            // The platform's notes on the sandbox, added to the system prompt for the run.
            if let Some(Value::String(notes)) = body.get("instructions") {
                if !notes.is_empty() {
                    payload["instructions"] = json!(notes);
                }
            }
            let started = request("POST", "/v1/runs", Some(&payload), None)?.json()?;
            let run_id = string_of(
                started
                    .get("run_id")
                    .ok_or_else(|| Fail::Key("run_id".into()))?,
            );
            // Hermes 0.19 does not replay Idempotency-Key; a retried activity finds this marker
            // and attaches to the run it already started.
            write_atomic(&marker, &run_id)?;
            run_id
        }
        Err(error) => return Err(error.into()),
    };
    emit("started", vec![("run_id", json!(run_id))]);
    follow(&run_id)
}

fn clarify(run_id: &str, path: &str) -> Result<i32, Fail> {
    let body = read_json_and_remove(path)?;
    let status = match request(
        "POST",
        &format!("/v1/runs/{run_id}/clarify"),
        Some(&body),
        None,
    ) {
        Ok(response) => response.status,
        // 409: the question was settled meanwhile (answered, timed out, run ended).
        Err(Fail::Http(code)) => code,
        Err(other) => return Err(other),
    };
    emit("clarify", vec![("status", json!(status))]);
    Ok(if status < 300 { 0 } else { 3 })
}

const MEMORY_FILES: &[(&str, &str)] = &[("memory", "MEMORY.md"), ("user", "USER.md")];

fn memory_write(path: &str) -> Result<i32, Fail> {
    let body = read_json_and_remove(path)?;
    let directory = hermes_home().join("memories");
    fs::DirBuilder::new()
        .recursive(true)
        .mode(0o700)
        .create(&directory)?;
    for (kind, name) in MEMORY_FILES {
        // A rename swaps the name itself, never a file a link points to.
        let text = match body.get(*kind) {
            Some(value) if truthy(value) => string_of(value),
            _ => String::new(),
        };
        write_atomic(&directory.join(name), &text)?;
    }
    emit("memory-written", vec![]);
    Ok(0)
}

fn read_memory(path: &Path) -> Value {
    let Ok(mut file) = fs::OpenOptions::new()
        .read(true)
        .custom_flags(libc::O_NOFOLLOW | libc::O_NONBLOCK)
        .open(path)
    else {
        return Value::Null;
    };
    match file.metadata() {
        Ok(info) if info.is_file() => {}
        _ => return Value::Null,
    }
    let mut data = Vec::new();
    if (&mut file)
        .take(MEMORY_MAX_BYTES as u64 + 1)
        .read_to_end(&mut data)
        .is_err()
        || data.len() > MEMORY_MAX_BYTES
    {
        return Value::Null;
    }
    match String::from_utf8(data) {
        Ok(text) => json!(text.replace('\0', "")),
        Err(_) => Value::Null,
    }
}

fn memory_read() -> Result<i32, Fail> {
    let directory = hermes_home().join("memories");
    emit(
        "memory",
        MEMORY_FILES
            .iter()
            .map(|(kind, name)| (*kind, read_memory(&directory.join(name))))
            .collect(),
    );
    Ok(0)
}

fn now() -> f64 {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map(|elapsed| elapsed.as_secs_f64())
        .unwrap_or(0.0)
}

fn mtime(info: &fs::Metadata) -> f64 {
    info.mtime() as f64 + info.mtime_nsec() as f64 / 1e9
}

fn active() -> Result<i32, Fail> {
    let mut markers = match fs::read_dir(state_dir().join("runs")) {
        Ok(entries) => {
            let mut markers = Vec::new();
            for entry in entries {
                let entry = entry?;
                markers.push((mtime(&fs::metadata(entry.path())?), entry.path()));
            }
            markers
        }
        Err(error) if error.kind() == io::ErrorKind::NotFound => Vec::new(),
        Err(error) => return Err(error.into()),
    };
    markers.sort_by(|left, right| {
        right
            .0
            .partial_cmp(&left.0)
            .unwrap_or(std::cmp::Ordering::Equal)
    });
    let mut found = Vec::new();
    for (modified, path) in markers.into_iter().take(RECENT_RUNS) {
        if now() - modified > RECENT_SECONDS {
            break;
        }
        let run_id = fs::read_to_string(path)?.trim().to_string();
        match request(
            "GET",
            &format!("/v1/runs/{run_id}"),
            None,
            Some(Duration::from_secs(10)),
        )
        .and_then(|response| response.json())
        {
            Ok(body) => {
                if status_of(&body).is_some_and(|status| ACTIVE.contains(&status)) {
                    found.push(json!(run_id));
                }
            }
            Err(Fail::Http(404)) => continue,
            Err(other) => return Err(other),
        }
    }
    emit("active", vec![("run_ids", Value::Array(found))]);
    Ok(0)
}

/// Pipe stdin to the app and the app to stdout, raw. Only loopback, and only an unprivileged
/// port: the stream never leaves the sandbox.
fn connect(port: &str) -> i32 {
    let Some(port) = port
        .chars()
        .all(|c| c.is_ascii_digit())
        .then(|| port.parse::<u32>().ok())
        .flatten()
        .filter(|p| (1024..=65535).contains(p))
    else {
        return 2;
    };
    let address = std::net::SocketAddr::from(([127, 0, 0, 1], port as u16));
    let Ok(app) = TcpStream::connect_timeout(&address, Duration::from_secs(5)) else {
        return 3;
    };
    let Ok(mut upstream) = app.try_clone() else {
        return 3;
    };
    std::thread::spawn(move || {
        let mut buffer = [0u8; 65536];
        let mut input = io::stdin().lock();
        loop {
            match input.read(&mut buffer) {
                Ok(0) | Err(_) => break,
                Ok(count) => {
                    if upstream.write_all(&buffer[..count]).is_err() {
                        break;
                    }
                }
            }
        }
        let _ = upstream.shutdown(Shutdown::Write);
    });
    let mut app = app;
    let mut out = io::stdout().lock();
    let mut buffer = [0u8; 65536];
    loop {
        match app.read(&mut buffer) {
            Ok(0) | Err(_) => break,
            Ok(count) => {
                if out
                    .write_all(&buffer[..count])
                    .and_then(|_| out.flush())
                    .is_err()
                {
                    break;
                }
            }
        }
    }
    0
}

fn health() -> i32 {
    match http::send("GET", "/health", None, false, Some(Duration::from_secs(3))) {
        Ok(response) if response.status == 200 => 0,
        _ => 1,
    }
}

fn dispatch(args: &[String]) -> Result<i32, Fail> {
    let command = args.first().map(String::as_str).unwrap_or("");
    let rest: Vec<&str> = args.iter().skip(1).map(String::as_str).collect();
    match (command, rest.as_slice()) {
        ("health", _) => Ok(health()),
        ("run", [path]) => run(path),
        ("events", [run_id]) => follow(run_id),
        ("clarify", [run_id, path]) => clarify(run_id, path),
        ("memory-write", [path]) => memory_write(path),
        ("memory-read", []) => memory_read(),
        ("skills-hydrate", [staging]) => skills::hydrate(staging),
        ("skills-read", []) => skills::read(),
        ("active", []) => active(),
        ("inputs-list", []) => files::inputs_list(),
        ("inputs-write", [staging]) => files::inputs_write(staging),
        ("connect", [port]) => Ok(connect(port)),
        ("file-read", [path]) => files::file_read(path),
        ("migrate-state", [path]) => state::migrate(path),
        ("stop", [run_id]) => {
            let stopped = request(
                "POST",
                &format!("/v1/runs/{run_id}/stop"),
                Some(&json!({})),
                None,
            )?
            .json()?;
            emit(
                "stopping",
                vec![(
                    "status",
                    stopped.get("status").cloned().unwrap_or(Value::Null),
                )],
            );
            Ok(0)
        }
        _ => {
            eprintln!("usage: hermes-relay health|run FILE|events RUN|stop RUN|clarify RUN FILE|memory-write FILE|memory-read|skills-read|skills-hydrate DIR|inputs-list|inputs-write DIR|connect PORT|file-read PATH|migrate-state DB|active");
            Ok(2)
        }
    }
}

fn main() -> ExitCode {
    let args: Vec<String> = std::env::args_os()
        .skip(1)
        .map(|arg| arg.to_string_lossy().into_owned())
        .collect();
    match dispatch(&args) {
        Ok(code) => ExitCode::from(code as u8),
        Err(Fail::Http(status)) => {
            emit("error", vec![("status", json!(status))]);
            ExitCode::from(1)
        }
        Err(failure) => {
            let reason = match failure {
                Fail::Io(error) if error.kind() == io::ErrorKind::NotFound => "FileNotFoundError",
                Fail::Io(error) if error.kind() == io::ErrorKind::PermissionDenied => {
                    "PermissionError"
                }
                Fail::Io(_) => "OSError",
                Fail::Key(_) => "KeyError",
                _ => "ValueError",
            };
            emit("error", vec![("reason", json!(reason))]);
            ExitCode::from(1)
        }
    }
}
