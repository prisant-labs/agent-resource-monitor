//! The rules of the shell that need no window.

use std::process::Command;
use std::sync::mpsc::channel;
use std::time::{Duration, Instant};

use shell::life::{Act, Life, Place};
use shell::{names, next, server, window, Event};
use tauri::Url;

const AT: &str = "http://127.0.0.1:5000/#token";

fn open() -> Life {
    let mut life = Life::default();
    assert_eq!(life.open(), Act::StartServer);
    assert_eq!(life.ready(AT.into()), Act::Show(AT.into()));
    life
}

#[test]
fn a_second_open_brings_the_window_to_the_front() {
    let mut life = Life::default();
    assert_eq!(life.open(), Act::StartServer);
    assert_eq!(life.open(), Act::Nothing, "it starts already");
    assert_eq!(life.ready(AT.into()), Act::Show(AT.into()));
    assert_eq!(life.open(), Act::Show(AT.into()));
}

#[test]
fn closing_the_window_closes_the_input_of_the_server() {
    let mut life = open();
    assert_eq!(life.window_closed(), Act::CloseInput);
    assert_eq!(life.window_closed(), Act::Nothing);
    assert_eq!(life.ended(true), Act::Nothing);
    assert_eq!(life.open(), Act::StartServer);
}

#[test]
fn open_while_the_server_closes_waits_for_its_end() {
    let mut life = open();
    life.window_closed();
    assert_eq!(life.open(), Act::Nothing);
    assert_eq!(life.ended(false), Act::StartServer, "how the last one ended does not matter");
    assert_eq!(life.ready(AT.into()), Act::Show(AT.into()));
}

#[test]
fn a_server_that_ends_by_itself() {
    let mut life = open();
    assert_eq!(life.ended(true), Act::Nothing);
    assert_eq!(life.window_closed(), Act::Nothing);
    let mut life = open();
    assert_eq!(life.ended(false), Act::Complain);
    assert_eq!(life.ended(false), Act::Complain, "a start that failed says so too");
    assert_eq!(life.open(), Act::StartServer);
}

#[test]
fn exit_closes_the_input_first_and_waits() {
    let mut life = open();
    assert_eq!(life.leave(), Act::CloseInput);
    assert_eq!(life.window_closed(), Act::Nothing);
    assert_eq!(life.open(), Act::Nothing);
    assert_eq!(life.ended(true), Act::Exit);

    let mut life = open();
    life.window_closed();
    assert_eq!(life.leave(), Act::Nothing, "the input is closed already");
    assert_eq!(life.ended(false), Act::Exit);

    assert_eq!(Life::default().leave(), Act::Exit);

    let mut life = Life::default();
    life.open();
    assert_eq!(life.leave(), Act::CloseInput, "it has not said where it is");
    assert_eq!(life.ready(AT.into()), Act::Nothing);
    assert_eq!(life.ended(true), Act::Exit);
}

#[test]
fn a_browser_gets_the_page_of_the_same_server() {
    let edge = || Place::Browser(Some("edge.exe".into()));
    let browse = || Act::Browse(AT.into(), Some("edge.exe".into()));
    let mut life = Life::default();
    assert_eq!(life.open_in(edge()), Act::StartServer);
    assert_eq!(life.ready(AT.into()), browse());
    assert_eq!(life.open(), Act::Show(AT.into()), "the window comes beside it");
    assert_eq!(life.window_closed(), Act::Nothing, "the page in the browser still needs the server");
    assert_eq!(life.open_in(edge()), browse());
    assert_eq!(life.ended(true), Act::Nothing, "nobody has used the page for a while");

    assert_eq!(life.open(), Act::StartServer);
    life.ready(AT.into());
    assert_eq!(life.window_closed(), Act::CloseInput, "no browser has the page of the new server");
    assert_eq!(life.open_in(edge()), Act::Nothing);
    assert_eq!(life.ended(true), Act::StartServer, "a click waits for the old server to close");
    assert_eq!(life.window_closed(), Act::Nothing, "an old window does not end the wait for the browser");
    assert_eq!(life.ready(AT.into()), browse());
    assert_eq!(life.leave(), Act::CloseInput, "Exit closes the page in the browser too");
    assert_eq!(life.ended(true), Act::Exit);
}

