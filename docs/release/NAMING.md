# Naming: how the company and the products are spelled

Status: **decided and applied** (owner, 2026-11-09). Studio: branch `rh-naming`. Admin repository: branch
`release-hardening`. `scripts/check_naming.py` (one per repository, independent code) keeps it that way in CI.

## 1. The rule

| Thing | Spelling | Notes |
|---|---|---|
| Company | **Qaulium AI** (two words) | In prose, UI, copyright lines, `LICENSE`, node-manifest `author` |
| Product | **Qaulium Studio** | Page title, wordmark, emails, docs, API title, package descriptions, CLI help, Railway project |
| Simulator | **MENOS** | Unchanged |
| Admin app | **Qaulium Admin** | Page titles, brand, TOTP issuer, package `qaulium-admin` |
| Domain | **`qauliumai.com`**; tests use **`qauliumai.test`** | Contact defaults in docs: `support@qauliumai.com`, `security@qauliumai.com`; examples may use `you@qauliumai.com` |
| Short name | "Studio" in running text | |

Not allowed anywhere users or operators can see (CI fails): the misspellings "Qu**al**ium" and "Qu**il**ium" (any
case, also inside identifiers), the product's former working name (three words: "Quantum", "AI", "Studio"), and any
domain containing the company name other than `qauliumai.com` / `qauliumai.test`. The `.ai` domain with the
misspelled name is **not ours**: it must never appear, not even in an example.

## 2. Identifiers that do not change

| Identifier | Why it stays |
|---|---|
| CLI `qstudio`, Python packages `qstudio*`, npm `@qstudio/*`, images `ghcr.io/qauliumai/qstudio-*` | Code names, not the brand; renaming breaks installs, imports and scripts |
| `QSTUDIO_*` environment variables | Every deployment's configuration |
| `X-QStudio-*` / `X-Qstudio-*` headers | Frozen API (`COMPATIBILITY.md`); header names are case-insensitive |
| `qstudio.*` browser storage keys, `qstudio:*` DOM events, `application/qaulium-*` drag types | Users' local projects and settings |
| `qs.*` node ids | Every saved workflow |
| CSS `.qaulium-flow`, component `QauliumLogo`, npm package `qaulium-studio` | Correct spelling already |
| JSON Schema `$id`s on `https://qauliumai.com/schemas/…` | Changing ids breaks validators and stored documents |
| GitHub organisation `Qaulium-AI-Open-Source` | The real clone URL (`deploy/worker-gpu.Dockerfile`) |
| The admin repository's **directory** (on disk) and its git remote | Not renamed by decision; docs that give its path keep it (exempted, see §5) |
| The admin app's session-signing label (`admin/sessions.py`) | Changing it would sign every staff member out and invalidate stored tokens; exempted in the admin repository |
| Developer paths such as `/home/hari/QauliumAI/...` | Folders, not names |

## 3. What changed (Studio, against `2efe6a0`)

| Variant | Occurrences changed | Where |
|---|---|---|
| Product's former working name → **Qaulium Studio** | 137 | `frontend/index.html`, wordmark, six Supabase email templates, API and scheduler titles, OpenAPI snapshot, CLI and package descriptions, Dockerfile headers, Railway project display name, docs site (title, footer, guide pages), PDF builder strings, dataset cards, `LICENSE`, `NOTICE`, curated publisher label, CHANGELOG, release docs, tests |
| Misspelled company name → **Qaulium AI** | 103 (net 86: the old role name is kept where §5 says why) | 7 dataset cards (publisher, authors, statement, BibTeX key and author), the marketplace collection title, the MFA prompt, catalog and plan docs; generator renamed `scripts/generate_qaulium_datasets.py`; database role (below) |
| One-word company name → **Qaulium AI** | 324 | 103 node manifests, their contract snapshot and the frontend copy (309), the node model's default author, `LICENSE`, `NOTICE`, Aiden's identity prompt, docs footer, register docs |
| Domain the company does not own | 0 in Studio (2 in the admin repository, both replaced) | Contacts now come from `QSTUDIO_SUPPORT_EMAIL` and `QSTUDIO_SECURITY_CONTACT_EMAIL` (settings.py; no address in code) |

