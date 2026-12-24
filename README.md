# agent-resource-monitor

**See which AI coding agent session, helper process or leftover is using your memory, CPU and GPU, keep a history of it, and stop what you no longer need.**

![Status](https://img.shields.io/badge/status-in%20development-yellow?style=flat-square)
![Platform](https://img.shields.io/badge/platform-Windows-0078D6?style=flat-square)
![Network](https://img.shields.io/badge/network-local%20only-brightgreen?style=flat-square)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg?style=flat-square)](LICENSE)

> **In development.** The recorder samples memory, CPU and GPU by owner into a local database, and warns when memory fills up. The screen lists everything that uses memory now, with search and filters, and can stop any of it after asking. The recorder also notes when the PC was slow, and why. Charts show the last 24 hours, 7 days or 90 days. Versions are tagged, but there is no installer.

## The problem

People who run many coding agents at once can fill a machine's memory without noticing. Each agent session starts its own helper processes, and some of those keep running after the session that started them has ended.

General process tools show these as dozens of identical `node.exe` or `claude.exe` processes. They cannot tell you which session a process belongs to, what each one would free if stopped, or whether it is a leftover that nothing uses.

## What it will do

- **Show memory by owner.** Each agent session is listed under its own name, with its whole process tree. Codex, browsers and other programs appear as owners too.
- **Find leftovers.** Process trees whose launcher has exited are listed as their own rows, grouped by kind.
- **Track committed memory, not just RAM.** Windows refuses new memory at the commit limit, even when RAM looks free, so the tool shows both.
- **Look inside Codex.** Codex starts its own set of helper servers. The tool counts the copies of each, with their memory, CPU and age.
- **Warn before memory runs out.** A Windows notification at 85 percent committed names the largest owners.
- **Explain a slow PC.** When the processor or RAM stays at its limit for about two minutes, the tool records when that began and ended, its peak and its main causes, down to the name of the script.
- **Keep a history.** Memory, CPU and GPU are sampled on a schedule and kept in a local database, 90 days by default. Charts show how each app and each session changed.
- **Stop what you choose, safely.** Every stop asks for confirmation. The tool checks each process's start time before ending it, so a reused process ID cannot point it at the wrong program.
- **Log every action.** Each stop, refusal and settings change made in the tool is recorded.

## Try it

It needs Windows, Python 3.12 or later, and two packages. It is not for macOS, Linux or a PC you only reach over the network. Run every command from the folder that holds this README.

```powershell
git clone https://github.com/prisant-labs/agent-resource-monitor
cd agent-resource-monitor
python -m pip install psutil pywin32
python -m agent_resource_monitor collect    # take one sample
python -m agent_resource_monitor status     # show it
python -m agent_resource_monitor screen     # open the screen in your browser
python -m agent_resource_monitor settings   # show the settings
python -m agent_resource_monitor test-warning      # check that notifications appear
python -m agent_resource_monitor forget-titles 30  # count sessions not seen for 30 days; --yes deletes their titles
```

`collect` answers "Stored one sample with 130 owners in 5.2 seconds." `status` then shows the PC's totals and a table of owners, the largest first.

CPU and GPU appear from the second sample on, because they are averages between two samples. To record in the background, run `scripts/register-task.ps1`, which adds a scheduled task. `-Unregister` removes it.

A slowdown is only noticed while that task is registered.

To change a setting without the screen, give its name and the new value, such as `python -m agent_resource_monitor settings slow_cpu_pct 80`.

If something fails, the command prints the reason, and `collector.log` in the folder below keeps it. `status` shows how long ago the last sample was stored.

The history is stored in `~/.agent-resource-monitor/`. It holds session titles and folder names, so treat it as private. [The safety model](docs/safety-model.md) lists everything the tool reads and stores.

### Upgrading from 0.2.0 or 0.3.0

Close the screen, get the new code with `git pull`, and start the screen again. The database does not change, and the scheduled task can stay as it is.

### Upgrading from 0.1.0

Version 0.2.0 and later change the database when they first open it, and version 0.1.0 cannot open it afterwards. The scheduled task runs every minute, so stop it before you change anything.

1. Close the screen, and run `scripts/register-task.ps1 -Unregister`. The history stays.
2. Copy the folder `~/.agent-resource-monitor/`, in case you want to go back.
3. Get the new code with `git pull`.
4. Run `scripts/register-task.ps1`. This step is needed even if you skip the others, because the older task does not run while other programs use the whole processor.

To go back, unregister the task, put the copied folder back, run `git checkout v0.1.0`, and register the task again. Samples stored since the copy are lost.

## The screen

`screen` opens a page with three tabs: **Now**, **History** and **Activity**, and a button for the settings.

**Now** lists everything that uses memory: agent sessions, Codex, ChatGPT, browsers, leftovers and every other program. The arrow beside a name opens its processes, with charts of its memory and processor use over the last 24 hours.

- **Search** finds a session title, folder, program, helper package or process number. When only a process inside a row matches, the row opens and marks it.
- **Filters** narrow the list to one app, or to sessions that are idle, working or waiting for you. Programs that several apps share, such as `node.exe`, count as Other.
- **Groups** gather the rows by app, folder, parent folder or state.

- **One block for each session** shows which sessions hold the most memory, and which have been idle for long. A click leads to the session's row.
- **Memory by folder** adds up the sessions that work in one folder. A click shows only those sessions.

The page reads the PC again every 30 seconds and keeps your place. While History is open, it reads every 5 minutes. The tab, filters, grouping and row height are there again the next time you start it.

It also shows the three owners that use the most processor time now. A slowdown that is under way appears at the top with its main cause, and those of the last 7 days are listed under **Activity**. The limits are the `slow_cpu_pct` and `slow_ram_pct` settings, 90 and 95 percent by default. Slowdowns never show a notification.

**History** shows committed memory and processor use by app over 24 hours, 7 days or 90 days, with the commit limit and every slowdown. Point at a chart to read its figures, or select it and use the arrow keys. Below the charts are the causes of each slowdown and the ten sessions that held the most memory. A time without samples, such as sleep, stays empty and is labelled. The 7-day and 90-day charts show averages, with a thin line for the highest value.

**Stop** appears beside nearly every row, and beside each process of an opened row. A process ends together with what is below it in that row, so you can end the browsers that a session started and keep the session. The question shows what would end and how much memory that holds. Everything is checked again before anything ends.

- **A second yes** is needed where work can be lost: for a session that is working or waiting for you, for Codex, and for browsers and other programs. They end at once, without being asked to save.
- **What was started from it goes on,** if it has a row of its own. The question names it, because it may still close by itself.
- **Never stopped** are the monitor itself, Windows' own programs, programs of other users, and whatever is on your never-stop list. A Windows tool that a session started, such as `robocopy.exe`, can be stopped as part of that session.

A stopped session keeps its conversation. One from the Claude app stays there, and a new message starts it again.

To protect something for good, put a word from its title, folder or program name on the never-stop list under **Settings**. The panel says at once how many rows the list protects. On the command line, `python -m agent_resource_monitor settings never_stop "my-project"` replaces the whole list.

**Settings** also changes the time between samples, the limits for warnings and slowdowns, and when a session counts as idle for long. How long history is kept can only be changed on the command line, because a lower value deletes history for good.

The page is served on this PC only, and closes by itself 10 minutes after its tab is closed.

### From the tray

A small program puts the screen in the Windows tray. Build it once, which takes a second and installs nothing:

```powershell
.\scripts\build-tray.ps1
```

Then start `dist\AgentResourceMonitor.exe`. It opens the screen and adds an icon with four bars, grey while the screen is stopped. A click opens the screen. A right click offers **Open viewer**, **Start viewer** or **Stop viewer**, and **Exit**. The program holds the path to your Python and to this folder, so build it again if either moves.

Recording does not depend on it. The scheduled task keeps running either way.

## Design principles

- **Local only.** It reads the machine it runs on and makes no network calls.
- **Nothing stops on its own.** Every stop is a deliberate click.
- **Fails soft.** Agent tools change their internal files without notice. An unreadable file is skipped, not fatal.

## Platform

Windows first. A local web page comes first, started from a small desktop launcher. A native tray app may follow. macOS support is possible later but not planned yet.

## How it identifies agent sessions

Claude Code writes a small file for each running session, which links the session's process to its name and status. The tool reads only those files. That format is undocumented and may change in any Claude Code release, so the tool treats it as best effort. Other agents' processes are identified by their program and command line.

## License

[MIT](LICENSE)
