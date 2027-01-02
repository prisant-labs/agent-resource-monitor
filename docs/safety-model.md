# Safety model

This page says what the tool may read, store and do. A change that breaks a rule here needs a change to this page first.

**The recorder only records and warns.** Only the screen can stop something, and only what a person chose and confirmed there. The screen can also change settings, including the never-stop list, and open File Explorer when a person clicks a button for it.

**The app that can be installed comes with version 0.9.0.** Sentences about the app, its setup file and an installed copy describe it. [install.md](install.md) says how to install, update and uninstall it.

**The installed app changes three things in Windows,** each after a question or a click that names it: the recorder's scheduled task, one entry that starts the app at sign-in, and its own files.

## What it reads

- The Windows process table, memory totals and GPU counters.
- The path and the command line of each program. For these the tool opens each process for a moment, with rights that only read. It gives neither where Windows refuses these rights, even if a lesser right would show the path. The programs of other users therefore stay without a path, which protects them from a stop. It never tries to open `lsass.exe`, which holds the secrets of the sign-in.
- Nothing else from the memory of a program, and never its environment.
- `~/.claude/sessions/*.json`, the small files Claude Code writes for each running session. It never opens the `.key` files beside them.
- The private memory of the processes in sessions, leftovers and Codex, and of a process that a person asks to stop, to show what stopping them would free.
- Command lines, in memory only, to tell what kind of program a process is.
- What a program file says about itself, only for the programs of the row whose details are open. **Folders and program files** below says how.
- Git Bash's own list of the programs that it runs for you, as described below. It holds process numbers and the paths of programs, and no arguments.
- By the tray program only: the list of installed browsers in the Windows registry, the state of the recorder's scheduled task, and whether Windows starts the tray program at sign-in.
- By the app only: the list of installed browsers in the Windows registry, the recorder's scheduled task with the program that it runs, and whether Windows starts the app at sign-in.

- Only while the setting `codex_jobs` is 1: two small files of the Codex plugin of Claude Code, as described below. It is 0 by default, and nothing of this is then opened.

It never reads the environment variables of another process, because they can hold passwords and keys.

### Git Bash's list

When Git Bash starts one of its own programs, such as `timeout.exe` or another `bash.exe`, a process in between exits at once. Windows then names a parent that no longer exists, and everything below that program is cut off from its session. Only Git Bash still knows which program really started it. Other programs that Git Bash starts, such as `node.exe`, keep their parent in Windows, and nothing changes for them.

On this page, a **command** is a program whose parent only Git Bash's list knows, and everything below it.

- **It starts one program for this,** `ps.exe` of Git for Windows, once for each reading of the PC. It starts it only while a program from the same folder is running.
- **It has to be the Git that was installed for the whole PC.** Its installer enters the folder in the part of the registry that only an administrator can change. The folder must also be below Program Files, and must not lead somewhere else. Any other Git, and MSYS2, is left out.
- **It gets no window, no input and two seconds.** If it is missing or slow, or prints anything unexpected, its list is not used. The tool then knows only the parents that Windows names.
- **Nothing from the list is stored.** It only decides which row a process belongs to.

### The jobs of the Codex plugin

The Codex plugin of Claude Code keeps one server for each project, and it can outlive the session that started it. The plugin writes down which session gave it which job. With `codex_jobs` at 1, the screen reads that, and shows the jobs of a project since its running server started. The recorder never reads it.

