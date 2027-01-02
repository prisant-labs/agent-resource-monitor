//! Carries out what decide.rs says: for the switches in the menu, for the setup file, and at the start of the app.
//!
//! Everything goes through `World`, so that the tests can pretend a Windows. Nothing here ends a process.

use crate::decide::{self, Click, History, Move, Note, Seen, Step, Task, Whose};

/// How long the running app may take to exit. Its page's server can wait 90 seconds for a stop that is under way.
pub const EXIT_MS: u64 = 100_000;
/// How long a run of the recorder may take. Windows ends one after two minutes.
pub const RUN_MS: u64 = 150_000;

type Done = Result<(), String>;

/// Windows, the files of the app beside the history, and the person at this PC.
pub trait World {
    fn task(&self) -> Result<Option<Task>, String>;
    fn turn(&self, on: bool) -> Done;
    /// Make the task run this copy, in one step. It creates the task when there is none.
    fn put_task(&self, on: bool) -> Done;
    /// Keep the definition of the task as a file, and say where.
    fn save_task(&self) -> Result<String, String>;
    fn remove_task(&self) -> Done;

    /// Whether Windows starts this very program at sign-in.
    fn startup(&self) -> Result<bool, String>;
    /// Returns whether Windows will act as told. A person can turn a program off in Windows' own list.
    fn set_startup(&self, on: bool) -> Result<bool, String>;
    /// The shortcut that starts today's tray program.
    fn shortcut(&self) -> Option<String>;
    fn remove_shortcut(&self) -> Done;

    fn note(&self) -> Option<Note>;
    fn keep_note(&self, note: &Note) -> Done;
    fn drop_note(&self) -> Done;
    fn history(&self) -> Result<History, String>;

    /// The program of the tasks of this copy.
    fn ours(&self) -> String;
    /// The history folder that they name, if they name one.
    fn home(&self) -> Option<String>;

    /// Tell the running app to exit. Does nothing when none runs.
    fn tell_to_exit(&self) -> Done;
    fn app_runs(&self) -> bool;
    /// Whether a program runs from the Python folder of this copy.
    fn python_runs(&self) -> bool;
    fn now(&self) -> u64;
    /// A short wait.
    fn wait(&self);

    fn yes(&self, question: &str) -> bool;
    fn tell(&self, text: &str);
}

const BLOCKED: &str = "Windows has this app turned off in its own list of startup apps. Turn it on there: Task Manager, Startup apps.";

fn see(world: &dyn World) -> Result<(Option<Task>, Seen), String> {
    let task = world.task()?;
    let seen = Seen {
        whose: decide::whose(task.as_ref(), &world.ours()),
        recording: task.as_ref().is_some_and(|task| task.on),
        startup: world.startup()?,
        note: world.note(),
        shortcut: world.shortcut().is_some(),
        now: world.now(),
    };
    Ok((task, seen))
}

/// After the files are in place.
pub fn setup(world: &dyn World, silent: bool) -> Done {
    let (task, seen) = see(world)?;
    follow(world, task.as_ref(), decide::at_setup(&seen, silent))
}

/// When the app starts. Reads the note first, because there nearly always is none.
pub fn start(world: &dyn World) -> Done {
    if world.note().is_none() {
        return Ok(());
    }
    let (task, seen) = see(world)?;
    follow(world, task.as_ref(), decide::at_start(&seen))
}

fn follow(world: &dyn World, task: Option<&Task>, steps: Vec<Step>) -> Done {
    for step in steps {
        match step {
            Step::TurnRecordingOn => world.turn(true)?,
            Step::CreateTask => world.put_task(true)?,
            Step::StartWithWindows => drop(world.set_startup(true)?),
            Step::DropNote => world.drop_note()?,
            Step::SayItIsBack => world.tell(
                "An update of this app was interrupted. Recording and the start with Windows are set again as they were before it.",
            ),
            Step::AskToRecord => {
                let question = "Record which sessions and programs use this PC?\n\nA task of Windows then takes a sample every few \
                                minutes. The samples stay on this PC. \"Record history\" in the menu of the icon changes this at any time.";
                if world.yes(question) {
                    world.put_task(true)?;
                }
            }
            Step::AskToMove => {
                if let Some(task) = task {
                    move_here(world, task, task.on)?;
                }
            }
            Step::AskToStartWithWindows => {
                let question = "Show the icon of this app each time you sign in to Windows?\n\n\"Start with Windows\" in its menu changes this \
                                at any time. Recording does not need it.";
                if world.yes(question) {
                    set_startup(world, true)?;
                }
            }
            Step::AskAboutTheShortcut => {
                if let Some(place) = world.shortcut() {
                    let question = format!(
                        "The older tray program of this tool also starts with Windows, through this shortcut:\n{place}\n\nDelete the \
                         shortcut? The program itself stays."
                    );
                    if world.yes(&question) {
                        world.remove_shortcut()?;
                    }
                }
            }
        }
    }
    Ok(())
}

