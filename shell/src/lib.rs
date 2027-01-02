//! The Windows app: an icon in the tray, and a window with the page that a browser shows today.
//!
//! It holds no monitor logic and ends no process. The page cannot call it: no capability names an address,
//! and without one Tauri refuses every call. docs/safety-model.md says what it may do.

pub mod life;
pub mod names;
pub mod server;
mod tray;
pub mod window;

use std::process::{exit, ChildStdin};
use std::sync::mpsc::{channel, Receiver, RecvTimeoutError, Sender};
use std::time::{Duration, Instant};

use life::{Act, Life};
use tauri::{AppHandle, RunEvent, WindowEvent};

/// How long to wait for the server, to start or to end. It may wait 90 seconds for a stop that is under way.
const PATIENCE: Duration = Duration::from_secs(100);

/// What happened. One thread hears all of it, one after the other.
pub enum Event {
    Open,
    Leave,
    /// The server says where it is. The number is that of its start.
    Ready { number: u32, address: String },
    Ended { number: u32, well: bool, error: String },
    /// The window of this name is gone.
    WindowClosed(String),
}

pub fn run() {
    names::forget_settings_of_the_engine(); // first, while there is one thread and no engine
    if let Err(why) = names::may_start() {
        eprintln!("{why}");
        exit(2);
    }
    // A thread that failed would leave an icon that answers nothing. The server sees the end of its input and closes.
    std::panic::set_hook(Box::new(|what| {
        eprintln!("{what}");
        exit(101);
    }));
    let mut context: tauri::Context<tauri::Wry> = tauri::generate_context!();
    if let Some(number) = names::number() {
        context.config_mut().identifier.push_str(&format!(".n{number}"));
    }
    let (tell, hear) = channel();
    let (second, closed) = (tell.clone(), tell.clone());
    let app = tauri::Builder::default()
        // The first plugin, so that a second start ends before it does anything.
        .plugin(tauri_plugin_single_instance::init(move |_, arguments, _| {
            if cfg!(feature = "test-copy") && has(&arguments, "--exit") {
                let _ = second.send(Event::Leave);
            } else if !has(&arguments, "--quiet") {
                let _ = second.send(Event::Open);
            }
        }))
        .on_window_event(move |window, event| {
            if matches!(event, WindowEvent::Destroyed) {
                let _ = closed.send(Event::WindowClosed(window.label().into()));
            }
        })
        .setup(move |app| {
            tray::make(app, tell.clone())?;
            if !has(&std::env::args().collect::<Vec<_>>(), "--quiet") {
                let _ = tell.send(Event::Open);
            }
            let app = app.handle().clone();
            std::thread::spawn(move || work(&app, hear, tell)); // not here: a window made in an event handler can hang
            Ok(())
        })
        .build(context);
    match app {
        Ok(app) => app.run(|_, event| {
            if let RunEvent::ExitRequested { code: None, api, .. } = event {
                api.prevent_exit(); // the last window closed, and the icon stays
            }
        }),
        Err(e) => complain(&format!("The app could not start. {e}")),
    }
}

fn has(arguments: &[String], word: &str) -> bool {
    arguments.iter().any(|a| a == word)
}

/// What to do after an event. number: the start of the server that counts. What an older one says does not.
pub fn next(life: &mut Life, event: &Event, number: u32) -> Act {
    match event {
        Event::Open => life.open(),
        Event::Leave => life.leave(),
        Event::WindowClosed(label) if window::counts(label) => life.window_closed(),
        Event::Ready { number: of, address } if *of == number => life.ready(address.clone()),
        Event::Ended { number: of, well, .. } if *of == number => {
            window::trust(None);
            life.ended(*well)
        }
        Event::WindowClosed(_) | Event::Ready { .. } | Event::Ended { .. } => Act::Nothing,
    }
}

/// Do what has to be done after each event, until Exit.
fn work(app: &AppHandle, hear: Receiver<Event>, tell: Sender<Event>) {
    let mut life = Life::default();
    let mut input: Option<ChildStdin> = None;
    let mut number = 0; // of the last start of the server
    let mut until: Option<Instant> = None; // when to stop waiting for the server
    loop {
        let event = match until {
            None => hear.recv().map_err(|_| RecvTimeoutError::Disconnected),
            Some(end) => hear.recv_timeout(end.saturating_duration_since(Instant::now())),
        };
        if let Ok(Event::Leave) = event {
            if let Some(window) = window::current(app) {
                let _ = window.destroy();
            }
        }
        let mut act = match &event {
            Ok(event) => next(&mut life, event, number),
            Err(RecvTimeoutError::Timeout) => {
                until = None;
                number += 1; // whatever this server still says is for nobody
                window::trust(None);
                life.late()
            }
            Err(RecvTimeoutError::Disconnected) => Act::Exit,
        };
        if let Act::Show(address) = &act {
            if let Err(e) = window::show(app, address) {
                complain(&format!("The window could not be opened. {e}"));
                act = life.not_shown(window::current(app).is_some());
            }
        }
        match act {
            Act::Nothing | Act::Show(_) => {}
            Act::StartServer => {
                number += 1;
                until = None;
                match names::server().and_then(|command| server::start(command, number, tell.clone())) {
                    Ok(pipe) => input = Some(pipe),
                    Err(error) => {
                        let _ = tell.send(Event::Ended { number, well: false, error });
                    }
                }
            }
            Act::CloseInput => {
                until = None;
                drop(input.take());
            }
            Act::GiveUp => {
                drop(input.take());
                complain("The page's server did not start in time. Open tries it again.");
            }
            Act::Complain => {
                let said = if let Ok(Event::Ended { error, .. }) = event { error } else { String::new() };
                complain(&format!("The page's server closed with an error.\n\n{said}"));
            }
            Act::Exit => return app.exit(0),
        }
        until = if life.waits() { until.or_else(|| Some(Instant::now() + PATIENCE)) } else { None };
    }
}

/// Show a message, without waiting for its answer. The test copy only writes it, so that no test waits for a click.
fn complain(text: &str) {
    eprintln!("{text}");
    #[cfg(not(feature = "test-copy"))]
    {
        #[link(name = "user32")]
        extern "system" {
            fn MessageBoxW(owner: isize, text: *const u16, title: *const u16, kind: u32) -> i32;
        }
        let wide = |s: &str| s.encode_utf16().chain([0]).collect::<Vec<u16>>();
        let (text, title) = (wide(text), wide("Agent Resource Monitor"));
        // SAFETY: both texts end in a zero and live until the box is closed. 0x30 is the sign for a warning.
        let _ = std::thread::spawn(move || unsafe { MessageBoxW(0, text.as_ptr(), title.as_ptr(), 0x30) });
    }
}
