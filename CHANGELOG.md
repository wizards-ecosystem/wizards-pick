# Changelog for The Wizard's Pick

This file records user-visible changes. The project uses semantic versioning.

## 0.3.0 - 2026-12-26

- Preserve command-output tails, bound reply continuation, and version SQLite migrations.
- Ctrl-C stops the running command or model reply, records the interrupted command, and returns to
  the prompt. Previously Pick exited and the command kept running.
- Show control and invisible characters as escapes in the terminal and in reports, so output cannot
  hide part of a proposed command.
- Run commands without standard input, and return on time when a detached child keeps output open.
- Reject proposals whose commands are not text, and replies that end early or report an error.
- Report model, storage, report-path and settings failures as messages instead of tracebacks, with
  documented exit statuses. Invalid numeric settings are now errors.
- Report when a command may still be running because it belongs to another user, for example after
  `sudo`, or started its own session.
- Never treat a code fence as the proposal when the reply contains a JSON block. In `automated`
  mode, accept proposals only from fences tagged as JSON or shell, because models quote target
  output in untagged ones.
- `--session` and `--new` together are now an error with exit status 2.
- Resume sessions whose names contain square brackets.
- Tell the model to stay within recorded targets, exclusions and testing window instead of never
  refusing.
- Setup script: delete the Ollama archive after installing and failed model downloads.
- Removed the experimental `scripts/bake_rope.py` and the `rope` extra. The model it produced failed
  the setup script's checksum.
- Removed the undocumented `WIZARDS_PICK_PROJECT_ROOT`. Set `WIZARDS_PICK_DATA_DIR` to
  `<root>/.wizards-pick` instead.

## 0.2.0 - 2026-09-05

- Added manual, assisted, and automated command execution modes.
- Added session scope, findings, command history, and Markdown report export.
- Added context-window budgeting for the local model.
- Pinned and verified the default Ollama and GGUF downloads.
- Added owner-only local state and report permissions on POSIX systems.
- Added bounded command output capture and process-group timeout cleanup.
- Added CI, CodeQL, Dependabot, packaging checks, and trusted PyPI publishing.
