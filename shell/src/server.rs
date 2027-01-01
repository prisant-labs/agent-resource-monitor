//! Starts the page's server and listens to it. It is the command that the tray program starts today.
//!
//! Nothing here ends a process. The server ends by itself when its input closes, also when this program is gone.

use std::io::{BufRead, BufReader};
use std::os::windows::process::CommandExt;
use std::process::{ChildStdin, Stdio};
use std::sync::mpsc::Sender;
use std::thread;

use crate::{names, Event};

const CREATE_NO_WINDOW: u32 = 0x0800_0000;

/// The address in a line of the server, if it is the one that names it. Only this PC itself is accepted.
pub fn address(line: &str) -> Option<&str> {
    let address = line.strip_prefix("The screen is at ")?.trim();
    address.starts_with("http://127.0.0.1:").then_some(address)
}

/// Start it, and tell where it is and when it has ended. Dropping what this returns closes its input.
pub fn start(tell: Sender<Event>) -> Result<ChildStdin, String> {
    let mut server = names::server()?
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped())
        .creation_flags(CREATE_NO_WINDOW)
        .spawn()
        .map_err(|e| e.to_string())?;
    let (input, output, errors) = (server.stdin.take(), server.stdout.take(), server.stderr.take());
    // Both are read to their end, because a full pipe would make the server wait.
    let errors = thread::spawn(move || lines(errors).filter(|line| !line.trim().is_empty()).last());
    thread::spawn(move || {
        for line in lines(output) {
            if let Some(address) = address(&line) {
                let _ = tell.send(Event::Ready(address.into()));
            }
        }
        let error = errors.join().ok().flatten().unwrap_or_default();
        let well = server.wait().is_ok_and(|code| code.success());
        let _ = tell.send(Event::Ended { well, error });
    });
    input.ok_or("The server has no input.".into())
}

fn lines(from: Option<impl std::io::Read>) -> impl Iterator<Item = String> {
    from.into_iter().flat_map(|from| {
        BufReader::new(from).split(b'\n').map_while(Result::ok).map(|line| String::from_utf8_lossy(&line).into_owned())
    })
}
