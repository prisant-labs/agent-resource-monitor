//! The app. Everything is in the library, so that the tests reach it.
#![windows_subsystem = "windows"]

fn main() {
    if cfg!(feature = "test-copy") {
        std::process::exit(2); // the names of the test copy belong to agent-resource-monitor-test.exe only
    }
    shell::run();
}
