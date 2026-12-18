//! A small HTTP/1.1 client for Hermes's API server on 127.0.0.1: plain HTTP, one
//! request per connection, a body read as it arrives (the run events are a stream).

use std::io::{self, BufRead, BufReader, Read, Write};
use std::net::{TcpStream, ToSocketAddrs};
use std::time::Duration;

use serde_json::Value;

use crate::{api_base, api_key, Fail};

/// A response with a status below 400; a status of 400 or more is `Fail::Http`.
pub struct Response {
    pub status: u16,
    body: BufReader<Box<dyn Read>>,
}

struct Chunked<R: BufRead> {
    inner: R,
    left: usize,
    done: bool,
}

impl<R: BufRead> Read for Chunked<R> {
    fn read(&mut self, out: &mut [u8]) -> io::Result<usize> {
        if self.done || out.is_empty() {
            return Ok(0);
        }
        if self.left == 0 {
            let mut line = String::new();
            self.inner.read_line(&mut line)?;
            let size = line.trim().split(';').next().unwrap_or("");
            self.left = usize::from_str_radix(size, 16)
                .map_err(|_| io::Error::new(io::ErrorKind::InvalidData, "bad chunk size"))?;
            if self.left == 0 {
                self.done = true;
                return Ok(0);
            }
        }
        let take = out.len().min(self.left);
        let read = self.inner.read(&mut out[..take])?;
        if read == 0 {
            return Err(io::ErrorKind::UnexpectedEof.into());
        }
        self.left -= read;
        if self.left == 0 {
            let mut crlf = String::new();
            self.inner.read_line(&mut crlf)?;
        }
        Ok(read)
    }
}

impl Response {
    /// The next line without its newline, cut to `max` bytes (the rest of a longer line is read
    /// and dropped); `None` at the end of the body.
    pub fn read_line(&mut self, max: usize) -> io::Result<Option<Vec<u8>>> {
        let mut line = Vec::new();
        let mut seen = false;
        loop {
            let buffer = self.body.fill_buf()?;
            if buffer.is_empty() {
                break;
            }
            seen = true;
            let (used, ended) = match buffer.iter().position(|byte| *byte == b'\n') {
                Some(index) => (index + 1, true),
                None => (buffer.len(), false),
            };
            let room = max.saturating_sub(line.len());
            line.extend_from_slice(&buffer[..used.min(room)]);
            self.body.consume(used);
            if ended {
                break;
            }
        }
        if !seen {
            return Ok(None);
        }
        if line.last() == Some(&b'\n') {
            line.pop();
        }
        Ok(Some(line))
    }

    pub fn json(mut self) -> Result<Value, Fail> {
        let mut data = Vec::new();
        self.body.read_to_end(&mut data)?;
        Ok(serde_json::from_slice(&data)?)
    }
}

/// One request. `authorized` adds the API server's key from Hermes's config.
pub fn send(
    method: &str,
    path: &str,
    body: Option<&Value>,
    authorized: bool,
    timeout: Option<Duration>,
) -> Result<Response, Fail> {
    let base = api_base();
    let host = base
        .strip_prefix("http://")
        .ok_or_else(|| Fail::Value("only http is spoken".into()))?
        .trim_end_matches('/')
        .to_string();
    let target = if host.contains(':') {
        host.clone()
    } else {
        format!("{host}:80")
    };
    let address = target
        .to_socket_addrs()?
        .next()
        .ok_or_else(|| io::Error::new(io::ErrorKind::NotFound, "no address"))?;
    let mut stream = match timeout {
        Some(limit) => TcpStream::connect_timeout(&address, limit)?,
        None => TcpStream::connect(address)?,
    };
    stream.set_read_timeout(timeout)?;
    stream.set_write_timeout(timeout)?;

    let payload = match body {
        Some(value) => serde_json::to_vec(value)?,
        None => Vec::new(),
    };
    let mut head = format!("{method} {path} HTTP/1.1\r\nHost: {host}\r\nConnection: close\r\nAccept-Encoding: identity\r\n");
    if authorized {
        head.push_str(&format!("Authorization: Bearer {}\r\n", api_key()?));
    }
    head.push_str("Content-Type: application/json\r\n");
    if body.is_some() {
        head.push_str(&format!("Content-Length: {}\r\n", payload.len()));
    }
    head.push_str("\r\n");
    stream.write_all(head.as_bytes())?;
    stream.write_all(&payload)?;

    let mut reader = BufReader::new(stream);
    let mut status_line = String::new();
    reader.read_line(&mut status_line)?;
    let status: u16 = status_line
        .split_whitespace()
        .nth(1)
        .and_then(|code| code.parse().ok())
        .ok_or_else(|| Fail::Value("bad status line".into()))?;
    let (mut chunked, mut length) = (false, None);
    loop {
        let mut line = String::new();
        if reader.read_line(&mut line)? == 0 || line.trim().is_empty() {
            break;
        }
        if let Some((name, value)) = line.split_once(':') {
            let value = value.trim();
            match name.trim().to_ascii_lowercase().as_str() {
                "transfer-encoding" => chunked = value.to_ascii_lowercase().contains("chunked"),
                "content-length" => length = value.parse::<u64>().ok(),
                _ => {}
            }
        }
    }
    if status >= 400 {
        return Err(Fail::Http(status));
    }
    let body: Box<dyn Read> = if chunked {
        Box::new(Chunked {
            inner: reader,
            left: 0,
            done: false,
        })
    } else if let Some(length) = length {
        Box::new(reader.take(length))
    } else {
        Box::new(reader)
    };
    Ok(Response {
        status,
        body: BufReader::new(body),
    })
}
