# Changelog

All notable changes to this project are documented in this file. The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and the project uses [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Added

- **Stop several at once:** the list on Processes has checkboxes for idle sessions and leftovers that need no second yes. The box above them ticks every row shown that has no warning.
- A bar below the list shows how many rows are ticked, what stopping them would free, and how many of them a search or filter hides. A tick goes when its row ends, works again or cannot be stopped this way any more, and the bar says why.
- One question names every row, with the ones that have a warning first. While they are stopped, the page shows how far it is, and **Stop no more** calls off the rest. So does closing the page or the monitor.
- Each row is a stop of its own, with every check right before it. One that is refused does not prevent the others. The result names the outcome of each, and the activity log has one row for each.
- **A copy before the history changes its form:** a new version that changes the database first copies it to a file beside it, such as `monitor-before-form-4.db`. If that is not possible, for example on a full disk, nothing is changed and the tool says why. The daily clean-up deletes the copy after 30 days, because it holds session titles. This version does not change the form, so it makes no copy for people who have version 0.7.0.

### Fixed

- Beside the details, the list was too wide for its place in windows of about 1700 pixels, and the Stop buttons lay over the figures.
- The question about a stop can open right under a mouse that rests. A click now confirms it only after the mouse moved onto its button.

## Unreleased, the Windows app

Not in any release yet. Nothing changes for people who run the tool from its folder.

- The source of an app with a tray icon and a window of its own that shows the page, and a script that measures how much memory it uses.
- The app counts as the monitor itself, with its window and everything below it, and can never be stopped. It is known by the place of its file and not by its name.
- A page's server that hangs or ends by itself no longer leaves the app without a working **Open**, and the window trusts the address of its own running server only.
- The measuring script fails when one of its checks fails or is missing, and starts the test copy of the app only.
- A script that builds the folder with the app's own Python. The command line has `--home FOLDER` and `history-form`, and `scripts/register-task.ps1` has `-Name`, `-HistoryFolder` and `-TakeOver`.

## [0.7.0] - 2026-12-31

### Added

- **ChatGPT and Codex together:** one part of the page adds up all their processes, also those in the rows of Claude sessions and leftovers. It says what started them, and how many copies of each tool Codex runs. Each process counts once. Nothing can be stopped there.
- With the new setting `codex_jobs`, that part also says which Claude sessions gave jobs to the Codex plugin since its server for that project started. It is off by default, because the file that says so also holds a piece of each task.
- **Record 30 seconds:** a short recording, started by a person, of the processor, paging, the disks and what programs read and write, once a second. It shows bursts that a sample every few minutes averages away. It can be cancelled, and nothing of it is stored.
- The details of a session or a leftover list the tools that Codex started in it, as the row of Codex did. The recorder stores them too, from this version on.
- The History tab has a chart of ChatGPT and Codex together, by what started them. It begins with the first sample of this version, and shows the time before as not recorded.
- The History tab shows how many copies of each tool Codex ran in a period and how much memory they held. It says how much of the period this covers.
- The table of these tools shows their private RAM, with a "~" when a part of it is estimated.
- The page has a navigation on the left: Overview, Processes, History, Activity, Settings and About. It can shrink to its icons, and it uses the whole width of the window.
- The time of the last reading and what this tool itself uses are always at the top.
- **Settings** is a page. A value that differs from its default has a button that sets it back. How long history and titles are kept and the never-stop list have none, because a reset could delete something or take a protection away.
- **About** shows the version and links to the code, the safety model, the changelog and the licence.
- **What can be stopped:** the start page sorts everything into three columns: low risk, work can be lost, and what cannot be stopped. Each column shows the few rows that hold most of its memory, or use most of the processor. A name leads to its details, and Stop asks the same question as in the list.
- Leftovers explain themselves, on the start page and in their details.
- The message about a slowdown has a button that leads to the short recording.
- **Details beside the list:** a click on a row shows its figures, folder, charts, tools and processes next to the list, and no longer inside it. The arrow keys, Enter and Escape work there too.
- The list shows when each row was started and when it was last active, and sorts by both.
- **Open folder** in the details of a session shows its folder in File Explorer. A folder on the network is refused, and the page says why.
- **What its programs are:** the details show each program of a row once, with where its file is and what the file says about itself. **Show file** selects the file in File Explorer and starts nothing. For programs of Windows such as `msmpeng.exe`, the list and the details say what they usually are.
- **Settings** shows where the folder, the database and the log of this tool are. A button copies each path, and one opens the folder.
- After a stop, the result says what stays, and not only what ended.
- A switch for the theme: light, dark or as Windows. The page remembers it. It now needs Chrome or Edge 123, Firefox 120, or a newer version.
- Each app has a sign of its own in the filter and in every row. The signs are our own drawings, and not the logos of the makers.

### Changed

- **New colours:** Claude is orange, Codex and ChatGPT are two shades of green, browsers are blue and leftovers are magenta. A colour now stands for an app only. What is chosen or at work, and the small charts, are in the colour of the text.
- **Busiest now** became the ranking by processor of the three columns. **ChatGPT and Codex together** is closed until you open it.
- The tab **Now** became two pages. **Overview** shows how full the memory is, and **Processes** has the list with the Stop buttons.
- The first start of this version upgrades the history file, and an older version cannot open it afterwards. To be able to go back, turn off **Record history**, close the screen, and copy the folder `~/.agent-resource-monitor` first.
- **Stop** is quiet in the list. It turns red where the pointer, the focus or the choice is, and in the details.
- The small line of the last 24 hours moved from the list into the details, and "Idle for" became "Last active".
- A search no longer opens rows. Each row names the processes that were found in it, and its details show these first.
- The details of a row call the sum of its working sets by that name, because shared pages count in each process. It was called RAM.
- One word stands for each figure of memory: **Committed**, **Would free** and **Working sets**. The README explains them. `status` calls the last one "working sets" too. It was "RAM".
- Processor use that no program was seen to use is called unattributed CPU, and the page names more reasons for it than programs that ended early.
- A leftover with a Codex server is called "Detached Codex server, launcher not known". It was called a Codex plugin runtime, which its shape alone does not prove.

### Fixed

- A refresh could move another Stop button under a pointer that rests on one, for example when the process below it had ended. The page now holds it in place. A click of the mouse also counts only when the mouse was moved onto that button.
- When Windows refused a stop, or nothing had ended yet, the result said "Only part of it was stopped". It now says that nothing ended, and otherwise how many processes did.
- The browser of a tool that keeps its profile in a folder of its own counted as yours, and a stop of your browser ended both. It now has the row "run by a script". This covers Gemini CLI, `chrome-devtools-mcp` and Playwright's MCP server, with the folders that they use by default. Such a browser now ends with the session that started it, also when Git Bash started it, and it can become a leftover. While it has a window, it needs a second yes everywhere, as before. Samples from before this change keep it with your browser.
- A browser of yours could count as run by a script when the name of an open file or an address held the text of an option such as `--headless`, or when an open file was in a temporary folder. Only the real options of the browser count now, and its real profile folder.
- A stop of a browser that a script runs could also end a browser of yours that was opened out of it. Yours now keeps its own row, and the question names it.
- When a newer reading could not be drawn, the older list stayed on the page, but its Stop buttons named the newer reading. The check before a stop then compared with something you had not seen. They now name the reading that the list shows.

## [0.6.0] - 2026-12-26

### Added

- The History tab ranks what slowed this PC most in the chosen period. It adds up the slowdowns by program, wherever it ran, and names sessions, Codex and others below. A click on a program marks its slowdowns in the charts.
- The README says how to pause the recording without the tray program, and what to do with an error message.
- What an agent starts through Git Bash now belongs to the row of its session. Windows can lose the parent of such a program. It then appeared as a leftover, a browser run by a script or a plain program. For this, the tool starts `ps.exe` of Git for Windows with each reading. It does so only while Git Bash runs, and only if Git was installed for the whole PC.

### Changed

- A stop of a session also ends these programs. When the session is idle, the question asks for a second yes. A leftover with such programs needs it too. A browser of yours that was opened this way keeps its own row and goes on.
- A session can no longer be stopped when it started this tool in this way. Before, that was refused only when Windows knew the parent.
- The figures of a session can rise with this version, and those of leftovers and programs fall, because the same programs are counted elsewhere. Older samples stay as they are.
- A stop is refused when it would end a process that was already running but was not in the question, whatever was accepted. It is also refused for one process that moved to another row since.
- When a process of the question no longer belongs to the target, it goes on, and the result says so.
- Reading the list of processes takes a fraction of a second and no longer several seconds. The recorder uses less of your PC, and the page and each stop answer sooner. If the fast way fails or takes longer than 20 seconds, the tool reads the list as before, and the activity log says so once a day. For an administrator, the tool always reads it as before.
- A program is now judged by the folder where its file really is, and no longer by the link that it was started through. If the file is in the Windows folder, the program cannot be stopped by its name. If only the link is there, it now can.

## [0.5.0] - 2026-12-25

### Added

- The menu of the tray program can open the page in Edge, Edge Beta, Chrome or Firefox. It offers those that are installed. **Open viewer** and a click on the icon still use the default browser. To get the new menu, build the tray program again.
- Two switches in the same menu. **Record history** pauses and resumes the scheduled task that records, and creates it if there is none. **Start with Windows** starts the tray program when you sign in.
- The text of the tray icon says when recording is off.
- A browser that a script runs has a row of its own, such as "Google Chrome, run by a script".
- The README lists every setting with its default and its range.

### Changed

- The row of a browser, such as "Google Chrome", no longer counts browsers that a script runs. Samples from before this change keep them together.

### Fixed

From a review of everything that can stop a program:

- A console window, `conhost.exe`, that was left behind can no longer be stopped as a leftover. Every program in it could have ended too.
- One tab of a browser that a session opened needs the second yes, because it can hold unsaved work. The same goes for a part of a session that has Codex in it or was started by it.
- Codex that a session starts after the question was opened now prevents the stop, like any other app.
- After a refresh, the button under the pointer stays that of the same process, also inside an open row.
- The word `claude` on the never-stop list protects the Claude app and other Claude programs inside a session, and no longer only outside.
- A browser that the screen opened itself is no longer counted as part of the monitor.
- A browser window that a script left behind is no longer called headless.
- The result of a stop appears on the page even when its question was closed before.
- The activity log keeps what was accepted when the checks refuse a stop. It also has a row for an answer to a page that was too old.

Other corrections:

- An hour in which every reading failed no longer disappears from the charts once its samples are old enough to be rolled up into hours.
- The first sample after a restart always stands for the present time between samples. It could stand for a longer one that had been lowered just before the restart.

## [0.4.0] - 2026-12-24

**Upgrading from 0.2.0 or later:** close the screen, get the new code and start the screen again. The database does not change, and the scheduled task stays as it is.

### Added

- Any row of the list can be stopped after a confirmation, not only idle sessions and leftovers. This includes sessions at work, Codex, browsers, the Claude app and other programs.
- One process of a row can be stopped with everything below it, such as the browsers that a session started.
- A second confirmation where work can be lost. The question names each risk, and the monitor itself refuses a stop whose risks were not accepted.
- The question names what was started from the target and goes on.
- A demo of the page on an invented PC, in one file: `demo/index.html`. Everything can be clicked, and nothing real is stopped. The tests fail when it is out of date, or when a new feature has no example in it.
- A website with a short tour and the demo, published with each release: https://projects.prisantlabs.com/agent-resource-monitor/
- A README with pictures.

### Changed

- In a narrow window the Stop buttons stay in view, while the other columns of the list scroll.
- The never-stop list protects every kind of row. It also protects whatever a listed session or program was started from.
- Processes that Windows marks as critical are never stopped. Neither are programs in the Windows folder, apart from shells and from tools that a session, a leftover or Codex started.

## [0.3.1] - 2026-12-24

**Upgrading from 0.2.0 or 0.3.0:** close the screen, get the new code and start the screen again. The database does not change, and the scheduled task stays as it is.

### Fixed

- Lowering the time between samples no longer logs a false "samples are missing" event. The next sample also stands for all the time since the one before, and keeps its processor figures.
- An hour that is rolled up keeps its lowest commit limit, as the charts show for newer hours, and no longer its highest. It also keeps the peaks of readings that failed. Hours that were rolled up before keep the old values.

## [0.3.0] - 2026-12-24

**Upgrading from 0.2.0:** close the screen, get the new code and start the screen again. The database does not change, and the scheduled task stays as it is.

### Added

- One list of everything that uses memory, in place of four separate tables. Each row opens to show its processes.
- Search by title, folder, program, helper package or process number. A row that matches only through one of its processes opens and marks it.
- Filters for Claude, Codex, ChatGPT, browsers, leftovers and other programs, and for sessions that are idle, working or waiting.
- Grouping by app, folder, parent folder or state, and a compact row height.
- Three tabs: Now, History and Activity. The tab, filters, grouping and row height are remembered between starts.
- History charts: committed memory and processor use by app over 24 hours, 7 days or 90 days, with the commit limit, slowdowns and their causes, and the ten sessions that held the most memory. Both charts can be read with the keyboard and as a table.
- The last 24 hours of each session as a small line in the list, and two charts at the top of an opened row.
- One block for each session, sized by its memory, and memory added up by folder. Choosing a folder shows only its sessions.
- Settings on the page, each with an explanation and its range. Words can be added to and removed from the never-stop list one at a time.

### Changed

- The page reads the PC every 30 seconds instead of every minute, counted from the end of the last reading. While History is open, it reads every 5 minutes.
- The never-stop list is read once more right before a stop ends its first process.
- A change to the never-stop list is logged as the word that was added or removed when it is made on the page.

### Known issues

Both are fixed in 0.3.1.

- Lowering the time between samples can log one false "samples are missing" event, because the recorder compares the last gap with the new value.
- Once samples are rolled up into hours, the commit limit shown for an hour is its highest, not its lowest. The two differ only when Windows changed the limit within that hour.

## [0.2.0] - 2026-12-23

**Upgrading:** follow [the steps in the README](README.md#upgrading-from-010). The scheduled task has to be registered again, or the recorder still stops while the processor is full. The database moves to schema version 3 when this version first opens it, and version 0.1.0 cannot open it after that.

### Added

- Slowdowns. One is recorded when processor use stays at 90 percent, or RAM at 95 percent, for about two minutes. It keeps its start, its end, its peak and up to three main causes. The `slow_cpu_pct` and `slow_ram_pct` settings change the limits, and 100 turns a limit off.
- The file name of the script that a main cause ran, such as `simulate.cjs`, without its folder or arguments. `forget-titles` and the `title_days` setting also delete these names.
- On the screen: a running slowdown at the top, the three owners that use the most processor time now, and the slowdowns of the last 7 days under Activity.
- The PC's totals are stored when a full reading fails or takes too long.

### Changed

- The PC is sampled every minute during a slowdown.
- The scheduled task runs at normal priority.

### Fixed

- The recorder stored nothing while other programs used the whole processor. Windows ran its task below normal priority, so it got no processor time.

## [0.1.0] - 2026-12-23

The first tagged version. There is no installer yet.

### Added

- A collector that records memory, CPU and GPU by owner into a local SQLite database, with `collect`, `status` and `settings` commands.
- Owners for agent sessions, leftovers, Codex, the Claude desktop app, browsers and other programs.
- Hourly roll-up of samples older than the retention setting, 90 days by default.
- A Windows notification when committed memory reaches 85 percent, naming the largest owners. The `warn_commit_pct` setting changes the limit, and `test-warning` shows a sample.
- The helpers inside Codex, with the number of copies, memory, CPU and age of each. They are kept as long as raw samples.
- `forget-titles`, which deletes the titles and folders of old sessions, and the `title_days` setting, which does it daily and is off by default.
- Databases from the first schema version are upgraded when the tool opens them.
- `screen`, a local page that shows sessions, leftovers, Codex helpers and other programs by memory, and can stop one idle session or leftover at a time after a confirmation. Every stop, refusal and cancellation is logged.
- A tray program that starts, opens and stops the screen, built on your PC by `scripts/build-tray.ps1`.
- An event when samples are missing although the PC was awake.
- A script that registers the collector as a scheduled task.
- `AGENTS.md` and a page on the safety model.
