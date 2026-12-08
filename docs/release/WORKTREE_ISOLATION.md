# Phase 2.5 worktree and isolation

Recorded 2026-11-09T12:15Z.

| Item | Value |
|---|---|
| Worktree | `/home/hari/QauliumAI/Development/Studio/qstudio-rh` |
| Branch | `release-hardening` |
| Base commit (proposed, needs owner confirmation) | `fe4b980`, the tip of `phase2-4`, which contains phase2-3 and the 2026-11-06..09 polish and fixes |
| Python environment | `qstudio-rh/.venv` (own `uv sync`; `qstudio_api` imports from this worktree) |
| Data directory | `~/.qstudio-rh/` (`QSTUDIO_HOME`), scratch DBs under `~/.qstudio-rh/tmp`; `TMPDIR` set there for heavy jobs |
| Ports reserved for this phase | API 8865, web 3865, compose project `qstudio-rh` (container and volume names prefixed `qstudio-rh-`) |
| Ports already in use on this machine (not ours, never touched) | 22, 53, 631, 3000, 8000, 11434 |
| Docker | no containers running when the phase started |
| Main checkout | `qstudio/` stays on `phase2-4` with another session's uncommitted files; not touched |
| Admin repo | `qualium-admin/` on `main` (`365bc14`), clean; a worktree for it is made only when its milestone starts |

Rules in force: no push or merge; no pkill, prune or `rm -rf` outside this worktree; heavy jobs one at a time with `nice -n 10` and at most 2 threads; no real credentials, cloud, hardware or model-API spend without approval and a cap.
