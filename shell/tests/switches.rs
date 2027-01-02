//! The two switches, and what setup does with them, on a pretended Windows.

use std::cell::{Cell, RefCell};
use std::path::{Path, PathBuf};

use shell::commands::{named, Command};
use shell::decide::{self, at_click, at_setup, at_start, is_fresh, may_move, whose, Click, History, Move, Note, Seen, Step, Task, Whose, FRESH_MS};
use shell::setup::{self, World};
use shell::{browsers, here, log, recorder, startup};

const OURS: &str = r"C:\Apps\Monitor\python\pythonw.exe";
const THEIRS: &str = r"E:\old\pythonw.exe";
const NOW: u64 = 10 * FRESH_MS;

/// A Windows that remembers what was done to it, in order.
struct Pretend {
    task: RefCell<Option<Task>>,
    startup: Cell<bool>,
    /// A person turned the app off in Windows' own list.
    blocked: Cell<bool>,
    shortcut: Cell<bool>,
    note: RefCell<Option<Note>>,
    history: RefCell<Result<History, String>>,
    home: Option<String>,
    /// Until when the app and its Python run.
    app_until: Cell<u64>,
    python_until: Cell<u64>,
    setup: bool,
    unfinished: bool,
    now: Cell<u64>,
    answer: bool,
    fails: Option<&'static str>,
    did: RefCell<Vec<String>>,
}

impl Default for Pretend {
    fn default() -> Self {
        Self {
            task: RefCell::default(),
            startup: Cell::default(),
            blocked: Cell::default(),
            shortcut: Cell::default(),
            note: RefCell::default(),
            history: RefCell::new(Ok(History { form: Some(4), known: 4 })),
            home: None,
            app_until: Cell::default(),
            python_until: Cell::default(),
            setup: false,
            unfinished: false,
            now: Cell::new(NOW),
            answer: false,
            fails: None,
            did: RefCell::default(),
        }
    }
}

impl Pretend {
    fn with(task: Option<(&str, bool)>) -> Self {
        let task = task.map(|(program, on)| Task { program: program.into(), arguments: "-m agent_resource_monitor collect --if-due".into(), on });
        Self { task: RefCell::new(task), ..Self::default() }
    }

    fn note(self, recording: bool, startup: bool, age: u64) -> Self {
        *self.note.borrow_mut() = Some(Note { recording, startup, left_off: false, at_ms: NOW - age });
        self
    }

    fn yes(self) -> Self {
        Self { answer: true, ..self }
    }

    fn act(&self, what: &str) -> Result<(), String> {
        if self.fails == Some(what) {
            return Err(format!("{what} failed"));
        }
        self.did.borrow_mut().push(what.into());
        Ok(())
    }

    fn did(&self) -> Vec<String> {
        self.did.borrow().clone()
    }

    /// (the program of the task, whether it is on)
    fn now_runs(&self) -> Option<(String, bool)> {
        self.task.borrow().as_ref().map(|task| (task.program.clone(), task.on))
    }
}

