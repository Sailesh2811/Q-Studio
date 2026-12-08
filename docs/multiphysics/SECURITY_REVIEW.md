# Multiphysics security review (Phase 2.0 M9)

A review of everything Phase 2.0 added, done on 2026-11-01 on branch `phase2`. It covers the multiphysics and frame
routes, Aiden's physics tools, the scenario parser and the exports. PLAN.md §20 is the plan this checks against.

Each row gives what was checked, how, and the result. **Fixed** means a real finding, fixed with a regression test.
**OK** means checked and found sound, with the existing test that shows it where there is one. **Accepted** means a
residual risk that is left as it is, with the reason.

## Summary

| # | area | finding | result |
|---|---|---|---|
| S1 | scenario parser | a block map of 1024 × 1024 cells became a million small Python lists | **Fixed** |
| S2 | rate limits | validate, estimate and the frame exports were in no rate-limit class | **Fixed** |
| S3 | frame API | a range or a GIF of *k* frames read and decompressed the whole display file *k* times | **Fixed** |
| S4 | frame API | the node id (from the person's graph) went into `Content-Disposition` as written | **Fixed** |
| S5 | frame API | a frame as JSON was not checked against the response cap | **Fixed** |
| S6 | Aiden | a signed confirmation stayed valid for an hour, in any later reply, and could be reused | **Fixed** |
| S7 | Aiden | one model message could start any number of small runs | **Fixed** |
| S8 | Aiden | small runs (under the confirmation threshold) start without a confirmation | Accepted |
| S9 | `.qgraph.yaml` | YAML alias expansion when a file is loaded | Accepted (client side only) |

## Routes: `/v1/multiphysics/*`

| check | how | result |
|---|---|---|
| authentication | all four routes (`catalog`, `templates`, `validate`, `estimate`) take `Depends(current)`; read in `qstudio_api/multiphysics.py` | OK |
| project scoping | the routes are stateless: they read no stored data, so there is nothing to scope | OK |
| body size | the hardening middleware refuses bodies over 16 MB (`QSTUDIO_MAX_BODY_MB`), and the route refuses a scenario over 2 MB (413, `MAX_SCENARIO_BYTES`) | OK |
| grid and step caps | `GRID_RANGE` (8–1024 per axis), `MAX_BLOCKS` (256) and `MAX_BLOCK_CELLS` (65,536) are checked while parsing. The cell and step caps (`multiphysics.max_grid_cells`, `max_steps`) are guards. The worker checks them again before it allocates (`tests/unit/test_physics_guards.py`) | OK |
| **S1** resource exhaustion through a large map | Measured with `validate_scenario` on 1 MB maps, inside the 2 MB cap. A 1024² map of one solid key took 0.74 s and 246 MiB peak RSS. Expanding a 16-key map of the same size took 3.9 s and 114 MiB (tracemalloc), because every cell became an `[i, j]` list | **Fixed:** `scenario_map.expand(as_arrays=True)` builds each block's cells with NumPy, and the parser takes them as arrays. The one-key map now takes 0.19 s and 100 MiB. The 16-key expansion takes 0.05 s and 23 MiB. Tests: `tests/unit/test_physics_builder.py::test_a_large_map_is_expanded_as_arrays_within_a_small_budget` (a 64 MiB budget), `::test_a_stray_map_character_is_named_at_its_first_place_in_reading_order` |
| huge `cells` lists | 256 blocks of 1,024 listed cells (2.5 MB of JSON, so a 413 at the API anyway): 0.22 s, 84 MiB | OK |
| a `rect` larger than the grid or than `MAX_BLOCK_CELLS` | refused before `meshgrid` (`scenario.py::_cells`) | OK |
| **S2** rate-limit class | `validate` runs the parser, `estimate` the parser plus a timing run (once per process, `@cache`), and an export renders frames. None of these was in a class of `hardening.CLASSES` | **Fixed:** a new class `multiphysics` (`POST /v1/multiphysics/validate|estimate`, `GET /v1/runs/{id}/frames/export`), default `ip=600/60,principal=300/60`, `QSTUDIO_RATE_LIMIT_MULTIPHYSICS`. Test: `tests/unit/test_hardening.py::test_the_multiphysics_checks_and_exports_are_rate_limited` |

## Routes: `/v1/runs/{id}/frames…`

| check | how | result |
|---|---|---|
| authentication and org scoping | every route loads the run through `own_run` (another org's run is a 404) before it reads any parameter | OK: `tests/unit/test_frames.py::test_frames_are_scoped_to_the_runs_org_and_project` |
| project scoping | with `project_id`, a run of another project is the same 404 | OK: same test |
| path traversal in frame names | frames are read by content hash from the manifest (`blobs.read(org, sha)`); `{index}` must be digits; `field` and `node` only select among the manifest's names. No path is built from a request parameter | OK |
| **S4** export file names | the download name was `{node}-{run}-{field}-{frame}.{ext}`, and `node` is the person's graph node id (schema `^[^/]+$`: quotes, `;`, CR/LF allowed) | **Fixed:** `frames.safe_filename` keeps `[A-Za-z0-9._-]`. Tests: `test_download_names_keep_only_safe_characters`, `test_an_export_names_its_file_safely_whatever_the_node_id` |
| size caps | ranges, PNG, GIF, npz, CSV and VTI estimate their size and refuse over `multiphysics.frames.max_response_bytes` (16 MiB) **before** building | OK: `test_responses_over_the_configured_cap_are_refused` |
| **S5** JSON frame | `format=json` was not capped (it was bounded only by the grid cap) | **Fixed:** capped at 24 bytes per value. Test: `test_a_json_frame_is_within_the_response_cap` |
| **S3** repeated reads | a range or GIF of *k* frames opened the display file *k* times. At 512² with 1,000 frames that file is about 150 MB (BENCHMARKS.md, "Multiphysics solver"), so one request could read gigabytes | **Fixed:** `Frames.displays` and `Frames.raws` read a file once per request. Test: `test_a_range_or_a_gif_reads_the_display_file_once` (2 reads for a 13-frame range or GIF, 3 for the raw npz) |
| GIF/PNG size bombs | the server writes images and never decodes one. Output size is capped before rendering: PNG `nx·ny·scale²·3`, GIF `frames·nx·ny·scale²`, `scale` ≤ 16, `ms` 20–5,000, `every` ≥ 1 | OK |
| rate limit | exports are in the new `multiphysics` class (S2). Frame reads are not limited, because the Simulation window streams them, and they are cached (`immutable`, ETag) | OK |

## Aiden's physics tools (`qstudio_api/assistant/physics.py`)

| check | how | result |
|---|---|---|
| `validation_id` signing | HMAC-SHA256 over `kind.scenario_sha256.user_id.expires`, with a random per-installation secret (`store.meta_setdefault("multiphysics_handle_secret", token_urlsafe(48))`), truncated to 144 bits and compared with `hmac.compare_digest` | OK |
| expiry | 1 h (`VALIDATION_TTL_S`), checked after the MAC | OK: `test_a_confirmation_is_bound_to_its_scenario_and_person` (an expired id is refused) |
| binding | the id is bound to the scenario's SHA-256 and the person. Another scenario or another person is refused | OK: same test |
| a prompt-injected `run_simulation` | the server validates the scenario again, so the guards apply, and it checks the HMAC. The model cannot make up a validation id, run a refused scenario or exceed the caps | OK |
| **S6** confirmation bypass | a confirmation id issued in this reply is refused (existing). But once issued, it was valid for an hour in **any** later reply, and could be reused. A later message, whether a prompt injection or a model that repeats itself, could start the same costly run again without the person saying so | **Fixed:** a confirmation must be one the previous reply awaited (`Turn.confirmable`, filled from the saved reply), and it is used once. Tests: `test_a_confirmation_is_used_once_and_only_in_the_reply_after_it`, `test_a_costly_run_waits_for_the_persons_own_confirmation` |
| **S7** many runs from one message | every tool call of a model message runs, so one message could queue any number of small runs, none of which needs a confirmation | **Fixed:** at most `MAX_RUNS_PER_REPLY = 3` runs per reply (chosen). Test: `test_one_reply_starts_at_most_a_few_runs` |
| **S8** small runs without a confirmation | runs under 60 CPU s and under 1 Battery start without asking (PLAN.md §16) | **Accepted:** by design. They are still bounded by the plan's concurrency and Battery balance (the run goes through `start_run`, like `POST /runs`), by three runs per reply, and by the `assistant` rate class (20 replies a minute per person) |
| the person's "yes" | whether the next message really confirms is still the model's judgement, not checked in code | Accepted: the confirmation is bound to the next message and used once (S6), so a stale or replayed "yes" does not run anything |

## Scenario files and exports

| check | how | result |
|---|---|---|
| YAML | the server never parses `.qgraph.yaml` (it only writes it, `POST /graphs/export`). The SDK and CLI read it locally with `yaml.safe_load`, and the frontend does not parse YAML | OK |
| **S9** alias expansion | `safe_load` still expands aliases, so a hostile file can use a lot of memory | Accepted: it happens only on the person's own machine, on a file they chose to open |
| secrets in artifacts | frames and fields are numbers; the manifest holds the scenario's hash and the solver version, not the scenario's text | OK |

## Not covered by this review

- No external penetration test, fuzzing campaign or dependency audit beyond the existing `scripts/security_scan.py` in CI.
- Numba: not adopted (PLAN.md, "M9 as built"), so its JIT cache directory (PLAN.md §20) does not apply.
- MCP: there is no MCP server in Phase 2.0 (user decision, 2026-10-30), so PLAN.md §20's MCP rows do not apply.
