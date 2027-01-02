//! The one window. It is made when it is opened and destroyed when it is closed, never hidden.

use std::path::PathBuf;
use std::sync::atomic::{AtomicU32, Ordering};
use std::sync::{Mutex, PoisonError};

use tauri::webview::NewWindowResponse;
use serde_json::{json, Value};
use tauri::{AppHandle, Manager, PhysicalPosition, PhysicalSize, Url, WebviewUrl, WebviewWindow, WebviewWindowBuilder, Window};

use crate::{browsers, names};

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

/// The only place outside this PC that the page links to.
const PROJECT: &str = "/prisant-labs/agent-resource-monitor";

/// Whether a link may open in the default browser. Everything else is refused.
pub fn may_leave(to: &Url) -> bool {
    let project = to.path().strip_prefix(PROJECT).is_some_and(|rest| rest.is_empty() || rest.starts_with('/'));
    to.scheme() == "https" && to.host_str() == Some("github.com") && to.port().is_none() && to.username().is_empty() && to.password().is_none() && project
}

/// How large the window is at first, before the scale of the screen.
const SIZE: (f64, f64) = (1360.0, 860.0);

/// Where the window was and how large, in points of the screen, and whether it filled the screen.
#[derive(Clone, Copy, Debug, PartialEq)]
pub struct Frame {
    pub x: i32,
    pub y: i32,
    pub width: u32,
    pub height: u32,
    pub full: bool,
}

impl Frame {
    pub fn read(text: &str) -> Option<Self> {
        let kept: Value = serde_json::from_str(text).ok()?;
        let whole = |word: &str| kept.get(word)?.as_i64();
        let size = |word: &str| u32::try_from(whole(word)?).ok().filter(|size| (200..=20_000).contains(size));
        let at = |word: &str| i32::try_from(whole(word)?).ok();
        Some(Self { x: at("x")?, y: at("y")?, width: size("width")?, height: size("height")?, full: kept.get("full")?.as_bool()? })
    }

    pub fn text(&self) -> String {
        json!({"x": self.x, "y": self.y, "width": self.width, "height": self.height, "full": self.full}).to_string()
    }

    /// The same place on one of these screens, (x, y, width, height), or none when a person could not take the window by
    /// the middle of its title there. It gets no larger than the screen, because that one can be another than last time.
    pub fn on(&self, screens: &[(i32, i32, u32, u32)]) -> Option<Self> {
        let (x, y) = (i64::from(self.x) + i64::from(self.width) / 2, i64::from(self.y) + 15);
        let inside = |at: i64, from: i32, length: u32| (i64::from(from)..i64::from(from) + i64::from(length)).contains(&at);
        let &(left, top, width, height) = screens.iter().find(|&&(left, top, width, height)| inside(x, left, width) && inside(y, top, height))?;
        let mut frame = *self;
        if frame.width > width {
            (frame.x, frame.width) = (left, width);
        }
        if frame.height > height {
            (frame.y, frame.height) = (top, height);
        }
        Some(frame)
    }

    /// The usual size in the middle of a screen, for a window that was full from the beginning.
    pub fn usual(screen: (i32, i32, u32, u32), scale: f64) -> Self {
        let size = |points: f64, most: u32| ((points * scale) as u32).min(most);
        let (width, height) = (size(SIZE.0, screen.2), size(SIZE.1, screen.3));
        Self { x: screen.0 + (screen.2 - width) as i32 / 2, y: screen.1 + (screen.3 - height) as i32 / 2, width, height, full: false }
    }
}

fn kept() -> Option<PathBuf> {
    Some(names::home()?.join("window.json"))
}

fn last() -> Option<Frame> {
    Frame::read(&std::fs::read_to_string(kept()?).ok()?)
}

/// Remember where the window is, before it closes. A full window keeps the size that it had before.
pub fn remember(window: &Window) {
    if names::at().is_some() || window.is_minimized().unwrap_or(true) {
        return;
    }
    let (Ok(at), Ok(size), Ok(full)) = (window.outer_position(), window.inner_size(), window.is_maximized()) else { return };
    let usual = || {
        let screen = window.current_monitor().ok()??;
        Some(Frame::usual((screen.position().x, screen.position().y, screen.size().width, screen.size().height), screen.scale_factor()))
    };
    let frame = if full {
        let Some(before) = last().or_else(usual) else { return };
        Frame { full, ..before }
    } else {
        Frame { x: at.x, y: at.y, width: size.width, height: size.height, full }
    };
    if let Some(file) = kept() {
        let _ = std::fs::write(file, frame.text()); // without it, the window opens in the middle next time
    }
}

fn put_back(app: &AppHandle, window: &WebviewWindow, frame: Frame) -> tauri::Result<()> {
    let screens: Vec<_> = app.available_monitors()?.iter().map(|s| (s.position().x, s.position().y, s.size().width, s.size().height)).collect();
    if let Some(frame) = frame.on(&screens) {
        window.set_position(PhysicalPosition::new(frame.x, frame.y))?; // first, because another screen can have another scale
        window.set_size(PhysicalSize::new(frame.width, frame.height))?;
    }
    if frame.full { window.maximize() } else { Ok(()) }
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
        .inner_size(SIZE.0, SIZE.1)
        .incognito(true) // the address holds the token, so no history may keep it
        .additional_browser_args(&names::engine())
        .on_navigation(may_go)
        .on_new_window(|to, _| {
            if may_leave(&to) {
                std::thread::spawn(move || browsers::open(to.as_str(), None)); // not here, because it asks File Explorer
            }
            NewWindowResponse::Deny
        });
    window = match names::at() {
        Some((x, y)) => window.position(x, y).always_on_top(true).focused(false),
        None => window.center().visible(false), // until it is where it was
    };
    if let Some(folder) = names::engine_folder() {
        window = window.data_directory(folder);
    }
    let window = window.build().map_err(failed)?;
    if names::at().is_none() {
        if let Some(frame) = last() {
            let _ = put_back(app, &window, frame); // the middle of the screen is good enough
        }
        window.show().and_then(|()| window.set_focus()).map_err(failed)?;
    }
    current(app).map(|_| ()).ok_or("Windows did not make it. WebView2 may be missing or broken.".into())
}