#[test]
fn without_an_engine_the_default_browser_gets_the_page() {
    let mut life = Life::default();
    life.open();
    let act = life.ready(AT.into());
    assert_eq!(life.without_engine(act), Act::Browse(AT.into(), None));
    assert_eq!(life.window_closed(), Act::Nothing);
    assert_eq!(life.without_engine(Act::Nothing), Act::Nothing);
}

#[test]
fn only_the_line_with_an_address_on_this_pc_counts() {
    assert_eq!(server::address("The screen is at http://127.0.0.1:5000/#a\r"), Some("http://127.0.0.1:5000/#a"));
    assert_eq!(server::address("The screen is at http://127.0.0.1:5000/#aB3-_x"), Some("http://127.0.0.1:5000/#aB3-_x"));
    for line in ["", "It closes by itself", "see: The screen is at http://127.0.0.1:5000/#a"] {
        assert_eq!(server::address(line), None, "{line}");
    }
    // The window trusts what this lets through, so each of these would be a server of somebody else, or none.
    for address in [
        "http://127.0.0.1.example.com:5000/#a", "https://example.com/#a", "http://127.0.0.1:5000@example.com/#a", "http://127.0.0.1:x@example.com:5000/#a",
        "http://a:b@127.0.0.1:5000/#a", "https://127.0.0.1:5000/#a", "http://localhost:5000/#a", "http://2130706433:5000/#a", "http://127.0.0.1/#a",
        "http://127.0.0.1:0/#a", "http://127.0.0.1:99999/#a", "http://127.0.0.1:5000/", "http://127.0.0.1:5000/#", "http://127.0.0.1:5000/x#a",
        "http://127.0.0.1:5000/?x#a", "http://127.0.0.1:5000/#a b", "http://127.0.0.1:5000/#a#b", "http://127.0.0.1:5000\\@example.com/#a",
    ] {
        assert_eq!(server::address(&format!("The screen is at {address}")), None, "{address}");
    }
}

#[test]
fn closing_an_old_window_ends_the_wait_for_a_new_one() {
    let mut life = open();
    assert_eq!(life.ended(true), Act::Nothing, "the server ended, and its window is still there");
    assert_eq!(life.open(), Act::StartServer);
    assert_eq!(life.window_closed(), Act::CloseInput);
    assert_eq!(life.ended(true), Act::Nothing, "nobody asked for a window since");

    let mut life = open();
    life.ended(true);
    life.open();
    life.window_closed();
    assert_eq!(life.open(), Act::Nothing);
    assert_eq!(life.ended(true), Act::StartServer, "but this one did");
}

#[test]
fn a_window_that_is_still_there_keeps_its_server() {
    let mut life = open();
    assert_eq!(life.not_shown(true), Act::Nothing, "such as when it could not come to the front");
    assert_eq!(life.open(), Act::Show(AT.into()));
    assert_eq!(life.not_shown(false), Act::CloseInput);
}

#[test]
fn a_server_that_never_says_where_it_is() {
    let mut life = Life::default();
    assert!(!life.waits());
    life.open();
    assert!(life.waits());
    assert_eq!(life.late(), Act::GiveUp);
    assert!(!life.waits());
    assert_eq!(life.open(), Act::StartServer, "Open tries it again");
    life.ready(AT.into());
    assert!(!life.waits());

    // One that does not end is left alone as well.
    life.window_closed();
    assert!(life.waits());
    assert_eq!(life.late(), Act::Nothing);
    assert_eq!(life.open(), Act::StartServer);
    life.window_closed();
    life.open();
    assert_eq!(life.late(), Act::StartServer, "somebody waits for the window");
    life.leave();
    assert_eq!(life.late(), Act::Exit);
}

