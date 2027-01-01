//! Tauri's own build step, and the names of the test copy when that is built.

fn main() {
    let other = "tauri.test.conf.json";
    println!("cargo:rerun-if-changed={other}");
    if std::env::var_os("CARGO_FEATURE_TEST_COPY").is_some() {
        // Tauri lays what is in this variable over tauri.conf.json, here and where the program is compiled.
        let text = std::fs::read_to_string(other).expect("the names of the test copy");
        let names: serde_json::Value = serde_json::from_str(&text).expect("JSON");
        std::env::set_var("TAURI_CONFIG", names.to_string());
        println!("cargo:rustc-env=TAURI_CONFIG={names}");
    }

    // Tauri needs a newer part of Windows, which a program has to ask for. Its own step does so for the app,
    // and not for the tests. Without this they end before the first one runs.
    println!("cargo:rerun-if-changed=tests/tests.manifest");
    let manifest = std::path::Path::new(env!("CARGO_MANIFEST_DIR")).join("tests/tests.manifest");
    println!("cargo:rustc-link-arg-tests=/MANIFEST:EMBED");
    println!("cargo:rustc-link-arg-tests=/MANIFESTINPUT:{}", manifest.display());

    tauri_build::build()
}
