//! `app.log` beside the history: one line for each start and exit of the app, and for what went wrong.
//!
//! It may never hold a title, a folder of a session or a command line. What a server said before it ended is
//! therefore shown to the person and not written here.

use std::fs;
use std::io::Write;

use crate::{names, recorder};

const LIMIT: usize = 512 * 1024;

/// The newer half of a log that has grown too long, from the start of a line on.
pub fn cut(text: &str, limit: usize) -> &str {
    if text.len() <= limit {
        return text;
    }
    let from = text.len() - limit / 2;
    let bytes = &text.as_bytes()[from..];
    bytes.iter().position(|&b| b == b'\n').map_or("", |at| &text[from + at + 1..])
}

/// Add one line. A log that cannot be written is no reason to stop.
pub fn write(what: &str) {
    let Some(home) = names::home() else { return };
    let _ = fs::create_dir_all(&home);
    let file = home.join("app.log");
    if fs::metadata(&file).is_ok_and(|found| found.len() > LIMIT as u64) {
        if let Ok(bytes) = fs::read(&file) {
            let _ = fs::write(&file, cut(&String::from_utf8_lossy(&bytes), LIMIT));
        }
    }
    if let Ok(mut file) = fs::OpenOptions::new().create(true).append(true).open(file) {
        // In one piece, because a command of the setup file can write at the same moment.
        let _ = file.write_all(format!("{} {} {what}\n", recorder::clock(), env!("CARGO_PKG_VERSION")).as_bytes());
    }
}
