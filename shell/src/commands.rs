//! What the setup file starts this program for. None of these shows the icon.

use serde_json::json;

use crate::here::Here;
use crate::setup::{self, World};
use crate::{ask, decide, log, recorder};

#[derive(Debug, PartialEq)]
pub enum Command {
    BeforeUpdate { silent: bool },
    Setup { silent: bool },
    BeforeUninstall { update: bool, silent: bool },
    Quit,
    /// The switches, for tests that cannot click. In the test copy only.
    Record(bool),
    Startup(bool),
    Status,
}

/// The command that these arguments name, if they name one. test: whether this is the test copy.
pub fn named(arguments: &[String], test: bool) -> Option<Command> {
    let has = |word: &str| arguments.iter().any(|argument| argument == word);
    let word = |at: usize| arguments.get(at).map(String::as_str);
    let silent = has("--silent");
    match (word(0)?, word(1)) {
        ("before-update", _) => Some(Command::BeforeUpdate { silent }),
        ("setup", _) => Some(Command::Setup { silent }),
        ("before-uninstall", _) => Some(Command::BeforeUninstall { update: has("--update"), silent }),
        ("quit", _) => Some(Command::Quit),
        ("recorder", Some(state @ ("on" | "off"))) if test => Some(Command::Record(state == "on")),
        ("startup", Some(state @ ("on" | "off"))) if test => Some(Command::Startup(state == "on")),
        ("status", _) if test => Some(Command::Status),
        _ => None,
    }
}

/// The exit code for the uninstaller when a person chose to keep this copy.
pub const STAY: i32 = 3;

/// Carry it out. Returns the exit code, which setup looks at.
pub fn run(command: Command) -> i32 {
    let (name, quiet) = match command {
        Command::BeforeUpdate { silent } => ("before-update", silent),
        Command::Setup { silent } => ("setup", silent),
        Command::BeforeUninstall { .. } => ("before-uninstall", true), // it has asked already, and the uninstaller goes on
        Command::Quit => ("quit", true),
        Command::Record(_) | Command::Startup(_) | Command::Status => ("test", true),
    };
    let mut stays = false;
    let done = Here::new().and_then(|here| match command {
        Command::BeforeUpdate { .. } => setup::before_update(&here),
        Command::Setup { silent } => setup::setup(&here, silent),
        Command::BeforeUninstall { update, silent } => setup::before_uninstall(&here, update, silent).map(|go_on| stays = !go_on),
        Command::Quit => here.tell_to_exit(),
        Command::Record(on) => setup::record(&here, on),
        Command::Startup(on) => setup::set_startup(&here, on),
        Command::Status => status(&here),
    });
    match done {
        Ok(()) => {
            log::write(&format!("{name}: {}", if stays { "called off" } else { "done" }));
            if stays { STAY } else { 0 }
        }
        Err(why) => {
            log::write(&format!("{name}: {why}"));
            eprintln!("{why}");
            if !quiet {
                ask::tell(&why);
            }
            1
        }
    }
}

fn status(here: &Here) -> Result<(), String> {
    let task = here.task()?;
    let whose = match decide::whose(task.as_ref(), &here.ours()) {
        decide::Whose::Nobody => "nobody",
        decide::Whose::Ours => "ours",
        decide::Whose::Other(_) => "other",
    };
    let definition = if task.is_some() { recorder::definition()? } else { String::new() };
    println!("{}", json!({"whose": whose, "recording": task.is_some_and(|task| task.on), "startup": here.startup()?, "definition": definition}));
    Ok(())
}
