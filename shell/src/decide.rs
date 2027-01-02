//! What the two switches and the setup do next. Nothing here touches Windows, so the tests try every state.

/// The recorder's scheduled task, as Windows has it.
#[derive(Clone, Debug, PartialEq)]
pub struct Task {
    pub program: String,
    pub arguments: String,
    pub on: bool,
}

#[derive(Clone, Debug, PartialEq)]
pub enum Whose {
    /// There is no task.
    Nobody,
    /// It runs the Python of this copy.
    Ours,
    /// It runs this program, so it belongs to another copy.
    Other(String),
}

pub fn whose(task: Option<&Task>, ours: &str) -> Whose {
    match task {
        None => Whose::Nobody,
        Some(task) if same_file(&task.program, ours) => Whose::Ours,
        Some(task) => Whose::Other(task.program.clone()),
    }
}

/// Whether two full paths name the same file, whatever their case and quotes.
pub fn same_file(one: &str, other: &str) -> bool {
    let plain = |path: &str| path.trim().trim_matches('"').replace('/', "\\").to_lowercase();
    plain(one) == plain(other)
}

// ---------- the note of the switches ----------

/// How both switches stood before the files were replaced.
#[derive(Clone, Debug, PartialEq)]
pub struct Note {
    /// The task was on and ran this copy.
    pub recording: bool,
    pub startup: bool,
    /// Recording was off already, since an interrupted setup some time ago, and nobody was told yet.
    pub left_off: bool,
    pub at_ms: u64,
}

/// A note is used without a question for this long. An older one says nothing about what a person wants now.
pub const FRESH_MS: u64 = 3_600_000;

pub fn is_fresh(note: &Note, now: u64) -> bool {
    now.checked_sub(note.at_ms).is_some_and(|age| age < FRESH_MS)
}

/// The note to write now. One that is still fresh comes from a setup that was interrupted, and that one has already
/// turned the task off. What it says therefore still counts, or recording would stay off for good. An older one is not
/// used, but the new note goes on to say that recording was left off.
pub fn note(kept: Option<&Note>, whose: &Whose, recording: bool, startup: bool, now: u64) -> Note {
    let fresh = kept.filter(|note| is_fresh(note, now));
    let recording = recording && *whose == Whose::Ours;
    Note {
        recording: recording || fresh.is_some_and(|note| note.recording),
        startup: startup || fresh.is_some_and(|note| note.startup),
        left_off: match (fresh, kept) {
            (Some(note), _) => note.left_off,
            (None, Some(note)) => left_off(whose, recording, note),
            (None, None) => false,
        },
        at_ms: now,
    }
}

// ---------- setup, and the start of the app ----------

/// What there is when setup has put the files in place, or when the app starts.
#[derive(Clone, Debug)]
pub struct Seen {
    pub whose: Whose,
    pub recording: bool,
    pub startup: bool,
    pub note: Option<Note>,
    /// Today's tray program starts with Windows, through a shortcut.
    pub shortcut: bool,
    pub now: u64,
}

#[derive(Clone, Copy, Debug, PartialEq)]
pub enum Step {
    TurnRecordingOn,
    CreateTask,
    StartWithWindows,
    DropNote,
    /// Say that a setup was interrupted, and that the switches are back.
    SayItIsBack,
    /// Say that a setup was interrupted some time ago, and that recording is off since then.
    SayItIsOff,
    AskToRecord,
    AskToMove,
    AskToStartWithWindows,
    AskAboutTheShortcut,
}

impl Step {
    /// Whether a person sees a box and has to answer it.
    pub fn asks(self) -> bool {
        matches!(self, Step::AskToRecord | Step::AskToMove | Step::AskToStartWithWindows | Step::AskAboutTheShortcut)
    }
}

/// Whether an old note explains why recording is off. Nobody turned it off then, so somebody should know.
///
/// Without a task, somebody had begun to uninstall this copy and called it off late. Its files are still there.
fn left_off(whose: &Whose, recording: bool, note: &Note) -> bool {
    (note.recording || note.left_off) && !recording && !matches!(whose, Whose::Other(_))
}

/// Whether a fresh note has to tell a person what an older one knew.
fn still_off(seen: &Seen, note: &Note) -> bool {
    !note.recording && note.left_off && left_off(&seen.whose, seen.recording, note)
}

/// The steps that put both switches back. The note goes last, so that a step that fails is tried again.
fn put_back(seen: &Seen, note: &Note) -> Vec<Step> {
    let mut steps = vec![];
    if note.recording {
        match seen.whose {
            Whose::Ours if !seen.recording => steps.push(Step::TurnRecordingOn),
            Whose::Nobody => steps.push(Step::CreateTask),
            Whose::Ours | Whose::Other(_) => {} // on already, or another copy has taken over since
        }
    }
    if note.startup && !seen.startup {
        steps.push(Step::StartWithWindows);
    }
    steps.push(Step::DropNote);
    steps
}

