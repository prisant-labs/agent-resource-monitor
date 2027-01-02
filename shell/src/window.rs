//! The one window. It is made when it is opened and destroyed when it is closed, never hidden.

use std::sync::atomic::{AtomicU32, Ordering};
use std::sync::{Mutex, PoisonError};

use tauri::webview::NewWindowResponse;
use tauri::{AppHandle, Manager, Url, WebviewUrl, WebviewWindow, WebviewWindowBuilder};

use crate::names;

/// The number of the last window that was made. Each one has a name of its own, because Tauri keeps the name of one that
/// Windows could not make, and because an old window can still say that it was closed after a new one was made.
static NUMBER: AtomicU32 = AtomicU32::new(0);

fn name(number: u32) -> String {
    format!("page-{number}")
}

/// The name for a new window. From here on, no older one counts.
pub fn next_name() -> String {
    name(NUMBER.fetch_add(1, Ordering::SeqCst) + 1)
}

/// Whether this is the name of the last window that was made.
pub fn counts(label: &str) -> bool {
    label == name(NUMBER.load(Ordering::SeqCst))
}

/// The window, if it is really there.
///
/// Tauri makes a window later and only logs when Windows refuses, so a window that it knows may not exist. Only a
/// question that needs an answer shows it.
pub fn current(app: &AppHandle) -> Option<WebviewWindow> {
    app.get_webview_window(&name(NUMBER.load(Ordering::SeqCst))).filter(|window| window.is_visible().is_ok())
}

/// Whether Windows has the engine that draws the window.
pub fn has_engine() -> bool {
    tauri::webview_version().is_ok()
}

/// The server whose page the window may show.
static SERVER: Mutex<Option<Url>> = Mutex::new(None);

/// Whether an address belongs to the page's server: the same scheme, host and port, and no name or password in it.
pub fn belongs(address: &Url, server: &Url) -> bool {
    address.scheme() == "http" && address.origin() == server.origin() && address.username().is_empty() && address.password().is_none()
}

/// Whether the window may go to an address now.
pub fn may_go(to: &Url) -> bool {
    SERVER.lock().unwrap_or_else(PoisonError::into_inner).as_ref().is_some_and(|server| belongs(to, server))
}

/// Trust this server, or none. Once a server has ended, any program of this PC can get its port.
pub fn trust(server: Option<Url>) -> Option<Url> {
    std::mem::replace(&mut *SERVER.lock().unwrap_or_else(PoisonError::into_inner), server)
}

/// Open the window at the server's page, or bring it to the front.
pub fn show(app: &AppHandle, address: &str) -> Result<(), String> {
    let address = Url::parse(address).map_err(|e| e.to_string())?;
    let before = trust(Some(address.clone()));
    let failed = |e: tauri::Error| e.to_string();
    if let Some(window) = current(app) {
        if before.as_ref() != Some(&address) {
            window.navigate(address).map_err(failed)?; // its server had ended, and this is a new one
        }
        window.unminimize().map_err(failed)?;
        return window.set_focus().map_err(failed);
    }
    let mut window = WebviewWindowBuilder::new(app, next_name(), WebviewUrl::External(address))
        .title(app.config().product_name.clone().unwrap_or_default())
        .inner_size(1360.0, 860.0)
        .incognito(true) // the address holds the token, so no history may keep it
        .additional_browser_args(&names::engine())
        .on_navigation(may_go)
        .on_new_window(|_, _| NewWindowResponse::Deny);
    window = match names::at() {
        Some((x, y)) => window.position(x, y).always_on_top(true).focused(false),
        None => window.center(),
    };
    if let Some(folder) = names::engine_folder() {
        window = window.data_directory(folder);
    }
    window.build().map_err(failed)?;
    current(app).map(|_| ()).ok_or("Windows did not make it. WebView2 may be missing or broken.".into())
}