#[test]
fn only_the_last_server_is_heard() {
    let ready = |number, port| Event::Ready { number, address: format!("http://127.0.0.1:{port}/#token") };
    let ended = |number| Event::Ended { number, well: false, error: String::new() };
    let mut life = Life::default();
    assert_eq!(next(&mut life, &Event::Open(Place::Window), 0), Act::StartServer);
    assert_eq!(next(&mut life, &ready(1, 5001), 2), Act::Nothing, "the first one was given up");
    assert_eq!(next(&mut life, &ended(1), 2), Act::Nothing);
    assert_eq!(next(&mut life, &ready(2, 5002), 2), Act::Show("http://127.0.0.1:5002/#token".into()));

    // Once it has ended, its port can belong to any program, so the window that is still there may go nowhere.
    let page = Url::parse("http://127.0.0.1:5002/").unwrap();
    window::trust(Some(page.clone()));
    assert_eq!(next(&mut life, &ended(1), 2), Act::Nothing);
    assert!(window::may_go(&page));
    assert_eq!(next(&mut life, &ended(2), 2), Act::Complain);
    assert!(!window::may_go(&page));
}

#[test]
fn only_the_last_window_is_heard() {
    let mut life = Life::default();
    let old = window::next_name();
    let new = window::next_name();
    assert_ne!(old, new);
    next(&mut life, &Event::Open(Place::Window), 1);
    next(&mut life, &Event::Ready { number: 1, address: AT.into() }, 1);
    assert_eq!(next(&mut life, &Event::WindowClosed(old), 1), Act::Nothing, "a new one was made before this was heard");
    assert_eq!(next(&mut life, &Event::WindowClosed(new), 1), Act::CloseInput);
}

/// A program that the server started can keep its output open. The end of the server has to be noticed all the same.
#[test]
fn the_end_of_the_server_counts_and_not_the_end_of_its_output() {
    let (tell, hear) = channel();
    let mut command = Command::new("cmd");
    command.args(["/d", "/c", "echo The screen is at http://127.0.0.1:5000/#a& start /b ping -n 12 127.0.0.1"]);
    let began = Instant::now();
    let _input = server::start(command, 7, tell).unwrap();
    let mut ready = false;
    loop {
        match hear.recv_timeout(Duration::from_secs(8)).expect("the end was not noticed while ping still runs") {
            Event::Ready { number: 7, address } => ready = address == "http://127.0.0.1:5000/#a",
            Event::Ended { number: 7, well, .. } => {
                assert!(well);
                break;
            }
            _ => panic!("another event"),
        }
    }
    assert!(ready || hear.recv_timeout(Duration::from_secs(1)).is_ok());
    assert!(began.elapsed() < Duration::from_secs(9), "ping takes eleven seconds");
}

#[test]
fn nothing_around_the_app_sets_up_its_engine() {
    for name in ["WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS", "WEBVIEW2_USER_DATA_FOLDER", "WebView2_Browser_Executable_Folder"] {
        std::env::set_var(name, "--remote-debugging-port=9222");
    }
    std::env::set_var("WEBVIEW_OTHER", "stays");
    names::forget_settings_of_the_engine();
    assert!(!std::env::vars_os().any(|(name, _)| name.to_string_lossy().to_ascii_uppercase().starts_with("WEBVIEW2_")));
    assert!(std::env::var_os("WEBVIEW_OTHER").is_some());
}

#[test]
fn the_window_goes_to_its_own_server_only() {
    let server = Url::parse(AT).unwrap();
    for (address, may) in [
        ("http://127.0.0.1:5000/", true),
        ("http://127.0.0.1:5000/#other", true),
        ("http://127.0.0.1:5001/", false),
        ("https://127.0.0.1:5000/", false),
        ("http://localhost:5000/", false),
        ("http://a:b@127.0.0.1:5000/", false),
        ("http://127.0.0.1:5000@example.com/", false),
        ("https://github.com/prisant-labs/agent-resource-monitor", false),
        ("about:blank", false),
        ("file:///C:/Windows/win.ini", false),
        ("javascript:alert(1)", false),
        ("data:text/html,x", false),
    ] {
        assert_eq!(window::belongs(&Url::parse(address).unwrap(), &server), may, "{address}");
    }
}