- **It looks in one place only,** `~/.claude/plugins/data/codex-openai-codex/state`. The plugin can be told to keep its files elsewhere, and the page then says that it found no record.
- **It opens two files for a project,** `broker.json` and `state.json`, and only while a server of the plugin runs. It never opens the logs or job files beside them, whatever these two name.
- **It believes a record only when three things agree** with the running server: the process number, the address that stands in the server's own command line, and a file that is not older than the server. A record that fits two servers, or two that fit one, counts as unclear.
- **It keeps four things of a job:** the session's ID, the last status, and the times when it was created and last changed. `state.json` also holds a title and a short piece of the task that was given to Codex. Reading the file puts them into memory for a moment. They are dropped at once, and never shown, stored or logged. **This is the reason why it is off by default.**
- **It refuses** links and other redirections below `~/.claude`, folders on other computers, files over 1 MB, files that change while they are read, and more than 200 projects. It stops after half a second. When it did not get to see every project, it names no session.
- **Nothing of it is stored.** The page gets the name and folder of a session only when this tool knows the session already, so a forgotten title stays forgotten. A session that it does not know has no name and no ID there.
- **A job need not have run on that server.** While the server is busy, the plugin starts another Codex for a job, and does not write that down. The page says so.
- **A status is what the plugin wrote last.** It does not say what runs now, and the memory of a server is not divided among its sessions.

## What it stores

One SQLite database in `~/.agent-resource-monitor/`. The `AGENT_RESOURCE_MONITOR_HOME` environment variable or the option `--home` moves it.

- **Figures:** memory, CPU and GPU by owner, with program names.
- **Sessions:** ID, title, working folder, status, when the status changed, and which app started it.
- **Processes:** numbers, start times, and CPU and GPU totals from the last run only.
- **Your settings** and each change to them, including the words on the never-stop list. A word stays readable in the activity log after it is removed from the list.
- **How you arranged the page:** the page you were on, the app and state filters, the grouping, the row height, the theme and the width of the navigation, as fixed words. What you type into the search box and the folders you look at are never stored.
- **Codex helpers:** the name of each kind of helper that Codex started, with its number of copies, their figures, and when the oldest and newest started. They are stored for each row that Codex runs in: its own, a session or a leftover. The recorder also notes since when it does so. The name is a package, an MCP server or a program, never a script that Codex ran.
- **ChatGPT and Codex together:** for each sample and each kind of launcher, the number of processes and tool copies, their memory and their processor use. After the retention time only the averages for each hour are kept. It holds no name, no project and no session.
- **Slowdowns:** when one began and ended, its peak, and up to three main causes, each with its owner's number, its program, its share, and the file name of the script it ran. A slowdown holds no session title. Slowdowns are kept, like the hourly averages, and are not deleted after the retention time.
- **Script file names,** such as `simulate.cjs`, for the main causes of a slowdown. The only other place that can hold one is the short label of a leftover, described below. The name never comes with its folder or arguments. It is left out when it is shaped like a key, or when the command does not make clear which word is the script. While a slowdown lasts, other candidates are kept without a script name, under a short hash that tells them apart. They and all hashes are deleted when it ends.
- **The PC's totals,** when the processes could not be read. The owners at that moment are not known, and the database keeps such moments apart from samples.
- **Events:** what the collector noticed, such as new field names in the session files, and each memory warning.
- **Treat the file as private.** It holds session titles, folder names and the short labels described below.
- **The activity log:** each stop, refusal and cancellation, with the session's ID or the program's name, the process numbers and the accepted risks. It never holds a title, so `forget-titles` also takes the name out of what the screen shows for old stops.
- **It never holds** a command line, a program's path or description, or the content of a session. It does not hold either which folder or file a person opened.
- **Short labels** such as `@playwright/mcp` are derived from command lines. Option values, assignments, web addresses and anything shaped like a key are left out before a label is chosen.
- **A copy of the database,** made before a new version changes its form. No released version makes one yet. It holds everything that the database held, session titles included. The daily clean-up deletes it after 30 days. An older copy of the same form is not overwritten, so there can be two. If the copy cannot be made, the database is not changed.
- **Three small files of the app** beside the database: a log of its own starts and exits, the size and place of its window, and a note of how its two switches stood before an update. None holds a title, a folder of a session or a command line.
- **Nothing leaves the PC.** The tool makes no network calls. The engine of the app's window is a program of Microsoft, which would ask its servers for updates and settings. The app starts it with options that turn this off and that lead every address but this PC's own nowhere. In two minutes of its own log, the engine named no other computer. It asked Windows five times whether a way to one address of Microsoft exists, and sent nothing there.

