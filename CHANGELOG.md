# Changelog

All notable changes to this project are documented in this file. The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and the project uses [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Added

- A collector that records memory, CPU and GPU by owner into a local SQLite database, with `collect`, `status` and `settings` commands.
- Owners for agent sessions, leftovers, Codex, the Claude desktop app, browsers and other programs.
- Hourly roll-up of samples older than the retention setting, 90 days by default.
- A script that registers the collector as a scheduled task.
- `AGENTS.md` and a page on the safety model.
