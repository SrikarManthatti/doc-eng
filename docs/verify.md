# Verification guide and results

## Environment

This verification record describes commands run locally in the repository. It
does not imply a CI run. The local environment used Python 3.11.3 and uv
0.11.19 on macOS. Dependencies were already available from the lockfile.

## Setup

On a clean checkout with Python 3.11+ and uv:

```bash
uv sync --all-groups
mkdir -p var/doceng/input
```

`uv sync --all-groups` installs the project and development dependencies.
Creating the default input root is needed for API readiness and for staging
local files. The end-to-end demo reads its checked-in synthetic PDFs from
`sample-data/` and writes retained run state to `var/doceng/`.

## Verification commands

Run from the repository root:

```bash
uv run pytest -q
uv run ruff check .
uv run ruff format --check .
uv run mypy
uv run lint-imports
uv run python scripts/verify_e2e.py
git diff --check
```

Focused checks that cover the final documentation/demo changes:

```bash
uv run pytest -q tests/integration/test_api_contract.py tests/integration/test_worker.py
uv run ruff check .
uv run ruff format --check .
uv run python scripts/verify_e2e.py
```

The integration suite validates the generated OpenAPI contract against
`openapi/openapi.yaml`, intake and error responses, limits, rate limiting,
multi-document processing, audit, retry/recovery, and worker lifecycle. Unit
tests cover domain state, configuration, verification, mock classification and
extraction, filesystem behavior, and rate-limit policy.

## Local results

Commands below were run locally after the final implementation, documentation,
and demo edits.

- `uv sync --all-groups` — passed; resolved 38 packages and checked 37
  installed packages.
- `mkdir -p var/doceng/input` — passed.
- `uv run pytest -q` — **55 passed**.
- `uv run ruff check .` — passed.
- `uv run ruff format --check .` — passed; 50 files already formatted.
- `uv run mypy` — passed; no issues in 31 source files.
- `uv run lint-imports` — passed; all 3 import contracts kept.
- `uv run python scripts/verify_e2e.py` — the current demo uses the checked-in
  samples, returns `QUEUED` then `COMPLETED`, and retains its ledger, result,
  completed queue entry, and audit log under `var/doceng/`. Each run prints the
  trace ID and these file paths.
- `git diff --check` — passed.

These are local results. No CI result is available.

## Demo coverage

`uv run python scripts/verify_e2e.py` is an in-process test/demo. It uses three
checked-in synthetic PDFs under `sample-data/`, submits one
multi-document request through the FastAPI ASGI app, sees initial `QUEUED`
status, processes the request using the worker service, polls final status,
retrieves results, and prints selected JSONL audit evidence and paths to the
persisted runtime records. It verifies:

- one successful invoice extraction;
- a payslip declared as an invoice, with payslip fields selected by
  classification and a `declared_type_mismatch` review finding;
- an unclassified document with `document_unclassified` review finding;
- classification and mock-extraction audit events with mock/estimated-token
  indicators.

This is not a live API/worker process test. API and worker startup can be
verified manually using the separate terminal instructions in
[operate.md](operate.md), but no such live two-process smoke check is claimed
unless its result is added explicitly.

## CI versus local verification

No CI workflow files are tracked in this repository at the time of this
handover. The commands above are local checks only. CI verification is
therefore **not established**. If CI is added, run the same lockfile-based
checks there and record the actual workflow/run result; do not use this local
record as a CI claim.

## Known gaps and interpretation

- Tests exercise a filesystem-backed implementation and deterministic mocks;
  they do not prove behavior with cloud storage, a remote queue/database, OCR,
  or a real LLM.
- The demo executes API routing in-process and invokes `process_next()` on the
  worker service. It does not verify OS process supervision, port binding, or
  deployment.
- There is no performance/load, concurrency, disk-full, crash-injection,
  penetration, or compliance audit verification.
- Filesystem persistence is not transactional across stores, processing is
  at-least-once, and worker scaling is unsupported.
- Prompt YAML is not loaded by the deterministic classifier. No semantic
  classification accuracy is measured.
- The synthetic schemas do not implement business, tax, or payroll rules.
- Documentation contents are not automatically tested for factual accuracy;
  command examples and the demo are manually exercised.
