//! The icon in the tray, with Open and Exit.

use std::sync::mpsc::Sender;

use tauri::menu::{Menu, MenuItem};
use tauri::tray::{MouseButton, MouseButtonState, TrayIconBuilder, TrayIconEvent};
use tauri::App;

use crate::Event;

pub fn make(app: &App, tell: Sender<Event>) -> tauri::Result<()> {
    let open = MenuItem::with_id(app, "open", "Open", true, None::<&str>)?;
    let exit = MenuItem::with_id(app, "exit", "Exit", true, None::<&str>)?;
    let clicked = tell.clone();
    let mut icon = TrayIconBuilder::with_id("tray")
        .menu(&Menu::with_items(app, &[&open, &exit])?)
        .show_menu_on_left_click(false)
        .tooltip(app.config().product_name.clone().unwrap_or_default())
        .on_menu_event(move |_, chosen| {
            let _ = tell.send(if chosen.id() == "exit" { Event::Leave } else { Event::Open });
        })
        .on_tray_icon_event(move |_, event| {
            if let TrayIconEvent::Click { button: MouseButton::Left, button_state: MouseButtonState::Up, .. } = event {
                let _ = clicked.send(Event::Open);
            }
        });
    if let Some(picture) = app.default_window_icon() {
        icon = icon.icon(picture.clone());
    }
    icon.build(app).map(|_| ())
}
