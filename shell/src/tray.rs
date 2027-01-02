//! The icon in the tray, and its menu.

use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::mpsc::Sender;
use std::thread;

use tauri::image::Image;
use tauri::menu::{CheckMenuItem, Menu, MenuItem, PredefinedMenuItem};
use tauri::tray::{MouseButton, MouseButtonState, TrayIconBuilder, TrayIconEvent};
use tauri::{App, AppHandle, Manager, Wry};

use crate::here::Here;
use crate::life::Place;
use crate::setup::{self, World};
use crate::{ask, browsers, decide, log, names, recorder, startup, Event};

const ICON: &str = "tray";
const VERSION: &str = env!("CARGO_PKG_VERSION");

/// What changes with the switches.
struct Parts {
    record: CheckMenuItem<Wry>,
    startup: CheckMenuItem<Wry>,
    /// The icon while recording is on, and while it is off.
    icons: Option<[Image<'static>; 2]>,
}

pub fn make(app: &App, tell: Sender<Event>) -> tauri::Result<()> {
    let browsers = browsers::installed();
    let menu = Menu::new(app)?;
    menu.append(&MenuItem::with_id(app, "open", "Open", true, None::<&str>)?)?;
    for (number, browser) in browsers.iter().enumerate() {
        menu.append(&MenuItem::with_id(app, format!("browser-{number}"), browser.line, true, None::<&str>)?)?;
    }
    let record = CheckMenuItem::with_id(app, "record", "Record history", true, false, None::<&str>)?;
    let startup = CheckMenuItem::with_id(app, "startup", "Start with Windows", true, false, None::<&str>)?;
    let version = MenuItem::with_id(app, "version", format!("Version {VERSION}"), false, None::<&str>)?;
    let exit = MenuItem::with_id(app, "exit", "Exit", true, None::<&str>)?;
    let line = || PredefinedMenuItem::separator(app);
    menu.append_items(&[&line()?, &record, &startup, &line()?, &version, &exit])?;

    let icons = app.default_window_icon().map(|icon| {
        let gray = Image::new_owned(decide::gray(icon.rgba()), icon.width(), icon.height());
        [icon.clone().to_owned(), gray]
    });
    let clicked = tell.clone();
    let mut icon = TrayIconBuilder::with_id(ICON)
        .menu(&menu)
        .show_menu_on_left_click(false)
        .on_menu_event(move |app, chosen| {
            let open = |place| drop(tell.send(Event::Open(place)));
            match chosen.id().as_ref() {
                "open" => open(Place::Window),
                "exit" => drop(tell.send(Event::Leave)),
                // Windows has already drawn the new state, so it is what the person wants.
                "record" => {
                    let on = app.state::<Parts>().record.is_checked().unwrap_or_default();
                    change(app, move |world| setup::record(world, on));
                }
                "startup" => {
                    let on = app.state::<Parts>().startup.is_checked().unwrap_or_default();
                    change(app, move |world| setup::set_startup(world, on));
                }
                other => {
                    let number = other.strip_prefix("browser-").and_then(|number| number.parse::<usize>().ok());
                    if let Some(browser) = number.and_then(|number| browsers.get(number)) {
                        open(Place::Browser(Some(browser.program.clone())));
                    }
                }
            }
        })
        .on_tray_icon_event(move |icon, event| match event {
            TrayIconEvent::Click { button: MouseButton::Left, button_state: MouseButtonState::Up, .. } => {
                let _ = clicked.send(Event::Open(Place::Window));
            }
            // The menu opens here and not by itself, because its switches have to be read before.
            TrayIconEvent::Click { button: MouseButton::Right, button_state: MouseButtonState::Up, .. } => {
                refresh(icon.app_handle());
                let _ = icon.with_inner_tray_icon(|icon| icon.show_menu());
            }
            TrayIconEvent::Enter { .. } => {
                let app = icon.app_handle().clone();
                thread::spawn(move || refresh(&app));
            }
            _ => {}
        });
    if let Some([on, _]) = &icons {
        icon = icon.icon(on.clone());
    }
    app.manage(Parts { record, startup, icons });
    icon.build(app)?.with_inner_tray_icon(|icon| icon.set_show_menu_on_right_click(false))?;
    refresh(app.handle());
    Ok(())
}

/// Show what Windows says now. What cannot be read counts as off, and a click then says why.
pub fn refresh(app: &AppHandle) {
    let recording = recorder::read().is_ok_and(|task| task.is_some_and(|task| task.on));
    let startup = std::env::current_exe().is_ok_and(|this| startup::is_on(&this.to_string_lossy()).unwrap_or_default());
    let parts = app.state::<Parts>();
    let _ = parts.record.set_checked(recording);
    let _ = parts.startup.set_checked(startup);
    if let Some(icon) = app.tray_by_id(ICON) {
        if let Some([on, off]) = &parts.icons {
            let _ = icon.set_icon(Some(if recording { on.clone() } else { off.clone() }));
        }
        let _ = icon.set_tooltip(Some(decide::tooltip(names::NAME, VERSION, recording)));
    }
}

/// Change something in Windows, one thing at a time. It may ask a question, so nothing else waits for it.
pub fn change(app: &AppHandle, what: impl FnOnce(&dyn World) -> Result<(), String> + Send + 'static) {
    static BUSY: AtomicBool = AtomicBool::new(false);
    let app = app.clone();
    thread::spawn(move || {
        if !BUSY.swap(true, Ordering::SeqCst) {
            if let Err(why) = Here::new().and_then(|here| what(&here)) {
                log::write(&format!("a switch: {why}"));
                ask::complain(&format!("This could not be changed. {why}"));
            }
            BUSY.store(false, Ordering::SeqCst);
        }
        refresh(&app);
    });
}