/// The engine keeps only the last list of features to turn off, so a second one would bring Tauri's three back.
#[test]
fn only_a_link_to_this_project_leaves_the_window() {
    let leaves = |address: &str| window::may_leave(&Url::parse(address).unwrap());
    for yes in ["https://github.com/prisant-labs/agent-resource-monitor", "https://github.com/prisant-labs/agent-resource-monitor/blob/main/LICENSE#x"] {
        assert!(leaves(yes), "{yes}");
    }
    for no in [
        "http://github.com/prisant-labs/agent-resource-monitor", "https://github.com/prisant-labs/agent-resource-monitor-2", "https://github.com/other",
        "https://github.com/prisant-labs/agent-resource-monitor/../../other", "https://github.com.example.com/prisant-labs/agent-resource-monitor",
        "https://github.com@example.com/prisant-labs/agent-resource-monitor", "https://a:b@github.com/prisant-labs/agent-resource-monitor",
        "https://github.com:444/prisant-labs/agent-resource-monitor", AT, "file:///C:/Windows/notepad.exe", "ms-settings:display",
    ] {
        assert!(!leaves(no), "{no}");
    }
}

#[test]
fn the_window_comes_back_where_it_was_if_that_place_is_still_there() {
    let frame = window::Frame { x: -1900, y: 40, width: 1200, height: 800, full: true };
    assert_eq!(window::Frame::read(&frame.text()), Some(frame));
    for broken in ["", "{}", "[]", r#"{"x":1,"y":1,"width":800,"height":800}"#, r#"{"x":1,"y":1,"width":0,"height":800,"full":false}"#,
        r#"{"x":1,"y":99999999999,"width":800,"height":800,"full":false}"#, r#"{"x":1,"y":1,"width":-5,"height":800,"full":false}"#] {
        assert_eq!(window::Frame::read(broken), None, "{broken}");
    }
    let (main, left) = ((0, 0, 2560, 1440), (-1920, 0, 1920, 1080));
    assert_eq!(frame.on(&[main, left]), Some(frame));
    assert_eq!(frame.on(&[main]), None, "the second screen is gone");
    assert_eq!(window::Frame { x: 100, y: -500, ..frame }.on(&[main]), None, "its title would be above the screen");
    assert_eq!(frame.on(&[]), None);
}

#[test]
fn the_window_is_never_larger_than_its_screen() {
    let large = window::Frame { x: 0, y: 5, width: 3800, height: 2100, full: false };
    assert_eq!(large.on(&[(0, 0, 1920, 1080)]), Some(window::Frame { x: 0, y: 0, width: 1920, height: 1080, full: false }));
    assert_eq!(large.on(&[(0, 0, 3840, 2160)]), Some(large));
    let usual = window::Frame::usual((1920, 0, 2560, 1440), 1.0);
    assert_eq!(usual, window::Frame { x: 2520, y: 290, width: 1360, height: 860, full: false });
    let small = window::Frame::usual((0, 0, 1280, 720), 1.5);
    assert_eq!((small.x, small.y, small.width, small.height), (0, 0, 1280, 720));
}

#[test]
fn the_engine_gets_one_list_of_features_and_reaches_only_this_pc() {
    let lists: Vec<&str> = names::ENGINE.split("--disable-features=").skip(1).collect();
    assert_eq!(lists.len(), 1);
    let off: Vec<&str> = lists[0].split(' ').next().unwrap().split(',').collect();
    for feature in ["msWebOOUI", "msPdfOOUI", "msSmartScreenProtection"] {
        assert!(off.contains(&feature), "{feature}");
    }
    assert!(names::ENGINE.contains(r#"--host-resolver-rules="MAP * ~NOTFOUND , EXCLUDE 127.0.0.1""#));
    assert!(names::ENGINE.contains("--no-proxy-server"));
    assert!(!names::ENGINE.contains("remote-debugging"));
}

#[cfg(feature = "test-copy")]
#[test]
fn the_test_copy_needs_a_history_folder_of_its_own() {
    let home = "AGENT_RESOURCE_MONITOR_HOME";
    for empty in [None, Some("")] {
        match empty {
            None => std::env::remove_var(home),
            Some(text) => std::env::set_var(home, text),
        }
        assert!(names::may_start().is_err());
    }
    std::env::set_var(home, "C:\\scratch");
    assert!(names::may_start().is_ok());
    assert!(names::engine_folder().unwrap().starts_with("C:\\scratch"), "nothing of a test lies beside the files of the app");
}