/// Let the task run this copy, if the history fits and the person agrees. The old definition is kept as a file first.
fn move_here(world: &dyn World, task: &Task, on: bool) -> Done {
    match decide::may_move(task, world.home().as_deref(), world.history()?) {
        Move::TooNew => {
            world.tell(
                "A newer version of this tool has written the history, and this version cannot read it. The recorder was not changed. \
                 Install the newest version.",
            );
            return Ok(());
        }
        Move::Elsewhere => {
            world.tell(
                "The recorder's task keeps its history in a folder of its own, and this app would use another one. The recorder was \
                 not changed.",
            );
            return Ok(());
        }
        Move::Ask => {}
    }
    let question = format!(
        "Another copy of this tool records the history of this PC.\n\nNow: {}\nThis app: {}\n\nLet this app record from now on? The history \
         stays where it is, and recording is then {}. The old task is kept as a file beside the history.",
        task.program,
        world.ours(),
        if on { "on" } else { "off" }
    );
    if world.yes(&question) {
        world.save_task()?;
        world.put_task(on)?;
    }
    Ok(())
}

/// The switch "Record history".
pub fn record(world: &dyn World, want: bool) -> Done {
    let task = world.task()?;
    let recording = task.as_ref().is_some_and(|task| task.on);
    match (decide::at_click(&decide::whose(task.as_ref(), &world.ours()), recording, want), &task) {
        (Click::Turn(on), _) => world.turn(on),
        (Click::Create, _) => world.put_task(true),
        (Click::AskToMove, Some(task)) => move_here(world, task, want),
        (Click::AskToMove | Click::Nothing, _) => Ok(()),
    }
}

/// The switch "Start with Windows".
pub fn set_startup(world: &dyn World, on: bool) -> Done {
    if !world.set_startup(on)? {
        world.tell(BLOCKED);
    }
    Ok(())
}

/// Write down how the switches stand. Returns whether this copy records now.
fn note_switches(world: &dyn World) -> Result<bool, String> {
    let task = world.task()?;
    let recording = decide::whose(task.as_ref(), &world.ours()) == Whose::Ours && task.is_some_and(|task| task.on);
    world.keep_note(&decide::note(world.note().as_ref(), recording, world.startup()?, world.now()))?;
    Ok(recording)
}

/// Before files are replaced: note the switches, and wait until nothing of this copy runs.
///
/// Setup stops when this gives an error. Nothing was replaced then, so both switches go back at once.
pub fn before_update(world: &dyn World) -> Done {
    let recording = note_switches(world)?;
    let cleared = clear(world, recording);
    if cleared.is_err() {
        setup(world, true)?;
    }
    cleared
}

fn clear(world: &dyn World, recording: bool) -> Done {
    world.tell_to_exit()?;
    let exited = ends(world, EXIT_MS, |world| world.app_runs());
    if recording {
        world.turn(false)?; // also when the app still runs, because an uninstaller goes on
    }
    if !exited {
        return Err("The app is still running. It may be finishing a stop. Choose Exit in the menu of its icon, and try again.".into());
    }
    if !ends(world, RUN_MS, |world| world.python_runs()) {
        return Err("The recorder or the page of this app is still running. Try again in a few minutes.".into());
    }
    Ok(())
}

/// Wait until something has ended, for so many milliseconds at most.
fn ends(world: &dyn World, patience: u64, runs: fn(&dyn World) -> bool) -> bool {
    let began = world.now();
    while runs(world) {
        if world.now().saturating_sub(began) >= patience {
            return false;
        }
        world.wait();
    }
    true
}

/// Before files are removed. Unless it is part of an update, what this copy registered in Windows goes too.
///
/// Setup goes on after an error, so that a broken copy can still be removed. Every step is therefore tried, and the
/// note stays: a newer setup file may have started this, and then puts the switches back.
pub fn before_uninstall(world: &dyn World, update: bool) -> Done {
    let noted = note_switches(world);
    let cleared = clear(world, matches!(noted, Ok(true)));
    let noted = noted.map(|_| ());
    if update {
        return noted.and(cleared);
    }
    let task = world.task().and_then(|task| match decide::whose(task.as_ref(), &world.ours()) {
        Whose::Ours => world.remove_task(),
        Whose::Nobody | Whose::Other(_) => Ok(()),
    });
    let startup = world.set_startup(false).map(|_| ());
    noted.and(cleared).and(task).and(startup)
}
