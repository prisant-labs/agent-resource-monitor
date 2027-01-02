# Agent instructions

Agent Resource Monitor is a Windows tool that shows which agent session, helper process or leftover is using memory, CPU and GPU, and keeps a history. It is Python 3.12 with `psutil` and `pywin32`.

## Commands

```powershell
python -m unittest                               # all tests, a few seconds
python -m agent_resource_monitor collect         # take one sample
python -m agent_resource_monitor status          # show the last sample
python demo/build.py                             # build the demo again, after any change to the page or its data
python demo/build.py --serve                     # the real screen on an invented PC, for work on the page
```

The Windows app in `shell/` is being built and is not released. It needs Rust, and its first build takes minutes. In the folder `shell`:

```powershell
cargo build --release --locked -j 4                                                       # the app
cargo test --release --locked -j 4                                                        # its tests. Also with: --features test-copy
cargo build --release --locked -j 4 --features test-copy --bin agent-resource-monitor-test  # the copy that tests may start
```

On the owner's PC, add `--offline`, start it at low priority, and ask when a package is missing. `python scripts/measure-app.py gate --exe EXE --work DIR` measures the test copy, and ends with an error when a limit or a check of the gate does not hold, or was not measured. It opens windows for some minutes, so say so before.

`scripts/build-app.ps1 -Out FOLDER` builds the setup file, and needs `npm ci --prefix shell/setup-tools` once. Never start a setup file on the owner's PC. CI installs the one of the test copy.

`python scripts/bundle.py build FOLDER --copy test` builds the Python folder of the app. It downloads three packages with fixed checksums into `build/parts`, and only once.

The `python` you use needs `psutil` and `pywin32` (`python -m pip install psutil pywin32`). Without `psutil`, two of the live tests fail and the memory a stop would free is only estimated. The tests of `web/list.js` and `web/charts.js` need Node and are skipped without it.

Set `AGENT_RESOURCE_MONITOR_HOME` to a scratch folder before running **any** command during development. Otherwise the sample goes into the user's real history. If the schema changed, even `status` upgrades the real database, and the installed recorder then refuses it.

## Rules

- Read [docs/safety-model.md](docs/safety-model.md) before changing what the tool reads, stores or stops.
- Never stop a process or a session unless the user asked for that one. A test may end only a process it started.
- Do not run `scripts/register-task.ps1` unasked. It changes the machine's scheduled tasks.
- This repository is public. Keep real session titles, folder names and command lines out of code, tests and commits.
- `_local/` is gitignored working space. Do not commit it.
- A new feature comes with an example on the sample PC, in `demo/pc.py`. [demo/README.md](demo/README.md) says how. The tests notice a missing field, kind, setting or request, but not a new condition inside existing code. Look at the demo before you merge.

## Where things are

