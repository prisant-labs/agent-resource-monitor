//! Starts the page's server and listens to it. It is the command that the tray program starts today.
//!
//! Nothing here ends a process. The server ends by itself when its input closes, also when this program is gone.

use std::io::{BufRead, BufReader};
use std::os::windows::process::CommandExt;
use std::process::{ChildStdin, Command, Stdio};
use std::sync::mpsc::{channel, Sender};
use std::thread;
use std::time::{Duration, Instant};

use tauri::Url;

use crate::Event;

pub const CREATE_NO_WINDOW: u32 = 0x0800_0000;

/// How long to wait for the last words of a server that has ended.
const LAST_WORDS: Duration = Duration::from_secs(1);

/// The address in a line of the server, if it is the one that names it.
///
/// The window then trusts this address, so nothing but the exact form counts: this PC itself, a port, and the token.
pub fn address(line: &str) -> Option<&str> {
    let text = line.strip_prefix("The screen is at ")?.trim();
    let url = Url::parse(text).ok()?;
    let token = url.fragment()?;
    let fits = !token.is_empty() && token.bytes().all(|b| b.is_ascii_alphanumeric() || b == b'-' || b == b'_');
    (fits && url.port()? != 0 && text == format!("http://127.0.0.1:{}/#{token}", url.port()?)).then_some(text)
}

/// Start it, and tell where it is and when it has ended. Dropping what this returns closes its input.
///
/// Each event carries the number of this start, because an older server can still have something to say.
pub fn start(mut command: Command, number: u32, tell: Sender<Event>) -> Result<ChildStdin, String> {
    let mut server = command
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped())
        .creation_flags(CREATE_NO_WINDOW)
        .spawn()
        .map_err(|e| e.to_string())?;
    let (input, output, errors) = (server.stdin.take(), server.stdout.take(), server.stderr.take());
    // Both are read to their end, because a full pipe would make the server wait.
    let (said, last) = channel();
    thread::spawn(move || {
        for line in lines(errors).filter(|line| !line.trim().is_empty()) {
            let _ = said.send(line);
        }
    });
    let ready = tell.clone();
    thread::spawn(move || {
        for line in lines(output) {
            if let Some(address) = address(&line) {
                let _ = ready.send(Event::Ready { number, address: address.into() });
            }
        }
    });
    // The end of the program counts, and not the end of its output. A program that it started can hold that open.
    thread::spawn(move || {
        let well = server.wait().is_ok_and(|code| code.success());
        let mut error = String::new();
        let until = Instant::now() + LAST_WORDS;
        while let Some(left) = until.checked_duration_since(Instant::now()) {
            let Ok(line) = last.recv_timeout(left) else { break };
            error = line;
        }
        let _ = tell.send(Event::Ended { number, well, error });
    });
    input.ok_or("The server has no input.".into())
}

fn lines(from: Option<impl std::io::Read>) -> impl Iterator<Item = String> {
    from.into_iter().flat_map(|from| {
        BufReader::new(from).split(b'\n').map_while(Result::ok).map(|line| String::from_utf8_lossy(&line).into_owned())
    })
}
