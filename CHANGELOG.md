# Changelog

All notable changes to this project are documented in this file. The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and the project uses [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Added

- A collector that records memory, CPU and GPU by owner into a local SQLite database, with `collect`, `status` and `settings` commands.
- Owners for agent sessions, leftovers, Codex, the Claude desktop app, browsers and other programs.
- Hourly roll-up of samples older than the retention setting, 90 days by default.
- A Windows notification when committed memory reaches 85 percent, naming the largest owners. The `warn_commit_pct` setting changes the limit, and `test-warning` shows a sample.
- The helpers inside Codex, with the number of copies, memory, CPU and age of each. They are kept as long as raw samples.
- `forget-titles`, which deletes the titles and folders of old sessions, and the `title_days` setting, which does it daily and is off by default.
- Databases from the first schema version are upgraded when the tool opens them.
- A script that registers the collector as a scheduled task.
- `AGENTS.md` and a page on the safety model.