| File | Job |
|---|---|
| `agent_resource_monitor/machine.py` | Reads Windows and shows notifications. The only module with system calls |
| `agent_resource_monitor/sessions.py` | Reads Claude Code's session files, trusting nothing in them |
| `agent_resource_monitor/owners.py` | Gives each process one owner. Pure functions |
| `agent_resource_monitor/origins.py` | Which processes belong to ChatGPT and Codex, and what started them. For reading only. Pure functions |
| `agent_resource_monitor/codex_jobs.py` | Reads which sessions gave work to a server of the Codex plugin, trusting nothing in its files. Off by default |
| `agent_resource_monitor/capture.py` | The short recording that a person starts: one thread, in memory only |
| `agent_resource_monitor/usage.py` | CPU and GPU averages between two readings. Pure functions |
| `agent_resource_monitor/warning.py` | When to warn about memory, and the text. Pure functions |
| `agent_resource_monitor/slowdown.py` | When the PC counts as slow, from its totals alone. Pure functions |
| `agent_resource_monitor/stop.py` | What may be stopped, the checks, and the stop itself |
| `agent_resource_monitor/fileinfo.py` | What a program file says about itself, read from its bytes. Pure functions |
| `agent_resource_monitor/places.py` | Which folders and program files the screen may show or read, the texts for a refusal, and what programs of Windows usually are. The only way to File Explorer |
| `agent_resource_monitor/screen.py` | The screen's local web server. The page is in `web/` |
| `agent_resource_monitor/web/list.js` | Search, filters, order and groups of the list. Pure functions, tested by `tests/list_test.js` |
| `agent_resource_monitor/web/charts.js` | The geometry of the charts. Pure functions, tested by `tests/charts_test.js` |
| `agent_resource_monitor/web/combined.js`, `record.js` | ChatGPT and Codex together, and the short recording. Nothing in them may lead to a stop |
| `agent_resource_monitor/web/details.js` | The details beside the list, the times of a row, and what keeps the page still under the pointer |
| `agent_resource_monitor/web/places.js` | The buttons that open File Explorer, and what the programs of a row are |
| `agent_resource_monitor/web/overview.js` | The three columns of the start page, by what a stop would need |
| `agent_resource_monitor/web/history.js`, `settings.js`, `ui.js`, `page.js` | The History page and the small charts, the Settings page, shared helpers, and the rest. `page.js` loads last and starts the others |
| `tray/Tray.cs` | The tray program. It starts and stops the screen, and turns the recorder's task and its own start with Windows on and off. `scripts/build-tray.ps1` builds it, and `tests/test_tray.py` checks that it compiles |
| `shell/` | The Windows app: a tray icon, and a window with the page of the screen. `life.rs` decides what comes next, `server.rs` starts the screen, `window.rs` holds the rules of the window, `names.rs` the names of both copies and the start options of the engine |
| `shell/src/decide.rs`, `setup.rs`, `here.rs` | The two switches, and what the setup file does with them. `decide.rs` decides and is pure, `setup.rs` carries it out against the interface `World`, and `here.rs` is the real PC |
| `shell/src/recorder.rs`, `startup.rs`, `browsers.rs`, `commands.rs` | The scheduled task, the start at sign-in, the browsers of the menu, and the commands for the setup file |
| `tests/check_switches.py` | Tries the switches on a real Windows. On GitHub's PC only |
| `scripts/measure-app.py` | Measures the app: memory with the window open and closed, connections, and the start options of the engine. `tests/test_measure.py` tests its rules without a window |
| `scripts/build-app.ps1`, `shell/tauri.setup.conf.json`, `shell/windows/` | Build the setup file. The hooks in `hooks.nsh` only start commands of the app and delete folders |
| `scripts/bundle.py`, `scripts/bundle-parts.json` | Build the folder that the installed app brings, with a Python of its own. The second file has the addresses and checksums of the packages |
| `agent_resource_monitor/history.py` | The figures behind the charts, from raw samples and hours together |
| `agent_resource_monitor/store.py` | SQLite schema, settings and the hourly roll-up |
| `agent_resource_monitor/collector.py` | One run, from reading to storing |
| `demo/pc.py` | The sample PC: invented processes, sessions and history |
| `demo/build.py`, `demo/api.js` | Build the demo, and answer its page in place of the server |
| `demo/pictures.py`, `site/` | Pictures and browser checks of the demo, and the website. The README and the website share `docs/images` |
| `tests/test_words.py`, `tests/test_demo.py` | Every word of the code is on its list, the sample PC has an example of each, and the demo is up to date |
| `tests/run_all.py` | What CI runs. It fails when a test was skipped |
| `tests/check_bundle.py` | Takes a sample with a folder that `scripts/bundle.py` built, and checks that it uses and writes nothing outside of its places |
| `tests/test_setup.py`, `tests/check_installed.py` | The configuration and the hooks of the setup file, and an installation with updates on GitHub's PC only |

## Versions

The version lives in `agent_resource_monitor/__init__.py` and follows Semantic Versioning. Between versions it ends in `.dev0`.

