//! This PC, as setup.rs wants to see it: the files of the app beside the history, and the programs that run.

use std::os::windows::process::CommandExt;
use std::path::{Path, PathBuf};
use std::process::{Command, Stdio};
use std::time::{Duration, SystemTime, UNIX_EPOCH};
use std::{fs, thread};

use serde_json::{json, Value};
use windows::core::{HSTRING, PWSTR};
use windows::Win32::Foundation::CloseHandle;
use windows::Win32::System::Com::CoTaskMemFree;
use windows::Win32::System::Diagnostics::ToolHelp::{
    CreateToolhelp32Snapshot, Process32FirstW, Process32NextW, PROCESSENTRY32W, TH32CS_SNAPPROCESS,
};
use windows::Win32::System::Threading::{
    OpenMutexW, OpenProcess, QueryFullProcessImageNameW, PROCESS_NAME_WIN32, PROCESS_QUERY_LIMITED_INFORMATION, SYNCHRONIZATION_SYNCHRONIZE,
};
use windows::Win32::UI::Shell::{FOLDERID_Startup, SHGetKnownFolderPath, KF_FLAG_DEFAULT};

use crate::decide::{same_file, History, Note, Task};
use crate::setup::World;
use crate::{ask, names, recorder, server, startup};

type Done = Result<(), String>;

pub struct Here {
    /// This program.
    app: PathBuf,
    /// Its folder, which also holds its Python.
    folder: PathBuf,
    home: PathBuf,
    /// Whether a message holds up what comes after it.
    waits: bool,
}

fn text(path: &Path) -> String {
    path.to_string_lossy().into_owned()
}

impl Here {
    /// For a command of the setup file, which ends when it is done. Its messages wait to be read.
    pub fn new() -> Result<Self, String> {
        let app = std::env::current_exe().map_err(|e| e.to_string())?;
        let folder = app.parent().ok_or("This program is in no folder.")?.to_path_buf();
        Ok(Self { app, folder, home: names::home().ok_or("The folder of the user is not known.")?, waits: true })
    }

    /// For the running app. An unread message must not keep its switches from working.
    pub fn in_the_app() -> Result<Self, String> {
        Ok(Self { waits: false, ..Self::new()? })
    }

    fn switches(&self) -> PathBuf {
        self.home.join("switches.json")
    }

    /// A task that starts nothing would look like one that records.
    fn has_python(&self) -> Done {
        let program = self.ours();
        if Path::new(&program).is_file() { Ok(()) } else { Err(format!("This copy is not complete. {program} is missing. Start the setup file again.")) }
    }

    /// What every command of this copy begins with.
    fn words(&self) -> Vec<String> {
        let mut words: Vec<String> = ["-B", "-m", "agent_resource_monitor"].map(String::from).into();
        if let Some(home) = self.home() {
            words.extend(["--home".into(), home]);
        }
        words
    }
}

impl World for Here {
    fn task(&self) -> Result<Option<Task>, String> {
        recorder::read()
    }

    fn turn(&self, on: bool) -> Done {
        if on { self.has_python()? }
        recorder::turn(on)
    }

    fn put_task(&self, on: bool) -> Done {
        self.has_python()?;
        recorder::put(&recorder::written(&self.ours(), &arguments(&self.words()), &text(&self.folder), &recorder::clock(), on))
    }

    fn save_task(&self) -> Result<String, String> {
        let file = self.home.join(format!("recorder-task-before-{}.xml", recorder::clock().replace(':', "")));
        // In the form that its first line names, so that Windows takes it back as it is.
        let bytes: Vec<u8> = format!("\u{feff}{}", recorder::definition()?).encode_utf16().flat_map(u16::to_le_bytes).collect();
        fs::create_dir_all(&self.home).and_then(|()| fs::write(&file, bytes)).map_err(|e| format!("The old task could not be kept as a file. {e}"))?;
        Ok(text(&file))
    }

    fn remove_task(&self) -> Done {
        recorder::remove()
    }

    fn startup(&self) -> Result<bool, String> {
        startup::is_on(&text(&self.app))
    }

    fn set_startup(&self, on: bool) -> Result<bool, String> {
        startup::set(&text(&self.app), on)?;
        Ok(startup::is_on(&text(&self.app))? == on)
    }

    fn shortcut(&self) -> Option<String> {
        let name = names::SHORTCUT?;
        // SAFETY: Windows makes the text, and it is copied before it is given back.
        let folder = unsafe {
            let found = SHGetKnownFolderPath(&FOLDERID_Startup, KF_FLAG_DEFAULT, None).ok()?;
            let folder = found.to_string();
            CoTaskMemFree(Some(found.0.cast()));
            folder.ok()?
        };
        let file = Path::new(&folder).join(name);
        file.is_file().then(|| text(&file))
    }

    fn remove_shortcut(&self) -> Done {
        self.shortcut().map_or(Ok(()), |file| fs::remove_file(file).map_err(|e| e.to_string()))
    }

    fn note(&self) -> Option<Note> {
        let note: Value = serde_json::from_slice(&fs::read(self.switches()).ok()?).ok()?;
        let on = |word: &str| note.get(word)?.as_bool();
        Some(Note { recording: on("recording")?, startup: on("startup")?, left_off: on("left_off").unwrap_or(false), at_ms: note.get("at_ms")?.as_u64()? })
    }

