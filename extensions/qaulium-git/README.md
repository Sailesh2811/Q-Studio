# Git

Keep a workflow under Git using the `git` program on your computer. Status: first release.

Studio workflows live in the platform, not in a Git checkout, so this extension **exports** the open workflow into a
repository folder and runs git there. It needs `git` on your PATH; without it every command says so and how to install it.

## Commands

- **Initialise a repository folder**: creates `repos/<name>` inside this extension's own data folder (default name `workflows`).
  The name may hold letters, digits, `.`, `_`, `-` only. `..`, paths, absolute paths and links are refused.
- **Export the open workflow**: writes `workflows/<name>-<id>.json` (sorted keys, 2-space indent, trailing newline; the same
  workflow always gives the same bytes), stages it, shows `git status --short` and `git diff --cached --stat`.
- **Commit**: your message; the author is your own `git config user.name` / `user.email`. If unset you are told what to run;
  no identity is ever invented.
- **Show the log** (1 to 100 commits), **List / Create / Switch branches** (names are checked with `git check-ref-format`; a leading `-` is refused).
- **Set the remote** and **Push**: `https://` and ssh remotes only (`https://host/o/r.git`, `ssh://git@host/o/r.git`, `git@host:o/r.git`).
  `file://`, `ext::`, `http://`, `git://`, local paths and any URL holding a password or token are refused.

## Permissions

`workflow.read` (export), `project.files.write` (the repository folder), `network` (push only).

Where files go: the manifest has no way yet to declare project folders, so this extension writes only inside its own
data folder (`<extension data>/repos/`), which is narrower than the project area.

## Credentials: read this before pushing

Push uses **your own git credentials**: a credential helper or an SSH agent that already works in your terminal.
Signing in with GitHub in Studio does **not** give git push credentials; Studio discards that token on purpose.
This extension never reads, stores or logs a token, and removes credentials from any URL it shows. Git is run with
`GIT_TERMINAL_PROMPT=0`, so a missing credential fails with a message instead of waiting. On Windows, push keeps the
system git config so Git Credential Manager works; every other command ignores system config.

## Safety

Git runs without a shell, with a time limit and capped output, with hooks disabled (an empty hooks folder), fsmonitor off,
symlinks off, and none of your `GIT_*` environment variables. It is ordinary code running as you, like every extension
(see docs/extensions/SECURITY.md).
