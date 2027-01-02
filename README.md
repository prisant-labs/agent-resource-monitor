# Agent Resource Monitor

**See which AI coding agent session, helper or leftover is filling your Windows PC, and stop just that one.**

[![Release](https://img.shields.io/github/v/release/prisant-labs/agent-resource-monitor?style=flat-square)](https://github.com/prisant-labs/agent-resource-monitor/releases)
[![CI](https://img.shields.io/github/actions/workflow/status/prisant-labs/agent-resource-monitor/ci.yml?branch=main&style=flat-square&label=tests)](https://github.com/prisant-labs/agent-resource-monitor/actions/workflows/ci.yml)
![Platform](https://img.shields.io/badge/platform-Windows-0078D6?style=flat-square)
![Network](https://img.shields.io/badge/network-local%20only-brightgreen?style=flat-square)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg?style=flat-square)](LICENSE)

**[Try the demo in your browser](https://projects.prisantlabs.com/agent-resource-monitor/demo/)**. It is the tool's real page on an invented PC, so you can press every button. The [website](https://projects.prisantlabs.com/agent-resource-monitor/) gives a short tour.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/overview-dark.png">
  <img src="docs/images/overview-light.png" alt="The page of the tool. A box says that the PC is slow since 02:24 PM, mainly because of browsers that one Claude session started. Below, 45.0 of 48 GB are committed, shown as a bar with a part for each app, and as one block for each session.">
</picture>

*All pictures show the invented PC of the demo.*

## The problem

People who run many coding agents at once can fill a PC's memory without noticing. Each session starts its own helper processes, and some of those keep running after the session has ended.

Windows shows them as dozens of identical `node.exe` and `claude.exe` processes. It cannot tell you which session one belongs to, what stopping it would free, or whether anything still uses it.

## What it does

### Shows who uses the memory and the processor

Each Claude session, Codex, every browser and every other program is one row, with everything it started. Leftovers, whose starting program has exited, get rows of their own. So does a browser that a script controls, such as "Google Chrome, run by a script", so that it does not count as yours. You can search for a title, a folder, a helper package or a process number, and filter and group the list.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/session-dark.png">
  <img src="docs/images/session-light.png" alt="One session in the list, opened. Two charts show its memory and processor use over 24 hours. Below them is each process that it started, with its memory, its processor use and a Stop button.">
</picture>

### Stops what you choose, and nothing else

**Stop** stands beside nearly every row, and beside each process in the details of a row. It turns red only where you point or choose. You can end the browsers that a session started and keep the session. The question says what would end, how much memory it holds, and which work could be lost.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/question-dark.png">
  <img src="docs/images/question-light.png" alt="The question before a stop. It names the process, the session it belongs to, the 19 processes that would end and the memory they hold. A box has to be ticked because the session is at work.">
</picture>

- **A second yes** is needed where work can be lost: for a session that is working or waiting for you, for an idle one that still runs certain commands in Git Bash, for Codex, and for browsers and other programs. They end at once, without being asked to save.
- **Several at once:** tick idle sessions and leftovers in the list on **Processes**, and confirm one question that names them all. Whatever needs a second yes has no checkbox. Each one is checked again right before it ends. One that is refused does not prevent the others, and **Stop no more** calls off the rest.
- **What was started from it goes on** if it has a row of its own. The question names it, because it may still close by itself.
- **Never stopped** are the monitor itself, Windows' own programs, programs of other users, and whatever is on your never-stop list. Shells such as PowerShell can be stopped, and so can a Windows tool that a session started. A console window, `conhost.exe`, cannot be stopped by itself, because every program in it could end too. Stop the program in it instead.
- **Everything is checked again** right before a stop, so a process number that Windows has given to another program can never be hit.

The result says how many processes ended and what stays. Claude Code normally keeps the conversation of a stopped session. One from the Claude app stays in the app's list, and a new message there starts it again.

### Remembers when the PC was slow, and why

A small recorder samples memory, processor and GPU every five minutes. When the processor or RAM stays at its limit for about two minutes, it keeps when that was, the peak and up to three main causes, down to the name of the script.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/history-dark.png">
  <img src="docs/images/history-light.png" alt="Two charts over 90 days: committed memory by app below the commit limit, and processor use by app. Four slowdowns are marked in red.">
</picture>

It also shows a Windows notification when 85 percent of the memory is committed. **Committed** memory is what programs were promised. Windows refuses new memory at that limit, even while RAM looks free.

## Start

You need Windows, [Git](https://git-scm.com/download/win), and [Python](https://www.python.org/downloads/windows/) 3.12 or later. There is no installer yet.

```powershell
git clone https://github.com/prisant-labs/agent-resource-monitor
cd agent-resource-monitor
python -m pip install psutil pywin32
python -m agent_resource_monitor collect    # take one sample
python -m agent_resource_monitor screen     # open the page in your browser
```

`collect` says that it stored one sample, and `screen` opens the page. Processor and GPU figures appear from the second sample on, because they are averages between two samples.

### Record in the background

The history, the warnings and the slowdowns need the recorder. This adds a scheduled task for your user:

```powershell
powershell -ExecutionPolicy Bypass -File scripts\register-task.ps1
```

The task starts every minute and takes a sample when one is due, normally every five minutes. The same command with `-Unregister` at its end removes the task again. The history stays. The option lets Windows run this one script, because it blocks scripts by default.

Two more options are for tests: `-Name` gives the task another name, and `-HistoryFolder` keeps its history elsewhere. The script refuses to replace the task of an installed copy of this tool, which does not exist yet, unless you add `-TakeOver`.

To pause it for a while, use the switch in the tray program below, or these two commands:

```powershell
Disable-ScheduledTask AgentResourceMonitor-Collector   # pause
Enable-ScheduledTask AgentResourceMonitor-Collector    # go on
```

### Open it from the tray

This builds a small program that puts the page in the Windows tray. It takes a second and installs nothing:

```powershell
powershell -ExecutionPolicy Bypass -File scripts\build-tray.ps1
```

Then start `dist\AgentResourceMonitor.exe`. A click on its icon opens the page. A right click offers **Open viewer**, **Open in** Edge, Edge Beta, Chrome or Firefox if they are installed, **Start viewer** or **Stop viewer**, and **Exit**. A click on the icon and **Open viewer** use your default browser. The program holds the path to your Python and to this folder, so build it again if either moves.

Two items of the menu are switches, and a check mark shows what is on:

- **Record history** pauses and resumes the scheduled task that records, and creates it if there is none. While it is off, the history has a gap, nothing warns about memory, and after about 20 minutes the page has no CPU and GPU figures.
- **Start with Windows** starts the tray program when you sign in, without opening the page.

Recording does not depend on the tray program. It goes on after **Exit**.

### Other commands

```powershell
python -m agent_resource_monitor status            # show the last sample
python -m agent_resource_monitor settings          # show the settings
python -m agent_resource_monitor test-warning      # check that notifications appear
python -m agent_resource_monitor forget-titles 30  # count sessions not seen for 30 days; --yes deletes their titles
python -m agent_resource_monitor history-form      # show the form of the history file, and change nothing
```

Each command uses the history in another folder with `--home FOLDER` before its name.

If something fails, the command prints the reason, and `collector.log` in `~/.agent-resource-monitor/` keeps it. If the reason does not help you, [open an issue](https://github.com/prisant-labs/agent-resource-monitor/issues) with it. Issues are public, so take out session titles and folder names first.

## The page in detail

The pages are on the left. The time of the last reading and what this tool itself uses are always at the top.

**Overview** shows how full the memory is. Below that:

- **What can be stopped** has three columns: low risk, work can be lost, and what cannot be stopped, with the reason. Where work can be lost, a stop needs a second yes. Each column shows its few largest rows, by memory or by processor, and the rest after a click. A name leads to its details. While the pointer is in the columns, the rows keep their places.
- **One block for each session** shows where the memory of your sessions goes. A click leads to the row.
- **ChatGPT and Codex together** adds up everything of theirs, in whichever rows it is: the desktop app, Codex that a Claude session started, Codex in a terminal, and Codex whose launcher is not known. It shows how many copies of each tool Codex started, what they cost, and which of them used the processor since the last sample. It is for reading only. A button leads to each row.
- **Record 30 seconds** looks once a second at the processor, paging, the disks, and what each program reads and writes. Start it while the PC is slow. It shows what happened in the same seconds, which rows did the most, and which tools of Codex showed no change. It does not say what caused it. It is kept in memory for 10 minutes only.

**Processes** lists everything that uses memory. The page reads the PC again every 30 seconds and keeps your place.

- **A click on a row** opens its details beside the list: its figures, its folder, 24 hours of memory and processor use, and every process. With the keyboard, the arrow keys go from row to row, Enter goes into the details, and Escape closes them. In a narrow window the details lie over the list.
- **The checkboxes** are for stopping several idle sessions and leftovers together. The box above them ticks every row shown that has no warning, and the bar below the list adds up what is ticked. A tick goes when its row ends, works again or cannot be stopped this way any more, and the page says why. Ticks are gone after a reload.
- **Last active** is when a session last changed its status, or when anything else last used more than 0.05 percent of the processor, looking back 24 hours. An idle session that uses 1 percent or more counts as active now. "Not known" means that no sample can say. It never means that something is not needed.
- **Open folder** in the details of a session shows its folder in File Explorer. It works for a folder on a drive of this PC, and not on the network. The page says why when it does not open one.
- **What its programs are** lists each program of the row once, with its name, where its file is, and what the file says about itself. Any program can say anything there, so the page shows it beside the real name. **Show file** selects the file in File Explorer and starts nothing. Some programs of Windows do not say where they are, such as `msmpeng.exe`, and the page then says what a program of that name usually is.
- **Search** names the processes that it found inside a row. The details then show these first.
- **Filters** narrow the list to one app, or to sessions that are idle, working or waiting for you. Programs that several apps share, such as `node.exe`, count as Other when nothing says whose they are.
- **Groups** gather the rows by app, folder, parent folder or state.
- **Memory by folder** adds up the sessions of each folder. A click shows only these.

Three words name the figures for memory:

- **Committed** is the memory that programs were promised, whether they use it now or not.
- **Would free** is about how much RAM a stop gives back: what the processes hold in RAM and share with nobody. The parts that show tools of Codex call the same measure private RAM, because they have no Stop button.
- **Working sets** is all that the processes hold in RAM, added up. Memory that several of them share counts in each, so the sum is higher than the RAM in use.

**History** shows memory and processor use by app over 24 hours, 7 days or 90 days, with the commit limit, every slowdown, and the ten sessions that held the most memory. **What slowed this PC most** ranks the programs behind the slowdowns of that time, and says where they ran. A click on one marks its slowdowns. Slowdowns from before version 0.5.0 count browsers that a script ran under the browser itself. **ChatGPT and Codex together** shows their memory by what started them, from the first sample of version 0.7.0 on. **Tools that Codex started** shows how many copies of each tool ran and what they held, and how much of the period this covers. Point at a chart to read its figures, or select it and use the arrow keys. A time without samples, such as sleep, stays empty.

**Activity** lists the slowdowns of the last 7 days with their causes, and each stop, warning and changed setting.

**Settings** has a button that sets a changed value back to its default. It changes the time between samples, the limits for warnings and slowdowns, when a session counts as idle for long, and the never-stop list. A word on that list protects everything that has it in its title, folder or program name. How long history is kept can only be changed on the command line, because a lower value deletes history for good. **Files of this tool** shows where the folder, the database and the log are, with a button that copies each path and one that opens the folder.

### All settings

The command line can change each of them too, for example `python -m agent_resource_monitor settings interval_min 10`.

| Setting | Default | Range | What it does |
|---|---|---|---|
| `interval_min` | 5 | 1 to 60 | Minutes between two samples |
| `pressure_interval_min` | 1 | 1 to 60 | Minutes between two samples while memory is nearly full, and during a slowdown. It never makes the time longer |
| `pressure_commit_pct` | 85 | 1 to 100 | Memory counts as nearly full above this percentage of the commit limit |
| `warn_commit_pct` | 85 | 1 to 100 | Windows shows a warning when committed memory reaches this percentage of the limit. 100 turns it off |
| `slow_cpu_pct` | 90 | 1 to 100 | A slowdown starts after about two minutes at this processor use. 100 turns it off |
| `slow_ram_pct` | 95 | 1 to 100 | A slowdown also starts after about two minutes with this much RAM in use. 100 turns it off |
| `idle_hours` | 24 | 1 to 8760 | Hours after which the page marks an idle session as idle for long. Nothing is stopped by itself |
| `retention_days` | 90 | 1 to 3650 | Days for which every sample is kept. After that, an average for each hour is left. Command line only |
| `title_days` | 0 | 0 to 3650 | Days after which session titles, folders and script names are deleted. 0 keeps them. Command line only |
| `codex_jobs` | 0 | 0 to 1 | With 1, the page reads which Claude sessions gave jobs to the Codex plugin since its server started. The file that says so also holds a short piece of each task, which is not kept. [What exactly is read](docs/safety-model.md#the-jobs-of-the-codex-plugin) |
| `never_stop` | empty | words | What can never be stopped, as described above |

## What it reads and stores

Everything stays on your PC. The tool makes no network calls. Its page is served on this PC only, and closes by itself 10 minutes after its tab is closed.

- **It reads** the Windows process table, memory and GPU counters, and the small files that Claude Code writes for each running session. While Git Bash runs, it also starts `ps.exe` of Git for Windows, which says what Git Bash started. That list holds no arguments. When you open the details of a row, it also reads what the files of its programs say about themselves, and only from a drive of this PC.
- **It stores** figures by app and session in `~/.agent-resource-monitor/`, with session titles and folder names. Treat that folder as private. `forget-titles` deletes the titles and folders.
- **It never stores** a command line, the path of a program or the content of a session.

[The safety model](docs/safety-model.md) lists every rule, also for stopping.

## Limits

- It runs on Windows only, and shows only the PC it runs on.
- It knows Claude Code sessions by name. Codex appears as a tree without its tasks, and other agents appear as programs.
- Claude Code's session files are not documented and may change in any release. A file that cannot be read is skipped, and the page says that the status is unknown.
- It cannot see whether Codex is working, or whether a program holds unsaved work. It asks you instead.
- What an agent starts through Git Bash belongs to its session only while the shell that started it runs. Git has to be installed for the whole PC, below Program Files. Otherwise the program appears as a leftover, a browser run by a script or a plain program.
- Programs that start and end between two samples cannot be named. The page shows what no program was seen to use as unattributed CPU.
- It can say what started a Codex server, and not which chat uses it now. A server can outlive the session that started it, and serve several.

## Upgrading

### Upgrading from 0.2.0 or later

Version 0.7.0 changes the database when it first opens it, and an older version cannot open it afterwards. The scheduled task runs every minute, so pause it before you get the new code. Version 0.8.0 leaves the database of 0.7.0 as it is. From 0.7.0 to 0.8.0 you can therefore leave out step 3, and go back without a copy.

1. Pause the recording: turn off **Record history** in the menu of the tray program, or run `Disable-ScheduledTask AgentResourceMonitor-Collector`.
2. Close the screen. If you use the tray program, choose **Exit** in its menu.
3. Copy the folder `~/.agent-resource-monitor/`, in case you want to go back. The copy can hold session titles, and `forget-titles` does not reach it. Delete it when you no longer need it.
4. Get the new code with `git pull`.
5. Start the screen again, and resume the recording with the same switch, or with `Enable-ScheduledTask AgentResourceMonitor-Collector`.

To go back, do steps 1 and 2 again, put the copied folder back, run `git checkout` with the tag of your older version, such as `v0.6.0`, and do step 5. Samples stored since the copy are lost.

The tray program is a file of its own, so `git pull` does not change it. You can build it again with `scripts\build-tray.ps1`.

### Upgrading from 0.1.0

Version 0.2.0 and later change the database when they first open it, and version 0.1.0 cannot open it afterwards. The scheduled task runs every minute, so stop it before you change anything.

1. Close the screen, and run `scripts/register-task.ps1 -Unregister`. The history stays.
2. Copy the folder `~/.agent-resource-monitor/`, in case you want to go back.
3. Get the new code with `git pull`.
4. Run `scripts/register-task.ps1`. This step is needed even if you skip the others, because the older task does not run while other programs use the whole processor.

To go back, unregister the task, put the copied folder back, run `git checkout v0.1.0`, and register the task again. Samples stored since the copy are lost.

## Contributing

`python demo/build.py --serve` opens the real page on the invented PC, so you can work on it without your own data. [demo/README.md](demo/README.md) explains the sample data and the demo, and [AGENTS.md](AGENTS.md) the code. The tests run with `python -m unittest`.

## License

[MIT](LICENSE). This is an independent project, not made by Anthropic or OpenAI.