Database role: the admin contract's role is renamed by **admin contract 2.0.0** (`docs/architecture/ADMIN_CONTRACT.md`):
an appended migration step with a rename guard, `contracts/admin_contract_v2.sql`, the 1.0.0 file kept as the record.

The old design PDF at the repository root (`Quantum_AI_Studio_Complete_Documentation.pdf`) is a **legacy document**,
kept unchanged and marked as such in `README.md`; `scripts/build_docs_pdf.py` writes a new file name.

Recorded model replies (Aiden's evaluation results and the transcripts quoted from them) keep the name the model
used at the time: editing them would falsify the evidence. They are listed as exemptions.

## 4. Status of the items in the 2026-11-09 audit

| Item | Status |
|---|---|
| Company form, product name, admin name (open questions 1, 2) | Done: Qaulium AI, Qaulium Studio, Qaulium Admin |
| User-visible strings in Studio (MFA prompt, collection title, dataset cards, docs, PDF strings, README) | Done |
| User-visible strings in the admin app (titles, brand, TOTP issuer, licence notice, README, docs, package name) | Done in the admin repository. Staff who enrolled before keep the old issuer label in their authenticator app until they re-enrol |
| Admin repository directory rename (question 3) | Not renamed (decision); the package and display names inside it are renamed |
| "QS" badge, real logo (question 4, register A27) | Open: needs a design decision |
| MFA issuer for Studio (question 5) | Set in the Supabase project's MFA settings (outside this repository): use **Qaulium Studio** |
| Database role (question 6) | Done: admin contract 2.0.0 |
| Dataset citations (question 7) | Done: BibTeX keys and authors renamed before release |
| The misspelled `.ai` domain (question 8) | Not ours: removed from both repositories; contact addresses come from configuration |
| Stale register entries (`NOT_COVERED_REGISTER.md` A27, `STATE_OF_THE_PLATFORM.md` F15) | Done: point here |
| CI check | Done: `scripts/check_naming.py`, CI backend job, `scripts/release_check.sh` |
| Trademark search (register A51) | Open: legal |

## 5. The check and its exemptions

`scripts/check_naming.py --check` scans every text file git knows (not `.git`, `node_modules`, `.venv`, `dist` or
binaries) and each file path. An exemption in `config/naming_exemptions.yaml` names one file and the **exact**
string that may contain an old form, with a reason; an exemption that stops matching fails the check, so the list
cannot go stale. The checker, its exemption list and its unit test are not scanned (they must spell the forms
they look for). Kept on purpose:

- the 1.0.0 role name where the rename itself is implemented, tested or documented (contract SQL v1 and v2, `pg.py`,
  `test_admin_contract.py`, `ADMIN_CONTRACT.md`, `COMPATIBILITY.md`, `CHANGELOG.md`, the historic Phase 2.2 plan);
- the admin repository's directory name in paths (`../qualium-admin`) in release and plan docs;
- recorded model replies (`evals/aiden/`, `docs/multiphysics/AGENT_EVALS.md`);
- this file's history section below.

## 6. History

The audit of 2026-11-09 (before the decision) counted, in Studio: 352 × "QauliumAI", 55 × "Qaulium" alone,
9 × "Qaulium AI", 126 × the misspelling "Qualium", 146 × "Quantum AI Studio", ~10,800 × `qstudio`; in the admin
repository: 67 × "Qualium", 4 × "Quantum AI Studio", 0 × the correct spelling, and two examples on the domain
`qualium.ai`. Its proposal (company "QauliumAI", product "Quantum AI Studio") was not adopted.