impl World for Pretend {
    fn task(&self) -> Result<Option<Task>, String> {
        if self.fails == Some("read") { Err("read failed".into()) } else { Ok(self.task.borrow().clone()) }
    }
    fn turn(&self, on: bool) -> Result<(), String> {
        self.act(if on { "on" } else { "off" })?;
        self.task.borrow_mut().as_mut().ok_or("no task")?.on = on;
        Ok(())
    }
    fn put_task(&self, on: bool) -> Result<(), String> {
        self.act("put")?;
        *self.task.borrow_mut() = Some(Task { program: OURS.into(), arguments: String::new(), on });
        Ok(())
    }
    fn save_task(&self) -> Result<String, String> {
        self.act("save").map(|()| "the file".into())
    }
    fn remove_task(&self) -> Result<(), String> {
        self.act("remove")?;
        *self.task.borrow_mut() = None;
        Ok(())
    }
    fn startup(&self) -> Result<bool, String> {
        Ok(self.startup.get() && !self.blocked.get())
    }
    fn set_startup(&self, on: bool) -> Result<bool, String> {
        self.act(if on { "startup on" } else { "startup off" })?;
        self.startup.set(on);
        Ok(!(on && self.blocked.get()))
    }
    fn shortcut(&self) -> Option<String> {
        self.shortcut.get().then(|| "the shortcut".into())
    }
    fn remove_shortcut(&self) -> Result<(), String> {
        self.shortcut.set(false);
        self.act("shortcut gone")
    }
    fn note(&self) -> Option<Note> {
        self.note.borrow().clone()
    }
    fn keep_note(&self, note: &Note) -> Result<(), String> {
        *self.note.borrow_mut() = Some(note.clone());
        self.act("note")
    }
    fn drop_note(&self) -> Result<(), String> {
        *self.note.borrow_mut() = None;
        self.act("note gone")
    }
    fn history(&self) -> Result<History, String> {
        self.history.borrow().clone()
    }
    fn ours(&self) -> String {
        OURS.into()
    }
    fn home(&self) -> Option<String> {
        self.home.clone()
    }
    fn tell_to_exit(&self) -> Result<(), String> {
        self.act("exit")
    }
    fn app_runs(&self) -> bool {
        self.now.get() < self.app_until.get()
    }
    fn setup_runs(&self) -> bool {
        self.setup
    }
    fn is_complete(&self) -> bool {
        !self.unfinished
    }
    fn python_runs(&self) -> bool {
        self.now.get() < self.python_until.get()
    }
    fn now(&self) -> u64 {
        self.now.get()
    }
    fn wait(&self) {
        self.now.set(self.now.get() + 250);
    }
    fn yes(&self, question: &str) -> bool {
        self.did.borrow_mut().push(format!("asked: {question}"));
        self.answer
    }
    fn tell(&self, text: &str) {
        self.did.borrow_mut().push(format!("told: {text}"));
    }
}

fn quiet(pretend: &Pretend) -> bool {
    pretend.did().iter().all(|what| !what.starts_with("asked") && !what.starts_with("told"))
}

// ---------- whose task it is ----------

#[test]
fn a_task_belongs_to_the_copy_whose_python_it_runs() {
    let of = |program: &str| whose(Some(&Task { program: program.into(), arguments: String::new(), on: true }), OURS);
    assert_eq!(whose(None, OURS), Whose::Nobody);
    for same in [OURS.into(), OURS.to_uppercase(), format!("\"{OURS}\""), OURS.replace('\\', "/"), format!(" {OURS} ")] {
        assert_eq!(of(&same), Whose::Ours, "{same}");
    }
    for other in [THEIRS, "", "pythonw.exe", r"C:\Apps\Monitor\python\python.exe", r"C:\Apps\Monitor2\python\pythonw.exe"] {
        assert_eq!(of(other), Whose::Other(other.into()), "{other}");
    }
}

// ---------- setup ----------

/// Every state that there can be.
fn states() -> Vec<Seen> {
    let mut all = vec![];
    for whose in [Whose::Nobody, Whose::Ours, Whose::Other(THEIRS.into())] {
        for bits in 0..8 {
            for note in [None, Some((true, true)), Some((true, false)), Some((false, true)), Some((false, false))] {
                for age in [0, FRESH_MS - 1, FRESH_MS, 2 * FRESH_MS] {
                    all.push(Seen {
                        whose: whose.clone(),
                        recording: whose != Whose::Nobody && bits & 1 > 0,
                        startup: bits & 2 > 0,
                        shortcut: bits & 4 > 0,
                        note: note.map(|(recording, startup)| Note { recording, startup, left_off: startup && !recording, at_ms: NOW - age }),
                        now: NOW,
                    });
                }
            }
        }
    }
    all
}

#[test]
fn a_silent_setup_never_asks_and_never_moves() {
    for seen in states() {
        for step in at_setup(&seen, true) {
            assert!(!step.asks() && step != Step::SayItIsBack && step != Step::SayItIsOff, "{step:?} for {seen:?}");
        }
        if let Whose::Other(_) = seen.whose {
            let steps = at_setup(&seen, true);
            assert!(!steps.contains(&Step::CreateTask) && !steps.contains(&Step::TurnRecordingOn), "{steps:?} for {seen:?}");
        }
    }
}

#[test]
fn a_fresh_note_is_used_without_a_question_and_an_old_one_is_not_used() {
    for seen in states() {
        let fresh = seen.note.as_ref().is_some_and(|note| is_fresh(note, seen.now));
        for steps in [at_setup(&seen, false), at_setup(&seen, true), at_start(&seen)] {
            assert_eq!(steps.contains(&Step::DropNote), seen.note.is_some(), "a note is used once");
            if fresh {
                assert!(steps.iter().all(|step| !step.asks()), "{steps:?} for {seen:?}");
            } else {
                let back = [Step::TurnRecordingOn, Step::CreateTask, Step::StartWithWindows, Step::SayItIsBack];
                assert!(steps.iter().all(|step| !back.contains(step)), "{steps:?} for {seen:?}");
            }
        }
    }
    let note = Note { recording: true, startup: true, left_off: false, at_ms: NOW };
    assert!(!is_fresh(&note, NOW - 1), "the clock went back, so its age is not known");
}

