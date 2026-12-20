# Repository Guidelines

## Project Structure

OpenRig Dashboard is a local Herdr terminal plugin for Linux and macOS. All source files live at the repository root.

- `dashboard.py` draws the curses interface, handles keyboard input, and samples process usage.
- `localrig.py` discovers local teams, resolves Lead roles, and queries the queue.
- `projects.py` validates project folders and saves project selections. The queue and blocked item views are read-only.
- `herdr-plugin.toml` declares the plugin. `start.sh` launches it, while `install.sh` and `install.py` handle registration.
- `test_*.py` contains the unit tests. Add new runtime files to the explicit release list in `release_files.py`.

## Development and Packaging

Use Python 3.9+ with curses, tmux, Herdr TUI 0.9.5+, and the OpenRig CLI. Run commands from the repository root.

- `python3 -m unittest -v` runs the full test suite.
- `sh start.sh dashboard` runs the working copy in an interactive terminal. Dashboard actions can affect live local sessions.
- `sh install.sh` installs the dashboard and registers the plugin with Herdr. Start Herdr and OpenRig first.
- `python3 pack.py OUTPUT_DIR` builds the release ZIP and prints its SHA-256 checksum. Replace `OUTPUT_DIR` with the desired output directory.

## Coding Style

Use four spaces for Python indentation, `snake_case` for functions and variables, and uppercase names for constants. Keep shell scripts compatible with POSIX sh. Preserve Korean interface text and use `clip()` when truncating wide characters. No formatter or linter is configured.

## Testing Guidelines

Name test methods `test_<behavior>` and use `unittest.mock.patch` to isolate CLI calls and process data. Run one case with `python3 -m unittest test_dashboard.Tests.test_local`. No coverage threshold is configured. Add regression tests for changes to remote-host rejection, Lead selection, or busy-seat protection. Check both Linux and macOS when changing resource reporting.

## Commits and Pull Requests

Keep personal settings, credentials, and machine-specific paths out of tracked files and screenshots.

Follow the short, imperative subjects in Git history, such as “Preserve Ubuntu dashboard 1.0.0”. Describe the behavior change, link any related issue, and report the tests and platforms checked. Include a terminal screenshot for visible interface changes.
