# Push plan (owner only)

**Nothing leaves this machine until the owner says so, and not before the owner confirms the exposed Groq key is
revoked** (`INCIDENT_EXPOSED_KEY.md`). No force-push and no history rewrite are planned or needed.

## Pre-push checks (all must pass, in this order)

1. **Groq key revoked.** After the owner revokes it in the Groq console: `scripts/verify_key_revoked.sh` must print
   "Revoked" (one no-cost request; the key is read from history into memory and never printed).
2. **Full-history secret scan** with gitleaks 8.28.0 (`QSTUDIO_GITLEAKS=<path> python3 scripts/check_secrets.py
   --check`): the only real finding is the revoked key, allow-listed by exact fingerprint in `.gitleaksignore`
   with a reference to the incident record; every other allow-listed fingerprint is a reviewed test fake.
   The Qaulium Admin repository: `make release-check` includes its own scan (`ADMIN_GITLEAKS`).
3. **`scripts/release_check.sh` (full, not `--fast`)** on the commit to be pushed, with Docker running so the
   PostgreSQL contract, the platform suite and the Caddy parse also run. Hosted CI may be unavailable until GitHub
   Actions billing is restored; the local run is the evidence. Note: the image-scan acceptances in
   `config/security-accepted.yaml` expire on **2026-11-23**; re-review them before then.
4. **Tags to push** are decided by the owner: `phase2-4-complete` (and, if wanted, `v0.9.0-beta.1`, which was
   sealed but never pushed). The release-candidate tag only after its name is approved. `backup/*` tags stay local.

## Commands (Studio)

```bash
cd qstudio
git fetch origin
git merge-base --is-ancestor origin/main main && echo "fast-forward: ok"   # must print ok
git push origin main                       # fast-forward only; never --force
git push origin phase2-4-complete          # each tag the owner chose, one by one
```

Feature and phase branches are not pushed unless the owner wants them on the remote.

## Commands (Qaulium Admin)

The admin repository has **no remote** configured here. The owner creates its own private repository (under the
new name, see `NAMING.md`), then:

```bash
cd qualium-admin
git remote add origin <the admin repository URL>
git push origin main                       # after its own Step B
```

## After the push

- Hosted CI runs on the pushed commit once billing is restored; compare its results with the local
  `release_check` run and record differences in `GO_NO_GO.md`.
- Staging deploy and `qstudio verify-deploy` follow `DEPLOY_TO_RAILWAY.md` §15 (owner).
