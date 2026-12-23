# Safety model

This page says what the tool may read, store and do. A change that breaks a rule here needs a change to this page first.

**Today the tool only records.** It cannot stop anything yet. The rules for stopping are written down now so that the code is built to them.

## What it reads

- The Windows process table, memory totals and GPU counters.
- `~/.claude/sessions/*.json`, the small files Claude Code writes for each running session. It never opens the `.key` files beside them.
- The private memory of the processes in sessions, leftovers and Codex, to show what stopping them would free.
- Command lines, in memory only, to tell what kind of program a process is.

## What it stores

One SQLite database in `~/.agent-resource-monitor/`. The `AGENT_RESOURCE_MONITOR_HOME` environment variable moves it.

- **Figures:** memory, CPU and GPU by owner, with program names.
- **Sessions:** ID, title, working folder, status, when the status changed, and which app started it.
- **Processes:** numbers, start times, and CPU and GPU totals from the last run only.
- **Your settings** and each change to them, including the names on the never-stop list.
- **Events:** what the collector noticed, such as new field names in the session files.
- **Treat the file as private.** It holds session titles and folder names.
- **It never holds** a command line, a program's path or the content of a session.
- **Short labels** such as `@playwright/mcp` are derived from command lines. Option values, assignments, web addresses and anything shaped like a key are left out before a label is chosen.
- **Nothing leaves the PC.** The tool makes no network calls.

## How it knows a process

Windows reuses process numbers, so a number alone never identifies a process. The tool uses the number together with the start time, and both must match within one millisecond. A process counts as a child only when its parent started before it, or at most one second after it, because a clock correction can make a child look older.

## Rules for stopping (not built yet)

What may be stopped at all, and what needs a second confirmation, is still being decided. These rules hold either way, except that the list in rule 5 may change.

1. Nothing stops without a person choosing it and confirming it.
2. Every check runs again at the moment of the stop, not only when the page was drawn.
3. A stop ends an explicit list of processes, children first. Each start time is checked on an open handle, and the stop goes through that same handle, so a reused number can never be hit.
4. `taskkill /T` is never used. It can follow a reused number into an unrelated program.
5. The tool refuses to stop a session that is working or waiting, a process of another user, anything on the never-stop list, and itself.
6. Every stop, refusal and cancellation goes into the activity log, which is never deleted.

## When something goes wrong

- A session file that cannot be read is skipped and noted as an event.
- Missing GPU counters leave the GPU figures empty. An empty figure means "not known" and is never shown as zero.
- If the process table cannot be read completely, no sample is stored. The error goes to `collector.log` beside the database.
