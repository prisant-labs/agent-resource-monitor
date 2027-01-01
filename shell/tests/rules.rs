//! The rules of the shell that need no window.

use shell::life::{Act, Life};
use shell::{names, server, window};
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
fn only_the_line_with_an_address_on_this_pc_counts() {
    assert_eq!(server::address("The screen is at http://127.0.0.1:5000/#a\r"), Some("http://127.0.0.1:5000/#a"));
    for line in ["", "It closes by itself", "The screen is at http://127.0.0.1.example.com:5000/", "The screen is at https://example.com/", "see: The screen is at http://127.0.0.1:1/"] {
        assert_eq!(server::address(line), None, "{line}");
    }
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
