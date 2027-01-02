//! The Windows app: an icon in the tray, and a window with the page that a browser shows today.
//!
//! It holds no monitor logic and ends no process. The page cannot call it: no capability names an address,
//! and without one Tauri refuses every call. docs/safety-model.md says what it may do.

pub mod ask;
pub mod browsers;
pub mod commands;
pub mod decide;
pub mod here;
pub mod life;
pub mod log;
pub mod names;
pub mod recorder;
pub mod server;
pub mod setup;
pub mod startup;
mod tray;
pub mod window;

use std::process::{exit, ChildStdin};
use std::sync::mpsc::{channel, Receiver, RecvTimeoutError, Sender};
use std::time::{Duration, Instant};

use ask::complain;
use life::{Act, Life, Place};
use tauri::{AppHandle, RunEvent, WindowEvent};

/// How long to wait for the server, to start or to end. It may wait 90 seconds for a stop that is under way.
pub const PATIENCE: Duration = Duration::from_secs(100);

/// What happened. One thread hears all of it, one after the other.
pub enum Event {
    Open(Place),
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
    let arguments: Vec<String> = std::env::args().skip(1).collect();
    if let Some(command) = commands::named(&arguments, cfg!(feature = "test-copy")) {
        exit(commands::run(command));
    }
    if !has(&arguments, "--exit") && here::Here::new().is_ok_and(|here| setup::is_under_way(&here)) {
        log::write("not started, because a setup is under way");
        exit(0);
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
            if has(&arguments, "--exit") {
                let _ = second.send(Event::Leave);
            } else if !has(&arguments, "--quiet") {
                let _ = second.send(Event::Open(Place::Window));
            }
        }))
        .on_window_event(move |window, event| {
            match event {
                WindowEvent::CloseRequested { .. } => window::remember(window),
                WindowEvent::Destroyed => drop(closed.send(Event::WindowClosed(window.label().into()))),
                _ => {}
            }
        })
        .setup(move |app| {
            if has(&arguments, "--exit") {
                exit(0); // there was no app to tell
            }
            let quiet = has(&arguments, "--quiet");
            log::write(if quiet { "started by the sign-in" } else { "started by a person" });
            tray::make(app, tell.clone())?;
            if !quiet {
                let _ = tell.send(Event::Open(Place::Window));
            }
            let app = app.handle().clone();
            tray::change(&app, setup::start);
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
        Event::Open(place) => life.open_in(place.clone()),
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
    let mut told = false; // that the window has no engine
    loop {
        let event = match until {
            None => hear.recv().map_err(|_| RecvTimeoutError::Disconnected),
            Some(end) => hear.recv_timeout(end.saturating_duration_since(Instant::now())),
        };
        if let Ok(Event::Leave) = event {
            if let Some(window) = window::current(app) {
                window::remember(&window.as_ref().window());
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
        if matches!(act, Act::Show(_)) && !window::has_engine() {
            act = life.without_engine(act);
            if !std::mem::replace(&mut told, true) {
                complain("Windows has no WebView2 on this PC, and the window of this app needs it. The page opens in your browser instead.");
            }
        }
        if let Act::Show(address) = &act {
            if let Err(e) = window::show(app, address) {
                complain(&format!("The window could not be opened. {e}"));
                act = life.not_shown(window::current(app).is_some());
            }
        }
        match act {
            Act::Nothing | Act::Show(_) => {}
            Act::Browse(address, program) => {
                if let Err(why) = browsers::open(&address, program.as_deref()) {
                    complain(&format!("The browser could not be opened. {why}"));
                }
            }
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
                log::write("the page's server did not start in time and was given up");
                complain("The page's server did not start in time. Open tries it again.");
            }
            Act::Complain => {
                let said = if let Ok(Event::Ended { error, .. }) = event { error } else { String::new() };
                log::write("the page's server closed with an error");
                complain(&format!("The page's server closed with an error.\n\n{said}"));
            }
            Act::Exit => {
                log::write("ended");
                return app.exit(0);
            }
        }
        until = if life.waits() { until.or_else(|| Some(Instant::now() + PATIENCE)) } else { None };
    }
}