## What it shows

- **A Windows notification** when committed memory reaches the `warn_commit_pct` setting, 85 percent by default. It appears again for every 5 points above the last warning, and starts over once memory falls more than 5 points below the setting. The value 100 turns it off.
- **It never holds a session title.** Windows keeps notifications in its own store, which this tool cannot clean. Sessions are therefore counted together, as in "19 Claude sessions 9.1 GB". Programs appear by name.
- **It appears under the tool's own name** when the tool is installed, and under the name Windows PowerShell when it runs from a project folder, because Windows only accepts notifications from an installed app.

## Forgetting titles and script names

- **`forget-titles DAYS --yes`** deletes the titles and folders of sessions not seen for that many days. Without `--yes` it only counts them. The value 0 means every session, but a running session gets its title back with the next sample.
- **It also deletes the script file names** of slowdowns that ended that long ago. The program, the owner and the figures stay. With 0, a slowdown that is still running can get its names back with the next sample.
- **The `title_days` setting** does the same once a day. It is 0 by default, which keeps titles.
- **The figures stay.** The session then appears as "Forgotten session". Its ID stays too.
- **The file is rewritten afterwards,** because SQLite keeps deleted text in unused parts of its file. If the database is in use, the next daily clean-up tries again.
- **What this cannot reach:** backups or copies of the database, also the copy that was made before a change of form until it is deleted, names on the never-stop list, the activity log's record of changes to that list, and the short labels of leftovers and Codex helpers. A leftover's label can be the name of a script.

## How it knows a process

Windows reuses process numbers, so a number alone never identifies a process. The tool uses the number together with the start time, and both must match within one millisecond. A process counts as a child only when its parent started before it, or at most one second after it, because a clock correction can make a child look older.

A parent from Git Bash's list counts only where Windows names no parent that is still running. Each of these must hold as well:

- Both processes have the program names that the list gives them.
- Both still have the start time from the process table after the list was read. Their numbers were therefore not given to other programs in between.
- The parent started before the child, without the second of tolerance.
- The link does not close a circle.

## The screen

`python -m agent_resource_monitor screen` starts a small web server and opens its page.