To make a version:

1. Set the number, and move the `Unreleased` notes in `CHANGELOG.md` under it.
2. Run `python demo/build.py`, then `python demo/pictures.py`, and look at the demo and the pictures. The tests refuse a released version whose pictures show another demo.
3. Merge, and tag that commit `vX.Y.Z`. Wait until CI has passed for the tag.
4. Create the GitHub release. This starts `.github/workflows/pages.yml`, which publishes the website and the demo of that tag. It stops when the tag, the code and the demo differ in their version.
5. `scripts/build-version.ps1 -Tag vX.Y.Z` puts the tray program into `_local/_exe/`. For the setup file, check out the tag in a worktree of its own and run `scripts/build-app.ps1 -Out` with that folder.

Tags and releases need the owner's yes. The website and the demo on the web always show the last release, and `demo/index.html` on `main` shows `main`. To publish a release again, run the Pages workflow by hand with its tag. This needs two settings of the repository, made once: GitHub Actions as the source of Pages, and an environment `github-pages` that allows the branch `main` and tags named `v*`.

## Things that are easy to get wrong

- An unknown CPU or GPU figure is `NULL`, never 0.
- Judge the time since the last sample by `collector.watched_min`, not by the present setting, which may have changed since.
- Samples are not evenly spaced. An average over samples must weight each one by `sample.weight_ms`.
- An owner's hourly average divides by the hour's weight in `sample_hour`, not by the owner's own sample count. A processor average divides by the weight of the samples whose processor figure is known, `cpu_weight_ms` in an hour.
- Owners' GPU figures do not add up to the machine's, because each shows its busiest engine.
- A moment without owners goes into `totals`, never into `sample`. There it would lower every owner's hourly average.
- The totals are stored before the full reading, because Windows may end the run during it.
- The collector cannot raise its own priority on a full processor, because it never reaches its first line. The task has to start at normal priority.
- `owners.script_from_cmdline` must return nothing when it is unsure. A wrong word could be an argument.
- Tests of `collect` must pass `read_totals`, as `take` does. Otherwise they depend on how busy this PC is.
- A schema change needs a new `SCHEMA_VERSION` and a step in `MIGRATIONS`. People's history cannot be recreated. `store.connect` copies the database first, and changes nothing when it cannot.
- A sample without rows in `origin_sample` is from before version 4 of the schema, so nobody looked. It is not a sample without Codex, and must not count as one.
- Session titles must not reach a notification or an `event` row. `forget-titles` cannot delete them there.
- To run the screen in a test, pass `Monitor(only={...})` with the processes the test started. Only these and what is below them can then be stopped. A row such as `python.exe` also holds programs of the user, and is then refused.
- When it is not certain that a script runs a browser, it belongs to the person: `owners.is_automated`. A wrong "scripted" lets the stop of a session close their browser. A folder goes into `TOOL_PROFILES` only when the published code of the tool names it. Read options with `_options`, never by searching the command line.
- The bundled Python looks only where `python314._pth` says. It ignores `PYTHONPATH`, the working folder and every installed package. A new import of a package needs a line in `TAKEN` of `scripts/bundle.py`, and the job `bundle` fails without it only when a test or `check_bundle.py` uses the import.
- Every command but `history-form` opens the history and upgrades it. That one only reads, so that a setup file can ask first.
- The app of an installed copy is known by the full path of its file, `paths.shell_exe`, never by its name. What is not surely the app is not the monitor: it then keeps its Stop button, and a stop closes a window. The other mistake would hide a program of the user. The recorder is not recognised, because a script of the user could run with the same Python.
- `origins.py` never changes an owner, its label or its processes. A stop, the never-stop list and the history hang on them.
- Everything with a Stop button is drawn in `drawList`, before `listed` is set. A click of the mouse on one counts only when the mouse moved onto it, see the end of `details.js`. Do not work around that.
- `Monitor.series` is only tried, and never waited for except in `serve`. A series takes `Monitor.lock` anew for each row, compares with its own copy of the identities in `Monitor.several`, accepts no risk, and draws no page. `/api/call-off` must wait for no lock and no database.
- `capture.py` never takes `Monitor.lock` and never opens the database, so that neither a reading nor a stop waits for a recording.
- A path never comes from the page. `Monitor.open` and `Monitor.describe` take it from `Monitor.shown`, which holds what a drawn page showed. Never add a request that holds a path.
- Every path passes all checks of `places.check` before anything asks Windows about it. Even `os.path.exists` on a network path can sign in to another computer.
- Do not use Windows' own functions for the description of a program. They also open a language file in a folder beside it, which no check has looked at. `fileinfo.py` reads the one file that was checked.
- `places.py` turns each error into a fixed sentence, because the text of an `OSError` holds the path, and `Handler._answer` logs it.
- The sentence about what stays after a stop is in `afterText` of `page.js` only. The question and the result show it, so it has to be true before the stop and after it.
- The page's security policy forbids `eval`. In `demo/pictures.py`, a condition for `wait_for_function` therefore has to be a function, `() => ...`. A bare expression fails unless it is true at once.
- `demo/index.html` is built. After a merge conflict in it, build it again instead of resolving it.
- The demo has to come out the same on every PC. `demo/pc.py` uses fixed random numbers, and no sine or logarithm.
- A new reason not to stop something is either a limit (`stop.problems`) or a risk that a person can accept (`stop.risks`). Its `why` is logged, so it must not quote a title or a folder.
- How the page is arranged is stored as fixed words from `store.VIEW`. Never store a search or a folder there, because `forget-titles` cannot delete it.
- The page sets text with `textContent` only. Titles come from other programs.
- Do not start a built tray program to test it. One that runs already takes the call, and its switches change the real scheduled task and Startup folder. Load `tray/Tray.cs` into a test program, with another task name and folder.
- Everything that the page's server tells the app carries the number of its start. An old server can still end or speak after a new one was started, and must not count.
- Tauri reports success for a window that Windows could not make. Ask `window::current`, which waits for an answer of the window, and never only whether Tauri knows one.
- `window::trust` holds the one address that the window may show. It has to be empty as soon as that server has ended, because another program can then get the port.
- The app ends no process. A server that hangs while it starts has to end itself, so `_leave_when_left_alone` in `__main__.py` has to come before anything that can wait, such as the database.
- The app gets no capability of Tauri. Without one, the page in its window can call nothing. `tests/test_shell.py` checks it.
- The engine of the app's window takes only the last `--disable-features=`. Every feature to turn off belongs into the one list in `names.rs`, with Tauri's own three.
- Start only the test copy of the app, `agent-resource-monitor-test.exe`, never the other one. It needs a history folder of its own.
- A new check of the gate belongs into `verdict` in `scripts/measure-app.py`, with a test that it fails when it is missing. Until 2027-01-01, a right that the page should not have was written down and did not fail the gate.
- The setup file's configuration is not in `tauri.conf.json`, because every `cargo build` would then need the folder with the Python.
- The uninstaller deletes the history in one place of `hooks.nsh`. It needs the box or `/HISTORY`, no update, and a folder that is not empty. Keep it one place.
- In `shell/src/decide.rs`, a step that asks may never come out of a silent setup. The tests try every state.
- The note of the switches, `switches.json`, is merged with one that is still fresh and never simply replaced. An interrupted update has already turned the task off.
- Never open the tray's menu from the handler of its events. The menu then runs inside Tauri's event loop, and the app does nothing else until it closes. The switches are read when the right button goes down.
- The app starts the default browser through File Explorer. Below the app, a browser that the tool does not know would count as the monitor.
- To measure the app, its window has to be seen. The engine treats a covered window as hidden, and the page then stops reading.
- `collect()` shows no notification unless it is given `notify`. Keep it that way, so that tests stay silent.