#[test]
fn the_first_setup_on_a_pc_without_a_task() {
    let no = Pretend::default();
    setup::setup(&no, false).unwrap();
    assert_eq!(no.now_runs(), None, "nothing without a yes");
    assert!(!no.startup.get());
    assert_eq!(no.did().len(), 2, "two questions: {:?}", no.did());

    let yes = Pretend::default().yes();
    setup::setup(&yes, false).unwrap();
    assert_eq!((yes.now_runs(), yes.startup.get()), (Some((OURS.into(), true)), true));

    let silent = Pretend::default().yes();
    setup::setup(&silent, true).unwrap();
    assert_eq!(silent.did(), Vec::<String>::new());
}

#[test]
fn a_setup_over_an_installed_copy_asks_nothing() {
    for on in [true, false] {
        let pretend = Pretend::with(Some((OURS, on))).yes();
        setup::setup(&pretend, false).unwrap();
        assert_eq!(pretend.did(), Vec::<String>::new());
    }
}

#[test]
fn the_recorder_moves_on_a_yes_and_its_old_task_is_kept_first() {
    for on in [true, false] {
        let pretend = Pretend { shortcut: Cell::new(false), startup: Cell::new(true), ..Pretend::with(Some((THEIRS, on))).yes() };
        setup::setup(&pretend, false).unwrap();
        assert_eq!(pretend.now_runs(), Some((OURS.into(), on)), "it stays as it was, on or off");
        let did = pretend.did();
        assert!(did[0].contains(THEIRS) && did[0].contains(OURS), "the question names both: {}", did[0]);
        assert_eq!(did[1..], ["save", "put"]);
    }
    let no = Pretend::with(Some((THEIRS, true)));
    setup::setup(&no, false).unwrap();
    assert_eq!(no.now_runs(), Some((THEIRS.into(), true)));
    assert!(!no.did().contains(&"save".to_string()));
}

#[test]
fn a_task_that_cannot_be_kept_as_a_file_is_not_moved() {
    let pretend = Pretend { fails: Some("save"), ..Pretend::with(Some((THEIRS, true))).yes() };
    assert!(setup::setup(&pretend, false).is_err());
    assert_eq!(pretend.now_runs(), Some((THEIRS.into(), true)));
}

#[test]
fn a_recorder_that_does_not_fit_is_not_moved() {
    let newer = Pretend::with(Some((THEIRS, true))).yes();
    *newer.history.borrow_mut() = Ok(History { form: Some(5), known: 4 });
    setup::setup(&newer, false).unwrap();
    assert!(newer.did()[0].starts_with("told: A newer version"), "{:?}", newer.did());

    let unknown = Pretend::with(Some((THEIRS, true))).yes();
    *unknown.history.borrow_mut() = Err("unreadable".into());
    assert_eq!(setup::setup(&unknown, false), Err("unreadable".into()));

    let elsewhere = Pretend::with(Some((THEIRS, true))).yes();
    elsewhere.task.borrow_mut().as_mut().unwrap().arguments = r#"-m agent_resource_monitor --home "D:\other place" collect --if-due"#.into();
    setup::setup(&elsewhere, false).unwrap();
    assert!(elsewhere.did()[0].starts_with("told: The recorder's task keeps"), "{:?}", elsewhere.did());
    for pretend in [newer, unknown, elsewhere] {
        assert_eq!(pretend.now_runs(), Some((THEIRS.into(), true)));
    }
}

