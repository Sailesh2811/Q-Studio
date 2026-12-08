# One-command local gates (Phase 2.5). The release does not depend on hosted CI.
.PHONY: release-check release-check-fast secrets

## Every CI gate, locally (slow suite and end-to-end included). Docker-only gates report SKIPPED without Docker.
release-check:
	scripts/release_check.sh

## The same without the slow acceptance suite and end-to-end tests.
release-check-fast:
	scripts/release_check.sh --fast

## Full-history secret scan (needs gitleaks 8.28.0; see scripts/check_secrets.py).
secrets:
	python3 scripts/check_secrets.py --check
