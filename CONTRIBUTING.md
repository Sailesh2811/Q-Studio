# Contributing to Qaulium Studio

Qaulium Studio is proprietary software of Qaulium AI (see `LICENSE`). Contributions are made by people Qaulium AI
has a written agreement with. Third-party components keep their own licences (`NOTICE`).

The developer guide is [docs/project/development.md](docs/project/development.md): the repository layout, the test
markers and the generated files.

## Set up

```text
uv sync                                     # backend (Python 3.12; versions pinned in uv.lock)
cd frontend && npm ci                       # the web app
cd ../docs && npm ci                        # the docs site (VitePress)
```

Never point a script or a test at your own database. Set `QSTUDIO_DB` and `QSTUDIO_HOME` to a scratch folder
before you run Python that imports `qstudio_api`: importing it migrates the database it finds.

## Before a commit

Run the same gates CI runs. `scripts/release_check.sh` runs all of them locally (CI has been blocked by billing
since 2026-10-30, so the local run is the check that counts):

```text
scripts/release_check.sh --fast                       # every gate except the slow suites and end-to-end tests
uv run python scripts/check_naming.py --check         # product and company names spelled one way
uv run python scripts/check_banned_names.py --check   # no competitor names in anything users see
uv run python scripts/gen_docs.py --check             # generated reference pages are current
uv run python scripts/doc_tests.py                    # the docs' command and code samples run
```

If you changed a frozen contract (API, CLI, schemas, database, deploy file, config keys), read
`docs/release/COMPATIBILITY.md` first: a breaking change needs an entry in `contracts/accepted-breaks.yaml`.

## Documentation rules

- **Status on every feature page.** A user page starts with its status: Shipped, Beta, Not in this release or
  Experimental, as `docs/release/FEATURE_DISPOSITION.md` records it. Say what it does not do.
- **No claims beyond what was measured.** Label estimates as estimates. Do not describe a closed feature as working
  in production, and do not document features that do not exist (QEC, Node Forge, an MCP server).
- **Generated pages are never edited by hand.** Pages that say near the top that they are generated
  (`docs/reference/api.md`, `cli.md`, `nodes.md`, `ports.md`, `backends.md`, the component pages,
  `docs/release/ENVIRONMENT.md`) come from the code: change the code, then run `scripts/gen_docs.py`,
  `scripts/gen_component_docs.py` or `scripts/gen_env_docs.py`.
- **Every command sample is tested.** In the pages `scripts/doc_tests.py` lists, each `bash`, `python` or `yaml`
  block needs a marker comment on the line before it: `<!-- doctest: offline -->`, `stack`, `prodlike`, `plan`, or
  `skip reason="..."`. Use a `text` block for output examples.
- **Names.** Qaulium Studio (the product), Qaulium AI (the company), Qaulium Admin (the admin app), MENOS (the
  simulator). Identifiers such as `qstudio` and `QSTUDIO_*` stay as they are. No competitor names
  (`config/banned_names.yaml`).
- **Plain words.** Short sentences; one idea each.

## Commits

- One logical change per commit, with a message that says what changed and why.
- Commit or push only to your own branch; the `main`, `release/*` and `release-hardening` branches take merges.
- When an AI assistant helped write a commit, end the message with a blank line and its trailer, for example
  `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.
- Never commit secrets. `scripts/check_secrets.py` scans the history in CI, and a key that reached a commit must be
  rotated (`docs/release/INCIDENT_EXPOSED_KEY.md`).

## Reporting a security problem

Do not open a public issue. Follow `SECURITY.md`.
