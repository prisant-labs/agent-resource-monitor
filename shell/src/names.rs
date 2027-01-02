//! What this copy is called in Windows, and where it finds its parts.
//!
//! The product's name, the identifier and everything that Tauri makes from them are in tauri.conf.json, and in
//! tauri.test.conf.json for the test copy. Nothing that a test registers may have a name of the installed copy.

use std::path::PathBuf;
use std::process::Command;

/// The start options of the window's engine, chosen by what scripts/measure-app.py measured.
///
/// - Naming any replaces Tauri's own three features, so they are here again. Only the last list of features counts.
/// - Without the graphics card the engine needs about 115 MB less, and scrolling takes no more processor time.
/// - The next four keep it from asking Microsoft's servers for anything. The last two make sure of it: every name
///   and address but this PC's own leads nowhere, and it looks for no proxy.
pub const ENGINE: &str = concat!(
    "--disable-features=msWebOOUI,msPdfOOUI,msSmartScreenProtection",
    " --disable-gpu",
    " --disable-background-networking --disable-component-update --disable-sync --no-first-run",
    " --host-resolver-rules=\"MAP * ~NOTFOUND , EXCLUDE 127.0.0.1\" --no-proxy-server"
);

/// WebView2 also takes its start options, its program and its folder from the environment, before those of `ENGINE`.
/// A debugging port from there would show the page with its token to every program of this PC.
pub fn forget_settings_of_the_engine() {
    for (name, _) in std::env::vars_os() {
        if name.to_string_lossy().to_ascii_uppercase().starts_with("WEBVIEW2_") {
            std::env::remove_var(name);
        }
    }
}

#[cfg(not(feature = "test-copy"))]
mod copy {
    use super::*;

    /// The name of the product, as tauri.conf.json has it. The entry for the start at sign-in has it too.
    pub const NAME: &str = "Agent Resource Monitor";

    /// What a setup file or an uninstaller of this copy holds while it runs. shell/windows/hooks.nsh makes it.
    pub const SETUP: &str = r"Local\com.prisantlabs.agent-resource-monitor.setup";

    /// How today's tray program starts with Windows, in the Startup folder. tray/Tray.cs makes it.
    pub const SHORTCUT: Option<&str> = Some("Agent Resource Monitor.lnk");

    /// The recorder's scheduled task, the one that scripts/register-task.ps1 and tray/Tray.cs name.
    pub const TASK: &str = "AgentResourceMonitor-Collector";

    pub fn may_start() -> Result<(), String> {
        Ok(())
    }

    /// The history folder, found as agent_resource_monitor/paths.py does.
    pub fn home() -> Option<PathBuf> {
        let given = |name| std::env::var_os(name).filter(|folder| !folder.is_empty()).map(PathBuf::from);
        given("AGENT_RESOURCE_MONITOR_HOME").or_else(|| Some(given("USERPROFILE")?.join(".agent-resource-monitor")))
    }

    /// The history folder that the recorder's task names. None is the usual one.
    pub fn own_home() -> Option<PathBuf> {
        None
    }

    /// The page's server, with the Python beside this program.
    pub fn server() -> Result<Command, String> {
        let here = std::env::current_exe().map_err(|e| e.to_string())?;
        let folder = here.parent().ok_or("This program is in no folder.")?;
        let mut python = Command::new(folder.join("python").join("python.exe"));
        python.current_dir(folder);
        python.args(["-B", "-u", "-m", "agent_resource_monitor", "screen", "--no-browser", "--until-input-closes"]);
        Ok(python)
    }

    pub fn engine() -> String {
        ENGINE.into()
    }

    /// Where the engine keeps its files. None is Tauri's own place, named after the identifier.
    pub fn engine_folder() -> Option<PathBuf> {
        None
    }

    /// A test places the window. Otherwise it opens in the middle of the screen.
    pub fn at() -> Option<(f64, f64)> {
        None
    }

    pub fn number() -> Option<String> {
        None
    }
}

/// The test copy takes everything from its environment, and registers nothing under a name of the installed copy.
#[cfg(feature = "test-copy")]
mod copy {
    use super::*;
    use std::env::{var, var_os};

    pub const NAME: &str = "Agent Resource Monitor Test";
    pub const SETUP: &str = r"Local\com.prisantlabs.agent-resource-monitor.test.setup";
    pub const SHORTCUT: Option<&str> = None;
    pub const TASK: &str = "AgentResourceMonitor-Test";

    pub fn home() -> Option<PathBuf> {
        var_os("AGENT_RESOURCE_MONITOR_HOME").filter(|folder| !folder.is_empty()).map(PathBuf::from)
    }

    pub fn may_start() -> Result<(), String> {
        home().map(|_| ()).ok_or("The test copy needs a history folder of its own, in AGENT_RESOURCE_MONITOR_HOME.".into())
    }

    pub fn own_home() -> Option<PathBuf> {
        home()
    }

    /// What a person would answer to every question.
    pub fn answer() -> bool {
        var("AGENT_RESOURCE_MONITOR_TEST_ANSWER").is_ok_and(|answer| answer == "yes")
    }

    /// The program and its arguments, as a list in JSON.
    pub fn server() -> Result<Command, String> {
        let text = var("AGENT_RESOURCE_MONITOR_TEST_SERVER").map_err(|e| format!("AGENT_RESOURCE_MONITOR_TEST_SERVER: {e}"))?;
        let parts: Vec<String> = serde_json::from_str(&text).map_err(|e| e.to_string())?;
        let (program, arguments) = parts.split_first().ok_or("An empty command.")?;
        let mut command = Command::new(program);
        command.args(arguments);
        Ok(command)
    }

    /// Other start options to measure, and the engine's debugging port.
    pub fn engine() -> String {
        let options = var("AGENT_RESOURCE_MONITOR_TEST_ENGINE").unwrap_or_else(|_| ENGINE.into());
        match var("AGENT_RESOURCE_MONITOR_TEST_PORT") {
            Ok(port) => format!("{options} --remote-debugging-port={port}"),
            Err(_) => options,
        }
    }

    pub fn engine_folder() -> Option<PathBuf> {
        home().map(|folder| folder.join("window"))
    }

    /// Where the window opens, as "x,y". It then stays above the others, because a covered window draws nothing,
    /// and it does not take the keyboard from the person at this PC.
    pub fn at() -> Option<(f64, f64)> {
        let text = var("AGENT_RESOURCE_MONITOR_TEST_AT").ok()?;
        let (x, y) = text.split_once(',')?;
        Some((x.parse().ok()?, y.parse().ok()?))
    }

    /// Goes to the end of the identifier, so that several test copies can be measured side by side.
    pub fn number() -> Option<String> {
        var("AGENT_RESOURCE_MONITOR_TEST_NUMBER").ok()
    }
}

pub use copy::*;