- **It listens on `127.0.0.1` only,** on a new port each time. Other computers cannot reach it.
- **Every request for data, for a stop or for a changed setting needs a token** made at launch. It travels in the address after the `#`, which browsers do not send to any server. The browser keeps that address in its history and may sync it with your browser account. The token works only on this PC, and only until the screen closes.
- **The empty page needs no token.** It holds the chosen theme, light, dark or as Windows, so that it opens in the right colours. It holds nothing else about you or this PC.
- **It refuses other websites.** The `Host` and `Origin` of a request must be its own, and a stop or a changed setting must be a `POST` with JSON.
- **The page loads nothing from the internet,** and treats titles as plain text. **About** has links to this tool on GitHub. The browser opens one only when you click it, and GitHub does not learn the address of this page.
- **It closes by itself** 10 minutes after the page was closed.
- **The tray program** starts the same command and opens the same address, in the default browser or in one chosen from its menu. When it starts, it reads from the Windows registry which of the four browsers in its menu are installed, and where. It never ends a process, not even the screen: it closes the screen's input, and the screen then finishes a stop that is under way before it closes. It calls off the rest of a series. The screen also closes if the tray program is gone.
- **The tray program changes two things in Windows,** each only when you click its switch. **Record history** turns the recorder's scheduled task on or off, and creates it when there is none. It never changes what an existing task runs. **Start with Windows** adds or removes one shortcut in your Startup folder. Neither deletes history.
- **The app** starts the same command and shows the same address in a window of its own. The window is drawn by WebView2, the engine of Edge that is part of Windows 11. The page has no more rights there than in a browser: it cannot call the app, and the window refuses every other address. The window keeps no history, so the address with the token is not stored. The app can also open the page in the default browser, or in one of four browsers from its menu. When Windows has no WebView2, it does the first by itself and says so. File Explorer starts the default browser, so that this browser keeps its own row. A link to this project on GitHub opens in the default browser, and every other link that would leave the window is refused.
- **The app never ends a process,** not even the screen: it closes the screen's input, and the screen then finishes a stop that is under way before it closes. It calls off the rest of a series. The screen also closes if the app is gone. A screen that does not say within 100 seconds where its page is, is given up: the app closes its input and ends nothing. That screen ends by itself when it sees this. One that hangs for good stays, until you end it or sign out.
- **The screen waits up to 90 seconds for a stop that is under way,** whoever closes it. A stop that takes longer ends in the middle. Programs that it had not ended by then go on, and the activity log shows that stop as started and never as finished. "Stopping several at once" says what then happens to the rest of a series.
- **The app decides how the engine of its window starts.** It ignores what WebView2 would take from the environment, such as a port for debugging. A policy of Windows for WebView2 can still change it, and the app does not notice that.
- **The app changes two things in Windows from its menu,** each only when you click its switch. **Record history** turns the recorder's scheduled task on or off, and creates it when there is none. When a task exists that runs another copy of this tool, the app asks first, names both places, and saves the old task as a file. **Start with Windows** adds or removes one value in your part of the registry. Neither deletes history.
- **It stores no samples.** It writes only to your settings, the activity log and how you arranged the page.
- **It shows the stored history,** with the titles and folders of sessions that have ended, for up to 90 days back. `forget-titles` removes those names here too.
- **When a row was last active** comes from the status in the session files and from the stored samples. Nothing more is read or stored for it. Which row is open in the details is not stored either.
- **It cannot delete history.** A lower `retention_days`, or any `title_days` but 0, deletes something for good, so the page shows these two and leaves changing them to the command line. It has no button to reset them either, nor the never-stop list.
- **It shows every process** with its name, its number and the package it runs, such as `@playwright/mcp`. Command lines never reach the page.
- **The path of a program** reaches the page only for the row whose details are open. The page asks for it again after each new reading, and the list itself does not hold it.
- **The Settings page shows where this tool keeps its files:** the folder, the database and the log. A button copies a path to the clipboard, which Windows may keep in its own history.

### Folders and program files

The details of a session can open its folder. The details of every row can show the file of one of its programs, and say what a program is. The Settings page can open the folder of this tool.

- **It starts one program for this,** `explorer.exe`, by its full path in the Windows folder and without a shell. Windows itself names that folder, and no environment variable does. A folder is opened. A program file is only selected in its folder, and never started.
- **A request never holds a path.** It names a row or a process of a page that the server drew, and the server takes the folder or file from that page. A row or process that this page did not show is refused, and so is a request with any other field in it. A new folder of a session therefore counts only from the next page on.
- **It is for reading only.** Nothing here can stop anything, and a stop never waits for it. A file that does not answer within 3 seconds counts as not known, and is not read a second time meanwhile. The page gives up a request after 8 seconds and has only one for descriptions, so that a stop finds a free connection of the browser.
- **What a program is** comes from the description in its file. The tool reads it when a person opens the details, after the same checks as before opening. It reads the text from the bytes of this one file, and gives up on a file with an unusual number of parts, which could keep the tool busy. Windows' own function for this can also open a language file in a folder beside the program, where a link could lead to another computer, so the tool does not use it.
- **A description proves nothing,** because any program can call itself anything. The page therefore shows it as plain text beside the real name of the program. Control characters, characters that change the direction of writing, and more than two accents on one letter are removed, and it is cut at 120 characters. In a folder or a path they are marked instead, so that it does not look like another place.
- **For some programs of Windows** the tool gets no path, such as `msmpeng.exe`. A short list in the tool describes them by their name. The page says "Usually" there, because a name alone proves nothing either.
- **Nothing of this is stored or logged.** Up to 500 descriptions stay in memory until the screen closes.

