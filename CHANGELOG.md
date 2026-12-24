# Changelog

All notable changes to this project are documented in this file. The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and the project uses [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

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