#[test]
fn the_folder_of_the_history_is_compared_before_a_move() {
    let fits = History { form: Some(4), known: 4 };
    let task = |arguments: &str| Task { program: THEIRS.into(), arguments: arguments.into(), on: true };
    let named = r#"-m agent_resource_monitor --home "D:\My Place" collect"#;
    assert_eq!(may_move(&task("-m x collect"), None, fits), Move::Ask);
    assert_eq!(may_move(&task(named), Some(r"d:\my place\"), fits), Move::Ask);
    assert_eq!(may_move(&task(r"-m x --home D:\here collect"), Some(r"D:\here"), fits), Move::Ask);
    assert_eq!(may_move(&task(r"-m x --home=D:\here collect"), Some(r"D:\here"), fits), Move::Ask);
    assert_eq!(may_move(&task(named), None, fits), Move::Elsewhere);
    assert_eq!(may_move(&task("-m x collect"), Some(r"D:\here"), fits), Move::Elsewhere);
    assert_eq!(may_move(&task("-m x collect"), None, History { form: None, known: 4 }), Move::Ask, "no history yet");
    assert_eq!(may_move(&task("-m x collect"), None, History { form: Some(3), known: 4 }), Move::Ask);
}

#[test]
fn the_shortcut_of_the_older_tray_program_goes_on_a_yes_only() {
    for (answer, gone) in [(true, true), (false, false)] {
        let pretend = Pretend { shortcut: Cell::new(true), answer, ..Pretend::with(Some((OURS, true))) };
        setup::setup(&pretend, false).unwrap();
        assert!(pretend.did()[0].contains("the shortcut"));
        assert_eq!(!pretend.shortcut.get(), gone);
    }
}

// ---------- an update ----------

#[test]
fn an_update_puts_both_switches_back() {
    for recording in [true, false] {
        for startup in [true, false] {
            for uninstalls in [true, false] {
                let pretend = Pretend { startup: Cell::new(startup), ..Pretend::with(Some((OURS, recording))) };
                if uninstalls {
                    assert!(setup::before_uninstall(&pretend, false, false).unwrap()); // "Uninstall before installing"
                    assert_eq!((pretend.now_runs(), pretend.startup.get()), (None, false));
                } else {
                    setup::before_update(&pretend).unwrap();
                    assert_eq!(pretend.now_runs(), Some((OURS.into(), false)), "no run starts while files are missing");
                }
                setup::setup(&pretend, true).unwrap();
                let on = pretend.now_runs().is_some_and(|(program, on)| program == OURS && on);
                assert_eq!((on, pretend.startup.get()), (recording, startup), "uninstalls: {uninstalls}");
                assert_eq!(*pretend.note.borrow(), None);
                assert!(quiet(&pretend), "{:?}", pretend.did());
            }
        }
    }
}

#[test]
fn an_update_after_an_interrupted_one_still_knows_how_the_switches_stood() {
    for uninstalls in [true, false] {
        let pretend = Pretend { startup: Cell::new(true), ..Pretend::with(Some((OURS, true))) };
        for _ in 0..3 {
            pretend.now.set(pretend.now.get() + FRESH_MS / 2); // each attempt counts from its own start
            if uninstalls { drop(setup::before_uninstall(&pretend, false, false)) } else { setup::before_update(&pretend).unwrap() }
        }
        setup::setup(&pretend, true).unwrap();
        assert_eq!((pretend.now_runs(), pretend.startup.get()), (Some((OURS.into(), true)), true));
    }
}

#[test]
fn the_app_repairs_an_interrupted_update_and_says_so() {
    let pretend = Pretend { startup: Cell::new(true), ..Pretend::with(Some((OURS, true))) };
    setup::before_update(&pretend).unwrap();
    pretend.did.borrow_mut().clear();
    setup::start(&pretend).unwrap();
    assert_eq!(pretend.now_runs(), Some((OURS.into(), true)));
    assert!(pretend.did().last().unwrap().starts_with("told: An update of this app was interrupted"));
    pretend.did.borrow_mut().clear();
    setup::start(&pretend).unwrap();
    assert_eq!(pretend.did(), Vec::<String>::new(), "only once");
}

#[test]
fn recording_that_was_left_off_is_told_also_after_another_update() {
    for uninstalls in [true, false] {
        for task in [Some((OURS, false)), None] {
            let pretend = Pretend::with(task).note(true, false, 2 * FRESH_MS);
            if uninstalls { drop(setup::before_uninstall(&pretend, false, false)) } else { setup::before_update(&pretend).unwrap() }
            setup::before_update(&pretend).unwrap(); // and that one was interrupted as well
            setup::setup(&pretend, false).unwrap();
            assert!(!pretend.now_runs().is_some_and(|(_, on)| on), "nothing is turned on without a person");
            assert!(pretend.did().last().unwrap().starts_with("told: An update of this app was interrupted some time ago"), "{:?}", pretend.did());
            assert_eq!(*pretend.note.borrow(), None);
        }
    }
    let on_since = Pretend::with(Some((OURS, true))).note(true, false, 2 * FRESH_MS);
    setup::before_update(&on_since).unwrap();
    setup::setup(&on_since, false).unwrap();
    assert!(quiet(&on_since) && on_since.now_runs().unwrap().1, "a person turned it on again: {:?}", on_since.did());

    let between = Pretend::with(Some((OURS, false))).note(true, false, 2 * FRESH_MS);
    setup::before_update(&between).unwrap();
    setup::record(&between, true).unwrap(); // in the menu, after that update was interrupted
    for way in [setup::start as fn(&dyn World) -> _, |world| setup::setup(world, false)] {
        between.did.borrow_mut().clear();
        *between.note.borrow_mut() = Some(Note { recording: false, startup: false, left_off: true, at_ms: NOW });
        way(&between).unwrap();
        assert!(!between.did().iter().any(|what| what.contains("nothing was recorded")), "{:?}", between.did());
    }
}

#[test]
fn an_uninstall_that_was_called_off_late_is_noticed_by_the_app() {
    for age in [0, 2 * FRESH_MS] {
        let pretend = Pretend { startup: Cell::new(true), ..Pretend::with(Some((OURS, true))) };
        assert!(setup::before_uninstall(&pretend, false, false).unwrap());
        pretend.now.set(pretend.now.get() + age);
        setup::start(&pretend).unwrap(); // its files are still there
        assert_eq!((pretend.now_runs().is_some(), pretend.startup.get()), (age == 0, age == 0));
        assert!(pretend.did().last().unwrap().starts_with("told: An update of this app was interrupted"), "{:?}", pretend.did());
    }
    let later = Pretend::default().note(true, true, 9 * FRESH_MS);
    setup::setup(&later, false).unwrap();
    assert!(later.did().iter().all(|what| !what.starts_with("told")), "a new installation after an old uninstall: {:?}", later.did());
}

#[test]
fn an_app_with_missing_files_turns_nothing_on_and_says_so() {
    let pretend = Pretend { unfinished: true, ..Pretend::with(Some((OURS, false))).note(true, true, 0) };
    setup::start(&pretend).unwrap();
    assert_eq!((pretend.now_runs(), pretend.startup.get()), (Some((OURS.into(), false)), false));
    assert!(pretend.did().len() == 1 && pretend.did()[0].contains("some of its files are missing"), "{:?}", pretend.did());
    let pretend = Pretend { unfinished: false, ..pretend };
    setup::setup(&pretend, true).unwrap(); // the setup file, once more
    assert_eq!((pretend.now_runs(), pretend.startup.get()), (Some((OURS.into(), true)), true));
}

#[test]
fn a_note_of_two_hours_changes_nothing() {
    for way in [setup::start as fn(&dyn World) -> _, |world| setup::setup(world, false)] {
        let pretend = Pretend::with(Some((OURS, false))).note(true, true, 2 * FRESH_MS);
        way(&pretend).unwrap();
        assert_eq!((pretend.now_runs(), pretend.startup.get()), (Some((OURS.into(), false)), false));
        let did = pretend.did();
        assert_eq!((did.len(), did[0].as_str()), (2, "note gone"));
        assert!(did[1].starts_with("told: An update of this app was interrupted some time ago"), "nobody turned recording off: {did:?}");
    }
    let off = Pretend::with(Some((OURS, false))).note(false, true, 2 * FRESH_MS);
    setup::start(&off).unwrap();
    assert_eq!(off.did(), ["note gone"], "it was off before");
}

#[test]
fn one_switch_that_fails_does_not_keep_the_other_from_coming_back() {
    for (fails, task, startup) in [("put", None, true), ("startup on", Some((OURS.to_string(), true)), false)] {
        let pretend = Pretend { fails: Some(fails), ..Pretend::default().note(true, true, 0) };
        assert_eq!(setup::setup(&pretend, true), Err(format!("{fails} failed")));
        assert_eq!((pretend.now_runs(), pretend.startup.get()), (task, startup));
        assert!(pretend.note.borrow().is_some(), "the next start tries again");
    }
}

#[test]
fn the_app_does_not_start_while_files_are_replaced() {
    let setup = |runs, note: Option<u64>| {
        let pretend = Pretend { setup: runs, ..Pretend::default() };
        setup::is_under_way(&if let Some(age) = note { pretend.note(true, true, age) } else { pretend })
    };
    assert!(setup(true, Some(0)));
    assert!(!setup(false, Some(0)), "it was interrupted, and the app repairs it");
    assert!(!setup(true, None), "the last page of setup starts the app");
    assert!(!setup(true, Some(2 * FRESH_MS)));
}

#[test]
fn a_note_stays_until_its_switches_are_back() {
    let pretend = Pretend { fails: Some("on"), ..Pretend::with(Some((OURS, false))).note(true, false, 0) };
    assert!(setup::start(&pretend).is_err());
    assert!(pretend.note.borrow().is_some());
}

#[test]
fn a_note_does_not_take_the_recorder_from_another_copy() {
    let pretend = Pretend::with(Some((THEIRS, true))).note(true, false, 0);
    setup::setup(&pretend, false).unwrap();
    assert_eq!(pretend.now_runs(), Some((THEIRS.into(), true)));
}

#[test]
fn an_update_waits_for_what_runs() {
    let pretend = Pretend { app_until: Cell::new(NOW + 90_000), python_until: Cell::new(NOW + 200_000), ..Pretend::with(Some((OURS, true))) };
    setup::before_update(&pretend).unwrap();
    let mut did = pretend.did();
    assert!(did.iter().filter(|what| *what == "exit").count() > 10, "an app that is just starting does not hear it the first time");
    did.dedup();
    assert_eq!(did, ["note", "exit", "off"]);
    assert!(pretend.now.get() >= NOW + 200_000);
}

#[test]
fn an_update_that_cannot_go_on_changes_nothing() {
    let app = Pretend { app_until: Cell::new(u64::MAX), ..Pretend::default() };
    let python = Pretend { python_until: Cell::new(u64::MAX), ..Pretend::default() };
    for (stuck, word) in [(app, "The app is still running"), (python, "The recorder or the page")] {
        *stuck.task.borrow_mut() = Some(Task { program: OURS.into(), arguments: String::new(), on: true });
        stuck.startup.set(true);
        assert!(setup::before_update(&stuck).unwrap_err().starts_with(word));
        assert!(stuck.now.get() - NOW <= setup::EXIT_MS + setup::RUN_MS + 6000, "it does not wait for ever");
        assert_eq!((stuck.now_runs(), stuck.startup.get()), (Some((OURS.into(), true)), true));
        assert_eq!(*stuck.note.borrow(), None);
    }
}

#[test]
fn setup_waits_longer_for_the_app_than_the_app_for_its_server() {
    assert!(u128::from(setup::EXIT_MS) >= shell::PATIENCE.as_millis() + 10_000);
}

#[test]
fn another_copy_keeps_its_recorder_during_an_update_and_an_uninstall() {
    for way in [setup::before_update as fn(&dyn World) -> _, |world| setup::before_uninstall(world, true, true).map(drop), |world| setup::before_uninstall(world, false, true).map(drop)] {
        let pretend = Pretend::with(Some((THEIRS, true)));
        way(&pretend).unwrap();
        assert_eq!(pretend.now_runs(), Some((THEIRS.into(), true)));
        assert!(!pretend.note.borrow().as_ref().unwrap().recording);
    }
}

// ---------- uninstalling ----------

#[test]
fn uninstalling_removes_what_this_copy_registered() {
    let pretend = Pretend { startup: Cell::new(true), ..Pretend::with(Some((OURS, true))) };
    assert_eq!(setup::before_uninstall(&pretend, false, false), Ok(true));
    assert_eq!((pretend.now_runs(), pretend.startup.get()), (None, false));
    assert!(quiet(&pretend));
}

#[test]
fn a_broken_copy_can_still_be_uninstalled() {
    for (silent, answer) in [(true, false), (false, true)] {
        let hangs = Pretend { app_until: Cell::new(u64::MAX), startup: Cell::new(true), answer, ..Pretend::with(Some((OURS, true))) };
        assert!(setup::before_uninstall(&hangs, false, silent).is_err());
        assert_eq!((hangs.now_runs(), hangs.startup.get()), (None, false));
        assert!(hangs.note.borrow().as_ref().unwrap().recording, "a newer setup file can have started this");
        assert_eq!(quiet(&hangs), silent);
    }

    let unread = Pretend { fails: Some("read"), startup: Cell::new(true), ..Pretend::default() };
    assert!(setup::before_uninstall(&unread, false, true).is_err());
    assert!(!unread.startup.get());
}

#[test]
fn an_uninstall_that_a_person_calls_off_changes_nothing() {
    for update in [true, false] {
        let hangs = Pretend { app_until: Cell::new(u64::MAX), startup: Cell::new(true), ..Pretend::with(Some((OURS, true))) };
        assert_eq!(setup::before_uninstall(&hangs, update, false), Ok(false));
        assert_eq!((hangs.now_runs(), hangs.startup.get()), (Some((OURS.into(), true)), true));
        assert_eq!(*hangs.note.borrow(), None);
    }
}

#[test]
fn an_uninstall_that_is_part_of_an_update_keeps_both_entries() {
    let pretend = Pretend { startup: Cell::new(true), ..Pretend::with(Some((OURS, true))) };
    assert_eq!(setup::before_uninstall(&pretend, true, true), Ok(true));
    assert_eq!((pretend.now_runs(), pretend.startup.get()), (Some((OURS.into(), false)), true));
}

// ---------- the menu ----------

#[test]
fn a_click_on_record_history() {
    let other = Whose::Other(THEIRS.into());
    for (whose, recording, want, click) in [
        (&Whose::Nobody, false, true, Click::Create),
        (&Whose::Nobody, false, false, Click::Nothing),
        (&Whose::Ours, false, true, Click::Turn(true)),
        (&Whose::Ours, true, false, Click::Turn(false)),
        (&Whose::Ours, true, true, Click::Nothing),
        (&other, true, false, Click::AskToMove),
        (&other, true, true, Click::AskToMove),
        (&other, false, true, Click::AskToMove),
    ] {
        assert_eq!(at_click(whose, recording, want), click, "{whose:?} {recording} {want}");
    }
}

#[test]
fn the_switch_shows_and_changes_what_is_there_now() {
    let pretend = Pretend::with(Some((OURS, true)));
    setup::record(&pretend, false).unwrap();
    assert_eq!(pretend.now_runs(), Some((OURS.into(), false)));
    pretend.task.borrow_mut().as_mut().unwrap().on = true; // somebody else turns it on meanwhile
    setup::record(&pretend, true).unwrap();
    assert_eq!(pretend.did(), ["off"], "there was nothing left to do");

    let none = Pretend::default();
    setup::record(&none, true).unwrap();
    assert_eq!(none.now_runs(), Some((OURS.into(), true)));
}

#[test]
fn the_switch_asks_before_it_takes_the_recorder_of_another_copy() {
    for want in [true, false] {
        let no = Pretend::with(Some((THEIRS, !want)));
        setup::record(&no, want).unwrap();
        assert_eq!(no.now_runs(), Some((THEIRS.into(), !want)));
        let yes = Pretend::with(Some((THEIRS, !want))).yes();
        setup::record(&yes, want).unwrap();
        assert_eq!(yes.now_runs(), Some((OURS.into(), want)));
        let word = if want { "recording is then on" } else { "recording is then off" };
        assert!(yes.did()[0].contains(word), "{}", yes.did()[0]);
        assert_eq!(yes.did()[1..], ["save", "put"]);
    }
}

#[test]
fn a_start_that_windows_does_not_allow_says_where_to_turn_it_on() {
    let pretend = Pretend { blocked: Cell::new(true), ..Pretend::default() };
    setup::set_startup(&pretend, true).unwrap();
    assert!(pretend.did()[1].contains("Task Manager, Startup apps"), "{:?}", pretend.did());
    setup::set_startup(&pretend, false).unwrap();
    assert_eq!(pretend.did().len(), 3);
}

#[test]
fn only_an_entry_for_this_very_program_counts() {
    let app = r"C:\My Apps\agent-resource-monitor.exe";
    assert!(startup::starts(&startup::entry(app), app));
    assert!(startup::starts(&startup::entry(&app.to_uppercase()), app));
    assert!(startup::starts(&format!("{app} --quiet"), app), "without quotes, as a person may write it");
    for other in ["", "\"", r#""C:\Other\agent-resource-monitor.exe" --quiet"#, r#""C:\My Apps\agent-resource-monitor.exe.old""#, r"C:\My"] {
        assert!(!startup::starts(other, app), "{other}");
    }
    assert!(startup::allowed(None) && startup::allowed(Some(&[])) && startup::allowed(Some(&[2, 0, 0])) && startup::allowed(Some(&[6])));
    assert!(!startup::allowed(Some(&[3, 0, 0])) && !startup::allowed(Some(&[7])));
}

#[test]
fn the_menu_has_a_line_for_each_known_browser_that_is_there() {
    let listed: Vec<(String, String)> = [
        ("Mozilla Firefox", r#""C:\Firefox\firefox.exe""#),
        ("Google Chrome", r#""C:\gone\chrome.exe""#),
        ("Google Chrome", r"C:\Chrome\chrome.exe"),
        ("Microsoft Edge Beta", r#""C:\gone\msedge.exe""#),
        ("Arc", r#""C:\Arc\arc.exe""#),
        ("Microsoft Edge", r#""C:\Edge\msedge.exe""#),
    ]
    .map(|(name, command)| (name.into(), command.into()))
    .into();
    let lines = browsers::lines(&listed, |program: &Path| !program.starts_with(r"C:\gone"));
    let lines: Vec<(&str, PathBuf)> = lines.into_iter().map(|browser| (browser.line, browser.program)).collect();
    let expected = [("Open in Edge", r"C:\Edge\msedge.exe"), ("Open in Chrome", r"C:\Chrome\chrome.exe"), ("Open in Firefox", r"C:\Firefox\firefox.exe")];
    assert_eq!(lines, expected.map(|(line, program)| (line, PathBuf::from(program))));
}

#[test]
fn the_icon_says_whether_it_records() {
    assert_eq!(decide::tooltip("Name", "1.0", true), "Name 1.0 - recording on");
    assert_eq!(decide::tooltip("Name", "1.0", false), "Name 1.0 - recording off");
    assert!(decide::tooltip(shell::names::NAME, env!("CARGO_PKG_VERSION"), false).len() < 64, "older parts of Windows cut it there");
    let gray = decide::gray(&[255, 0, 0, 255, 0, 0, 0, 0]);
    assert_eq!((gray[0], gray[0] == gray[1] && gray[1] == gray[2], gray[3]), (129, true, 255));
    assert_eq!(gray[4..], [110, 110, 110, 0], "what was clear stays clear");
}

// ---------- commands, the task and the log ----------

#[test]
fn what_setup_can_start() {
    let command = |text: &str, test| named(&text.split(' ').map(String::from).collect::<Vec<_>>(), test);
    for test in [false, true] {
        assert_eq!(command("before-update", test), Some(Command::BeforeUpdate { silent: false }));
        assert_eq!(command("setup --silent", test), Some(Command::Setup { silent: true }));
        assert_eq!(command("before-uninstall --update --silent", test), Some(Command::BeforeUninstall { update: true, silent: true }));
        assert_eq!(command("before-uninstall", test), Some(Command::BeforeUninstall { update: false, silent: false }));
        assert_eq!(command("quit", test), Some(Command::Quit));
        for none in ["", "--quiet", "--exit", "--quiet setup", "recorder", "recorder maybe"] {
            assert_eq!(command(none, test), None, "{none}");
        }
    }
    assert_eq!(command("recorder on", true), Some(Command::Record(true)));
    assert_eq!(command("startup off", true), Some(Command::Startup(false)));
    for only_for_tests in ["recorder on", "startup off", "status"] {
        assert_eq!(command(only_for_tests, false), None);
    }
}

#[test]
fn the_task_names_this_copy_and_can_hold_any_folder() {
    let words = ["-B", "-m", "agent_resource_monitor", "--home", r"C:\R&D <x>\my history"].map(String::from);
    let arguments = here::arguments(&words);
    assert_eq!(arguments, r#"-B -m agent_resource_monitor --home "C:\R&D <x>\my history" collect --if-due"#);
    let text = recorder::written(r"C:\R&D\pythonw.exe", &arguments, r"C:\R&D", "2027-01-01T00:00:00", false);
    assert!(text.contains(r"<Command>C:\R&amp;D\pythonw.exe</Command>") && text.contains("&lt;x&gt;") && !text.contains("R&D"));
    assert!(text.contains("<Enabled>false</Enabled>") && text.contains("<Priority>4</Priority>") && text.contains("<Interval>PT1M</Interval>"));
}

#[test]
fn the_log_keeps_its_newer_half_in_whole_lines() {
    assert_eq!(log::cut("one\ntwo\n", 100), "one\ntwo\n");
    let long: String = (0..1000).map(|n| format!("line {n} äöü\n")).collect();
    let cut = log::cut(&long, 4000);
    assert!(cut.len() <= 2000 && cut.len() > 1900 && cut.starts_with("line ") && cut.ends_with("line 999 äöü\n"));
    for limit in 20..60 {
        log::cut(&long, limit); // a cut inside a letter is no error
    }
}
