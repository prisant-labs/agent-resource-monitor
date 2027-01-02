//! The browsers of this PC, and how one of them gets the page.

use std::path::{Path, PathBuf};
use std::process::{Command, Stdio};

use windows::core::{w, Interface, BSTR, PCWSTR};
use windows::Win32::System::Com::{CoCreateInstance, IDispatch, IServiceProvider, CLSCTX_LOCAL_SERVER};
use windows::Win32::System::Variant::VARIANT;
use windows::Win32::UI::Shell::{
    IShellBrowser, IShellDispatch2, IShellFolderViewDual, IShellWindows, SID_STopLevelBrowser, ShellExecuteW, ShellWindows, CSIDL_DESKTOP,
    SVGIO_BACKGROUND, SWC_DESKTOP, SWFO_NEEDDISPATCH,
};
use windows::Win32::UI::WindowsAndMessaging::SW_SHOWNORMAL;
use winreg::enums::{HKEY_CURRENT_USER, HKEY_LOCAL_MACHINE};
use winreg::RegKey;

use crate::recorder::{com, said};

/// The list of Windows has a name for each. The file name would not do, because Edge and Edge Beta are both msedge.exe.
const KNOWN: [(&str, &str); 4] = [
    ("Microsoft Edge", "Open in Edge"),
    ("Microsoft Edge Beta", "Open in Edge Beta"),
    ("Google Chrome", "Open in Chrome"),
    ("Mozilla Firefox", "Open in Firefox"),
];

#[derive(Debug, PartialEq)]
pub struct Browser {
    /// Its line in the menu.
    pub line: &'static str,
    pub program: PathBuf,
}

/// The lines of the menu, from what Windows lists: the name of each browser and the command that starts it.
pub fn lines(listed: &[(String, String)], exists: impl Fn(&Path) -> bool) -> Vec<Browser> {
    let program = |name: &str| {
        let commands = listed.iter().filter(|(of, _)| of == name).map(|(_, command)| PathBuf::from(command.trim().trim_matches('"')));
        commands.into_iter().find(|program| exists(program))
    };
    KNOWN.iter().filter_map(|(name, line)| Some(Browser { line, program: program(name)? })).collect()
}

/// The browsers of the menu that are installed.
pub fn installed() -> Vec<Browser> {
    let mut listed = vec![];
    for hive in [HKEY_CURRENT_USER, HKEY_LOCAL_MACHINE] {
        let Ok(list) = RegKey::predef(hive).open_subkey(r"SOFTWARE\Clients\StartMenuInternet") else { continue };
        for key in list.enum_keys().flatten() {
            let text = |key: &str| list.open_subkey(key).and_then(|key| key.get_value::<String, _>("")).ok();
            if let (Some(name), Some(command)) = (text(&key), text(&format!(r"{key}\shell\open\command"))) {
                listed.push((name, command));
            }
        }
    }
    lines(&listed, Path::is_file)
}

/// Open an address in this browser, or in the default one.
pub fn open(address: &str, program: Option<&Path>) -> Result<(), String> {
    let Some(program) = program else { return in_the_default(address) };
    let mut browser = Command::new(program);
    browser.arg(address).stdin(Stdio::null()).stdout(Stdio::null()).stderr(Stdio::null());
    browser.spawn().map(|_| ()).map_err(|e| e.to_string())
}

/// Let File Explorer open the address, as if a person had clicked it on the desktop.
///
/// Whatever runs below this app counts as the monitor, which has no Stop button. The four browsers of the menu are
/// known by their names and keep rows of their own. The default browser can be any program, so it must not start here.
fn in_the_default(address: &str) -> Result<(), String> {
    com();
    let nothing = VARIANT::default();
    // SAFETY: plain calls of interfaces that Windows made for this thread. `window` lives until its call is over.
    let asked = unsafe {
        (|| -> windows::core::Result<()> {
            let windows: IShellWindows = CoCreateInstance(&ShellWindows, None, CLSCTX_LOCAL_SERVER)?;
            let mut window = 0;
            let desktop = windows.FindWindowSW(&VARIANT::from(CSIDL_DESKTOP as i32), &nothing, SWC_DESKTOP, &mut window, SWFO_NEEDDISPATCH)?;
            let browser: IShellBrowser = desktop.cast::<IServiceProvider>()?.QueryService(&SID_STopLevelBrowser)?;
            let background: IDispatch = browser.QueryActiveShellView()?.GetItemObject(SVGIO_BACKGROUND)?;
            let shell: IShellDispatch2 = background.cast::<IShellFolderViewDual>()?.Application()?.cast()?;
            shell.ShellExecute(&BSTR::from(address), &nothing, &nothing, &nothing, &nothing)
        })()
    };
    if asked.is_ok() {
        return Ok(());
    }
    // File Explorer does not run. A page is then worth more than the right row in the list.
    let wide: Vec<u16> = address.encode_utf16().chain([0]).collect();
    // SAFETY: the text ends in a zero and lives until the call is over.
    let answer = unsafe { ShellExecuteW(None, w!("open"), PCWSTR(wide.as_ptr()), None, None, SW_SHOWNORMAL) };
    if answer.0 as usize > 32 { Ok(()) } else { Err(asked.map_err(said).unwrap_err()) }
}