    fn keep_note(&self, note: &Note) -> Done {
        let words = json!({"recording": note.recording, "startup": note.startup, "left_off": note.left_off, "at_ms": note.at_ms}).to_string();
        let part = self.home.join("switches.json.part");
        fs::create_dir_all(&self.home)
            .and_then(|()| fs::write(&part, words))
            .and_then(|()| fs::rename(&part, self.switches()))
            .map_err(|e| format!("The note of the switches could not be written. {e}"))
    }

    fn drop_note(&self) -> Done {
        match fs::remove_file(self.switches()) {
            Err(e) if e.kind() != std::io::ErrorKind::NotFound => Err(format!("The note of the switches could not be deleted. {e}")),
            _ => Ok(()),
        }
    }

    fn history(&self) -> Result<History, String> {
        let mut python = Command::new(self.folder.join("python").join("python.exe"));
        python.args(self.words()).arg("history-form").current_dir(&self.folder).stdin(Stdio::null());
        let said = python.creation_flags(server::CREATE_NO_WINDOW).output().ok().filter(|out| out.status.success());
        let form = said.and_then(|out| serde_json::from_slice::<Value>(&out.stdout).ok()).and_then(|form| {
            let history = form.get("history")?;
            let known = form.get("known")?.as_i64()?;
            if history.is_null() { Some(History { form: None, known }) } else { Some(History { form: Some(history.as_i64()?), known }) }
        });
        form.ok_or("The history could not be read, so the recorder was not changed.".into())
    }

    fn ours(&self) -> String {
        text(&self.folder.join("python").join("pythonw.exe"))
    }

    fn home(&self) -> Option<String> {
        names::own_home().map(|home| text(&home))
    }

    fn tell_to_exit(&self) -> Done {
        if !self.app_runs() {
            return Ok(());
        }
        // A second start hands its words to the first one and ends.
        Command::new(&self.app).arg("--exit").stdin(Stdio::null()).spawn().map(|_| ()).map_err(|e| e.to_string())
    }

    fn app_runs(&self) -> bool {
        let app = real(&self.app);
        running().iter().any(|(number, program)| *number != std::process::id() && same_file(program, &app))
    }

    fn setup_runs(&self) -> bool {
        // SAFETY: the name lives until the call is over, and the handle is closed once.
        unsafe { OpenMutexW(SYNCHRONIZATION_SYNCHRONIZE, false, &HSTRING::from(names::SETUP)).map(|signal| CloseHandle(signal)) }.is_ok()
    }

    fn is_complete(&self) -> bool {
        // shell/windows/hooks.nsh writes this file before the first file goes, and deletes it after the last one came.
        self.has_python().is_ok() && !self.folder.join("setup-not-finished").exists()
    }

    fn python_runs(&self) -> bool {
        let folder = format!("{}\\", real(&self.folder.join("python")).to_lowercase());
        running().iter().any(|(_, program)| program.to_lowercase().starts_with(&folder))
    }

    fn now(&self) -> u64 {
        SystemTime::now().duration_since(UNIX_EPOCH).map_or(0, |since| since.as_millis() as u64)
    }

    fn wait(&self) {
        thread::sleep(Duration::from_millis(250));
    }

    fn yes(&self, question: &str) -> bool {
        ask::yes(question)
    }

    fn tell(&self, text: &str) {
        if self.waits { ask::tell(text) } else { ask::complain(text) }
    }
}

/// The words of a command as one text. Only a folder can hold a blank, and it ends in no backslash.
pub fn arguments(words: &[String]) -> String {
    let mut all: Vec<String> = words.iter().map(|word| if word.contains(' ') { format!("\"{word}\"") } else { word.clone() }).collect();
    all.extend(["collect".into(), "--if-due".into()]);
    all.join(" ")
}

/// Where a file really is, because Windows names a running program by that place.
fn real(path: &Path) -> String {
    let found = fs::canonicalize(path).unwrap_or_else(|_| path.to_path_buf());
    text(&found).trim_start_matches(r"\\?\").into()
}

/// The number and the program file of each process of the user. One that cannot be asked is left out.
fn running() -> Vec<(u32, String)> {
    let mut found = vec![];
    // SAFETY: each structure and buffer lives until its call is over, and each handle is closed once.
    unsafe {
        let Ok(all) = CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0) else { return found };
        let mut row = PROCESSENTRY32W { dwSize: size_of::<PROCESSENTRY32W>() as u32, ..Default::default() };
        let mut more = Process32FirstW(all, &mut row).is_ok();
        while more {
            if let Ok(process) = OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, false, row.th32ProcessID) {
                let mut name = [0u16; 1024];
                let mut length = name.len() as u32;
                if QueryFullProcessImageNameW(process, PROCESS_NAME_WIN32, PWSTR(name.as_mut_ptr()), &mut length).is_ok() {
                    found.push((row.th32ProcessID, String::from_utf16_lossy(&name[..length as usize])));
                }
                let _ = CloseHandle(process);
            }
            more = Process32NextW(all, &mut row).is_ok();
        }
        let _ = CloseHandle(all);
    }
    found
}