These checks come before File Explorer starts and before a program file is read. The first one that fails ends it, and the page says why.

1. **The text of the path, before anything is asked about it.** It has to start with a drive letter, a colon and a backslash. Any `..` in it is resolved first, as Windows does. Even the question whether a network path exists can make Windows sign in to another computer. Refused are therefore network paths and the special forms that start with `\\?\` or `\\.\`, also when they name a drive of this PC. Also refused is what File Explorer or Windows could read in another way: a second colon, a quotation mark, a slash, a control character, a part that ends in a dot or a space, a part that ends in a class number such as `.{20D04FE0-...}`, the name of a device such as `LPT1`, and a path of more than 259 characters.
2. **The drive.** Only a fixed drive of this PC is accepted. Windows says what a letter stands for without asking the drive. A letter that stands for a network place or for another folder is refused.
3. **The links on the way.** Each part is looked at from the drive downwards, before anything looks behind it. A symbolic link is refused, because it can lead to another computer. A junction can only lead to a drive of this PC, but there can be a symbolic link on that way. So the place that a junction leads to has to pass all of these checks too, through at most 8 junctions. Every other redirection that Windows shows to the tool is refused, and so is a drive that is mounted in a folder. Windows hides the redirections of a cloud folder such as OneDrive, so such a folder counts as an ordinary one.
4. **What is there.** It has to be a real folder, or an ordinary file for a program.

What remains:

- **Something can change between the checks and File Explorer,** or between the checks and the reading of a program file. The tool cannot prevent this.
- **File Explorer reads the settings of a folder,** such as `desktop.ini`, as it does whenever a person opens it. They can name a picture on another computer.
- **A cloud drive can look like a fixed drive of this PC,** and Windows then says that it is one.

### ChatGPT and Codex together

This part of the page adds up the processes of ChatGPT and Codex, in whichever rows they are, and says what started them.

- **It is for reading only.** It has no button to stop something. The server knows its targets from the rows of the list alone, so nothing from this part can name one. A button leads to the row, where every check and question is the same as before.
- **It reads nothing more** than the list does, unless `codex_jobs` is 1. The recorder stores its sums, as described above. It works out what started a process from the same parents that the list uses.
- **The list does not depend on it.** After an error in this part, the page and the recorder go on without it, and say so.
- **What started a process is not who uses it now.** When the launcher has ended or is not known, the page says so and does not guess.
- **It counts a program only for a reason:** its exact name, its place below Codex or the app, the exact shape of the Codex plugin's server, or that it only started Codex, as a shell or npm does. A program or browser that a person opened from there is named and not counted.

### The short recording

A sample every few minutes cannot show a burst of a few seconds. A person can therefore start a recording of 30 seconds on the page. The recorder never does this by itself.

- **It reads less than a sample does, once a second:** the PC's totals, Windows' own process table, and Windows' counters for paging and for the physical disks. It opens no process and starts no program. From the table it takes the start time, the processor time, and how much each process has read and written in all. It never sees which files.
- **It holds everything in memory.** Nothing goes into the database, the log or a file. A finished recording is dropped after 10 minutes, also when no page is open any more, or when the screen closes. One that did not finish is dropped at once.
- **It holds no titles.** It names rows by their kind and number, and the page finds the names in its own list. A name that was forgotten meanwhile is not shown.
- **Only one runs at a time.** It ends by itself after 30 seconds. It also ends when a person cancels it, when no page has asked for it for 10 seconds, when the PC sleeps, and when a reading fails.
- **It needs the token,** like every other request, and `POST` with JSON to start or cancel.
- **It cannot stop anything,** and a stop never waits for it.
- **It does not say what caused something.** It shows what happened in the same seconds. What could not be read is said to be unknown, and a tool without any change may still be needed.

## The setup file

One file installs the app.

- **It installs for you alone,** into your own folders, without administrator rights. The tool never asks for those rights. The price: other programs that run as you could change its files. In Program Files they could not.
- **It brings its own Python,** and uses no other Python of this PC. It downloads nothing.
- **It asks before it moves the recorder** from another copy to the installed one, names both places, and saves the old task as a file beside the history. A silent installation never moves it.
- **For an update it asks the running app to close,** and waits for a stop that is under way. It stops when the app does not close, and says so. It notes how both switches stand, keeps the recorder off while files are missing, and puts both switches back afterwards without a question. Before it copies the new files, it deletes three folders of the older copy: `python`, `app` and `licenses`. A first installation refuses a folder that already has one of these names, so they are never somebody else's.
- **Installing ends no program.** When another copy of the app runs, such as one that was built from its source, setup says so and stops before it changes anything.
- **Uninstalling can end one program: this app's own,** when it does not answer. Tauri's uninstaller then asks first, and without a window it does not ask. It finds the program by the name of its file, so another copy of the app counts too. It never ends the recorder, and waits for a run to finish.
- **A setup that was interrupted leaves a mark in the folder.** The app then turns no switch on, and says that files are missing.
- **Uninstalling removes** the program, its entries in Windows and the data folder of the window's engine. It removes the recorder's task only when that task runs the installed copy. **The history stays,** unless you tick the box for it. A ticked box deletes the default history folder for good. An uninstall without a window deletes it only with the switch `/HISTORY`. The box also appears when a newer setup file uninstalls the older copy first.

## Rules for stopping

The screen can stop any row of its list, or one process of a row, one at a time. The start page shows some of the same rows with the same Stop button, question and checks. A click of the mouse on a Stop button counts only when the mouse was moved onto that button, so a page that moves under a resting mouse cannot change what is asked about. Some things can never be stopped, and whatever can lose work needs a second yes.

1. Nothing stops without a person choosing it and confirming it.
2. Every check runs again at the moment of the stop, not only when the page was drawn.
3. A stop ends an explicit list of processes. All of them are opened and checked before the first one is ended. Each start time is checked on an open handle, and the stop goes through that same handle, so a reused number can never be hit. If one cannot be opened, nothing is ended.
4. `taskkill /T` is never used. It can follow a reused number into an unrelated program.
5. **A stop never leaves its row.** For one process, it ends that process and what is below it in the same row. What was started from it but belongs to another row is named in the question and goes on. Ending a launcher therefore does not close the programs that it opened. A program may still close by itself when the one that started it is gone. The commands of a session belong to its row and end with it. The exceptions are a browser that a person uses and the Claude app. When only Git Bash's list ties them to the session, they keep their own row and go on.
6. A row that gathers processes by name, such as `python.exe`, ends only the processes that were on the page, and what these have started under the same name since.
7. Children end first, so that nothing is orphaned when a stop fails half-way. With an accepted risk the parents end first, because a program at work would start its children again.
8. Every stop, refusal and cancellation goes into the activity log, which is never deleted. A stop is written down before it begins. Accepted risks are logged as fixed words. A request that names something the screen never showed is refused without a row. So is an answer to a page or question that more than 200 newer ones have replaced. A row of a series that was called off, or that never had its turn, is logged as cancelled. A confirmation that is refused because another series runs, or because the monitor is closing, is refused without a row.
9. The page can add a word to the never-stop list at once. Taking one off makes something stoppable again, so the page asks first, and the server refuses a removal that was not confirmed. Each change is logged as one word added or removed.

### Whose browser it is

A browser that a script runs has a row of its own, such as "Google Chrome, run by a script". It ends with the session that started it. The browser of a person does not, when only Git Bash's list ties it to that session. A mistake here could therefore close your browser, so **a browser counts as yours when the tool is not sure**.

A Chromium browser, such as Chrome or Edge, counts as run by a script in three cases only:

1. **It has no window.** It was started with `--headless`, or it is the version of Chrome without one.
2. **It can be controlled from outside, and its profile is below a folder named `Temp` or `/tmp`.** Any of `--remote-debugging-port`, `--remote-debugging-pipe` and `--enable-automation` counts as such control.
3. **It was started with `--remote-debugging-pipe` or `--enable-automation`, and its profile is the folder that a known tool keeps for its own browser.** The tools are Gemini CLI, `chrome-devtools-mcp` and Playwright's MCP server. The end of the path has to match the folder that the published code of the tool names, with whole names.

For Firefox, only the first case counts. Vivaldi and Opera have no row for scripts, and the third case does not apply to them.

- **A port is not enough for the third case.** You can start your own browser with `--remote-debugging-port` and any folder, also with the folder of a tool. The pipe only works for the program that started the browser.
- **Only real options count.** The tool splits the command line as Windows does, and stops where the browser stops looking for options. An address or a file whose name holds the text of an option or of a folder changes nothing.
- **One case can still be wrong.** When you start your own browser with `--remote-debugging-port` and keep its profile below a folder named `Temp`, it looks exactly like one that a script started, and counts as that. It then ends with a session that started it, and after 30 minutes without its starting program it is a leftover. Neither needs a second yes for it. Some guides for `chrome-devtools-mcp` suggest such a folder. Choose another one.
- **The window of a known tool still needs a second yes,** in a session, in a leftover and wherever else it would end. You may have signed in or typed something there, and the tool keeps that profile. A browser without a window needs none, and neither does one whose profile is thrown away.
- **What the tool misses stays with yours.** A tool that keeps its profile in a folder of your choice, or in one that is not known here, appears in the row of your browser. A stop of that row ends both.
- **Your browser below one that a script runs** keeps its own row, for example when you open a downloaded page from there. A stop of the row of the script names it and leaves it open. When the browser of the script belongs to a session or a leftover, yours can end with it, and the question then asks for a second yes.

### What can never be stopped

- The monitor itself, and anything it runs inside.
- The window and the tray program of the installed app, which count as the monitor, with everything below them. Three things below them do not count, and keep their own rows: a browser of a person that this tool knows by name or the Claude app, a Claude session, and what was opened in a window of File Explorer. The tool knows the app by the place of its own program file. A program that only has the same name does not count. Another copy of this tool, such as one in a project folder, does not know the app and shows it as an ordinary program.
- Anything on the never-stop list, whose words are looked for in titles, folders and the names of all programs in the target. A session's own `claude.exe` and the helper servers it starts from it do not count. A word such as `node` protects nearly every session. A target is also protected when something that was started from it is on the list. For one process, the title and folder of its session count too. The list is read once more right before the first process ends, so a word added while a stop is under way still counts.
- A row by name, or one of its processes, whose program is in the Windows folder, except shells such as `cmd.exe`. A tool from there that a session, a leftover or Codex started, such as `robocopy.exe`, belongs to them and can be stopped.
- A row by name, or one of its processes, whose path this tool may not read. Most programs of other users are like that. A program that is suspended and has used no measurable processor time has no path either. The path is the place of the file now. A link that the program was started through does not count.
- `conhost.exe` and `OpenConsole.exe` when they are chosen themselves, because every program in their window could end too. The same goes for a leftover with `conhost.exe` at its top.
- A process of another user, or one that Windows protects or marks as critical. If that cannot be found out, it counts as critical.
- A process whose start time is not known, and a session, leftover or Codex tree that is not one clear tree.

### What needs a second yes

The question names each of these risks, and **Stop** works only after a box is ticked. The server refuses a stop whose risks were not accepted by name, and nobody can accept a risk that the question did not name.

| Word in the log | When |
|---|---|
| `working` | The session is working or waiting for an answer. This also counts for one of its processes |
| `unknown` | The status of the session is not known, or a Claude program without a readable session file would end |
| `codex` | It is Codex in use, or a part of it, or a part of a session that has Codex in it or was started by it. The tool cannot see whether a task is running. For a whole session or a leftover, the question names Codex without asking for this |
| `unsaved` | It is a browser, the Claude app or another program, or a part of one, or a browser window or the Claude app was opened from it. The window of a known tool that keeps its profile counts too. The program is not asked to close, so unsaved work is lost |
| `commands` | An idle session or a leftover, or a part of one, has commands that would end too. For a session at work, `working` covers this, also when the session becomes idle before the stop. Programs that Windows itself ties to the session do not count here. The question names them without asking for this |
| `below` | Another session, Codex, a browser or the Claude app was started from it. That may end too, or be left running. A browser that a script runs does not count here, and the question names it as something that goes on |

### What must not have changed

Each question about one process has a number of its own. What another window asks about the same process does not change the terms that a person confirmed. A question about several rows has a number too, and keeps what the page showed of each row when it was opened.

- A target that was restarted is refused.
- A session that was idle in the question must still be idle, with the same time of its last change, whatever else was accepted. This is read once more after the stop is written down, right before the first process ends.
- A new process prevents the stop, unless `working`, `unknown`, `codex` or `unsaved` was accepted. With `commands` accepted, only a new command does not prevent it. Programs at work start processes all the time. What the listed processes started in the same row then ends too, and the question says so.
- A session or app, Codex included, that was started from the target since the question was opened prevents the stop, whatever was accepted. It does not matter whether it would end or go on.
- A process that was already running when the question was drawn, but was not in it, prevents the stop, whatever was accepted. This happens when Git Bash's list could be read only the second time.
- A process that now belongs to another row than in its question is refused.
- A process that was in the question and no longer belongs to the target goes on. This happens when Git Bash's list cannot be read the second time. The result says how many go on.

An idle session can still have background work under it. The question names whatever is not a known helper server, and says so when a leftover may still be in use.

### Stopping several at once

The server can stop several rows after one confirmation. The page does not offer this yet.

1. Only idle sessions and leftovers without a risk can be in such a question. The server refuses a question that holds anything else.
2. One question names every row. Each row is compared with what the page showed when that question was opened, and never with a later drawing.
3. Each row is a stop of its own, with every check above. Its reading of the PC begins after the stop of the previous row has ended. No risk can be accepted, so a row that has one by then is refused.
4. A row that is refused or fails does not prevent the others. When the PC cannot be read, or the activity log cannot be written or completed, nothing further is stopped.
5. The rest can be called off at any time. Closing or reloading the page that confirmed, or closing the monitor, calls it off too. A stop whose checks have begun is finished. If the reading for it hangs, the monitor closes after 90 seconds without it, and this one row may be missing in the log.
6. One series runs at a time in each monitor. A single stop from another window can run between two of its rows.
7. Each question can be confirmed once. The confirmation names the rows again, and the server stops nothing when they differ from the question.

## When something goes wrong

- A session file that cannot be read is skipped and noted as an event.
- The recorder works at normal priority. Below normal, Windows gives it no time at all while other programs use the whole processor.
- Samples that are missing although the PC was awake are noted as an event.
- A command that was started right before a stop can keep running, and the result does not count it. Git Bash's list no longer names a parent that has ended.
- Without Git Bash's list, or once the shell that started a command has ended, the command appears apart from its session, as a leftover, a browser run by a script or a plain program.
- A description that cannot be read is said to be not known. When File Explorer cannot be started, the page says so.
- Missing GPU counters leave the GPU figures empty. An empty figure means "not known" and is never shown as zero.
- If the direct reading of the process table fails, takes longer than 20 seconds, or gives a result that looks wrong, PowerShell reads the table instead. That takes seconds and not a fraction of one. The recorder notes the kind of error as an event, at most once a day. PowerShell also reads it when the tool runs as administrator, because there the two ways may see different things. This is not noted.
- If the process table cannot be read completely, or the reading takes too long, no sample is stored. The PC's totals from just before are kept instead, and the page says so. An error goes to `collector.log` beside the database.
