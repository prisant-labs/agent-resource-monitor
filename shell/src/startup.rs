//! The start at sign-in: one value in the user's own part of the registry.

use std::io::{Error, ErrorKind};

use winreg::enums::{HKEY_CURRENT_USER, KEY_QUERY_VALUE, KEY_SET_VALUE};
use winreg::RegKey;

use crate::decide::same_file;
use crate::names;

const RUN: &str = r"Software\Microsoft\Windows\CurrentVersion\Run";
/// Where Windows notes which of these programs a person turned off, in Task Manager or in Settings.
const ALLOWED: &str = r"Software\Microsoft\Windows\CurrentVersion\Explorer\StartupApproved\Run";

/// The value that starts a program without its window.
pub fn entry(program: &str) -> String {
    format!("\"{program}\" --quiet")
}

/// Whether a value starts this very program. One of an older copy in another folder does not.
pub fn starts(entry: &str, program: &str) -> bool {
    let entry = entry.trim_start();
    let named = match entry.strip_prefix('"') {
        Some(quoted) => quoted.split('"').next(),
        None => entry.split(" --").next(),
    };
    named.is_some_and(|named| same_file(named, program))
}

/// Whether Windows lets a program start. An odd first byte means that a person turned it off.
pub fn allowed(noted: Option<&[u8]>) -> bool {
    noted.and_then(|bytes| bytes.first()).is_none_or(|first| first % 2 == 0)
}

fn there<T>(read: Result<T, Error>) -> Result<Option<T>, String> {
    match read {
        Ok(value) => Ok(Some(value)),
        Err(e) if e.kind() == ErrorKind::NotFound => Ok(None),
        Err(e) => Err(e.to_string()),
    }
}

/// Whether the value names this program.
fn named(program: &str) -> Result<bool, String> {
    let key = there(RegKey::predef(HKEY_CURRENT_USER).open_subkey(RUN))?;
    let value = key.map(|key| there(key.get_value::<String, _>(names::NAME))).transpose()?.flatten();
    Ok(value.is_some_and(|value| starts(&value, program)))
}

/// Whether Windows starts this program at sign-in.
pub fn is_on(program: &str) -> Result<bool, String> {
    let key = there(RegKey::predef(HKEY_CURRENT_USER).open_subkey(ALLOWED))?;
    let noted = key.map(|key| there(key.get_raw_value(names::NAME))).transpose()?.flatten();
    Ok(named(program)? && allowed(noted.as_ref().map(|value| &*value.bytes)))
}

/// Add or remove the value. One that starts another program is never removed.
pub fn set(program: &str, on: bool) -> Result<(), String> {
    if !on && !named(program)? {
        return Ok(());
    }
    let (key, _) = RegKey::predef(HKEY_CURRENT_USER)
        .create_subkey_with_flags(RUN, KEY_QUERY_VALUE | KEY_SET_VALUE)
        .map_err(|e| e.to_string())?;
    if on { key.set_value(names::NAME, &entry(program)) } else { key.delete_value(names::NAME) }.map_err(|e| e.to_string())
}