pub fn at_setup(seen: &Seen, silent: bool) -> Vec<Step> {
    let mut steps = vec![];
    if let Some(note) = &seen.note {
        if is_fresh(note, seen.now) {
            let mut steps = put_back(seen, note);
            if !silent && still_off(seen, note) {
                steps.push(Step::SayItIsOff);
            }
            return steps;
        }
        steps.push(Step::DropNote);
        // Without a task, this copy was uninstalled some time ago, and the question below says enough.
        if !silent && seen.whose == Whose::Ours && left_off(&seen.whose, seen.recording, note) {
            steps.push(Step::SayItIsOff);
        }
    }
    if silent {
        return steps;
    }
    match seen.whose {
        Whose::Ours => {} // installed before, so both switches are as the person left them
        Whose::Nobody => steps.push(Step::AskToRecord),
        Whose::Other(_) => steps.push(Step::AskToMove),
    }
    if seen.whose != Whose::Ours && !seen.startup {
        steps.push(Step::AskToStartWithWindows);
    }
    if seen.shortcut {
        steps.push(Step::AskAboutTheShortcut);
    }
    steps
}

/// A fresh note at the start of the app means that a setup was interrupted.
pub fn at_start(seen: &Seen) -> Vec<Step> {
    match &seen.note {
        Some(note) if is_fresh(note, seen.now) => {
            let mut steps = put_back(seen, note);
            steps.push(if still_off(seen, note) { Step::SayItIsOff } else { Step::SayItIsBack });
            steps
        }
        Some(note) if left_off(&seen.whose, seen.recording, note) => vec![Step::DropNote, Step::SayItIsOff],
        Some(_) => vec![Step::DropNote],
        None => vec![],
    }
}

// ---------- the switch "Record history" ----------

#[derive(Debug, PartialEq)]
pub enum Click {
    Nothing,
    Turn(bool),
    Create,
    /// The task runs another copy, so nothing changes without an answer.
    AskToMove,
}

pub fn at_click(whose: &Whose, recording: bool, want: bool) -> Click {
    match whose {
        Whose::Other(_) => Click::AskToMove,
        _ if recording == want => Click::Nothing,
        Whose::Ours => Click::Turn(want),
        Whose::Nobody => Click::Create,
    }
}

// ---------- moving the recorder ----------

/// What `history-form` says: the form of the history, if there is one, and the newest form that this copy knows.
#[derive(Clone, Copy, Debug, PartialEq)]
pub struct History {
    pub form: Option<i64>,
    pub known: i64,
}

#[derive(Debug, PartialEq)]
pub enum Move {
    Ask,
    /// A newer version wrote the history, and this copy could not go on with it.
    TooNew,
    /// The task records into a folder of its own, and this copy would record into another one.
    Elsewhere,
}

/// home: the folder that the tasks of this copy name, if they name one.
pub fn may_move(task: &Task, home: Option<&str>, history: History) -> Move {
    let theirs = home_of(&task.arguments);
    let same = match (theirs.as_deref(), home) {
        (None, None) => true,
        (Some(one), Some(other)) => same_file(one.trim_end_matches('\\'), other.trim_end_matches('\\')),
        _ => false,
    };
    if !same {
        Move::Elsewhere
    } else if history.form.is_some_and(|form| form > history.known) {
        Move::TooNew
    } else {
        Move::Ask
    }
}

/// The folder after `--home` in the arguments of a task.
fn home_of(arguments: &str) -> Option<String> {
    let at = arguments.find("--home")?;
    let rest = arguments[at + "--home".len()..].trim_start_matches([' ', '=']);
    Some(match rest.strip_prefix('"') {
        Some(quoted) => quoted.split('"').next().unwrap_or_default().into(),
        None => rest.split(' ').next().unwrap_or_default().into(),
    })
}

// ---------- the icon ----------

/// What the icon says when the pointer rests on it.
pub fn tooltip(name: &str, version: &str, recording: bool) -> String {
    format!("{name} {version} - recording {}", if recording { "on" } else { "off" })
}

/// A picture without its colours, to be seen on a light and on a dark taskbar. Four bytes for each point.
pub fn gray(picture: &[u8]) -> Vec<u8> {
    let point = |p: &[u8]| {
        let light = 110 + (u32::from(p[0]) * 30 + u32::from(p[1]) * 59 + u32::from(p[2]) * 11) / 400;
        [light as u8, light as u8, light as u8, p[3]]
    };
    picture.chunks_exact(4).flat_map(point).collect()
}
