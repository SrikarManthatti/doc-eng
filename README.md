# DocEng

DocEng is a local-first, asynchronous document-processing project. The FastAPI
intake API verifies and durably queues local documents under the configured data
root. A separate single-consumer worker verifies, classifies,
routes through versioned mock extraction schemas, validates results, and records
append-only audit events. No real model or external service is called.

## Architecture and scope

The package is organized around the boundaries in [the design](docs/design.md):

- `domain` contains shared document and lifecycle types.
- `api` contains the FastAPI application, request/response models, and HTTP contract.
- `application` contains request intake, polling, queue-capacity, and rate-limit policies, deterministic classification, and worker lifecycle orchestration.
- `infrastructure` contains atomic filesystem ledger/result stores, a directory
  queue, an append-only JSONL audit writer, and local document source/verifier
  adapters. In-memory request adapters remain available for isolated use.
- `worker` provides a standalone command-line process and does not depend on
  FastAPI.

The domain layer defines typed processing requests and document references,
classified and extracted outcomes, validation findings, review outcomes,
technical failures, and processing records. Request and document state transitions
are explicit and reject terminal or skipped-state transitions. Application ports
define replaceable boundaries for ledger storage, queues, results, audit, document
sources and verification, classification, and extraction. Local filesystem source
and verifier adapters are implemented; S3/GCS remain out of scope.

The API validates request metadata and unique trace IDs, verifies supported local
documents under the configured input root, enforces per-document and aggregate
byte limits, then persists the initial ledger/result, intake audit event, and queue
manifest before returning a typed `202 Accepted`. Queue capacity includes both
pending and claimed requests. Failed intake persistence is compensated; duplicate
IDs return `409` without overwriting existing state.

The worker claims one request at a time, re-verifies documents, and invokes a
deterministic classifier. The classifier recognizes the simple invoice and
payslip terms represented by the YAML files in [prompts/classification](prompts/classification).
The classifier category, not the caller's declared type, selects the extraction
schema and fields. A declared/classified mismatch still extracts using the
classified category and completes with a review finding. Unclassified and
unsupported categories stop before extraction. Schema findings require review
without becoming technical failures.

The mock registry supports:

| Category | Required fields | Optional fields |
| --- | --- | --- |
| `invoice` | `invoice_number` (non-empty string), `invoice_date` (ISO date), `total_amount` (decimal string), `currency` (three uppercase letters) | `supplier_reference` (non-empty string) |
| `payslips` | `employee_name` (non-empty string), `pay_period` (`YYYY-MM`), `gross_pay` and `net_pay` (decimal strings), `currency` (three uppercase letters) | `department` (non-empty string) |

These are synthetic demonstration schemas. Validation checks required fields,
types, and formats only; no undocumented arithmetic, tax, payroll, or other
business policy is applied. The deterministic mock uses labeled content markers
when present and otherwise emits synthetic fixture values. Audit entries record
versioned mock prompt/response payloads, estimated token counts, duration,
`trace_id`, and `document_id`. No extraction logic invokes a model, provider, or
network service.

Only local PDF files are supported; S3/GCS remain contract values without
adapters. The filesystem queue is designed for one worker, not distributed
consumers or exactly-once execution.

The checked-in OpenAPI 3.1 contract is
[openapi/openapi.yaml](openapi/openapi.yaml). FastAPI serves the generated contract at
`/openapi.json` and Swagger UI at `/docs`.

## Requirements and setup

- Python 3.11 or newer
- [uv](https://docs.astral.sh/uv/)

Install the project and development tools:

```bash
uv sync --all-groups
```

Start the API:

```bash
uv run uvicorn doceng.bootstrap:app --reload
```

In a second terminal, start the worker against the same settings/data root:

```bash
uv run doceng-worker
# Equivalent: uv run python -m doceng.worker
```

The local API is available at `http://127.0.0.1:8000`. API and worker processes
share filesystem state. The worker finishes the current request on SIGINT/SIGTERM;
after a crash, stale claimed manifests are reconciled on startup using the
configured threshold.

## API contract

`POST /v1/document-requests` takes a JSON envelope with a non-empty `documents`
list and optional, free-form `additional_info`. Supply these required headers:

| Header | Meaning |
| --- | --- |
| `trace-id` | Client-supplied UUID; the request identity used by status and result URLs. |
| `requestor-id` | Originator identifier used as the in-memory rate-limit key. |

Each document has a unique `document_id`, `storage_info` (`storage_type` and
relative `path`, with optional file metadata), and a `document_type`. Only
`local_filesystem` and PDF documents are currently supported. The declared
document type is a hint; classification findings can mark a mismatch for review.
S3/GCS remain contract values only.

The acceptance response is `202` with the trace ID and status/result URLs.
Duplicate trace IDs return `409`; missing, corrupt, encrypted, unsupported, or
oversized files and malformed references receive structured `422` responses. A
full durable queue returns structured `503`. Errors use a stable `error` object
containing `code`, `category`, `message`, and `retryable`.

Polling contracts:

- `GET /v1/document-requests/{trace_id}` (status)
- `GET /v1/document-requests/{trace_id}/status`
- `GET /v1/document-requests/{trace_id}/result`

The result contract echoes the submitted envelope and adds `extracted_info` and
document-level `errors` to every document, plus request-level `errors`. An intake
result is staged and initially empty; the worker persists the final extraction,
findings, and aggregate outcome before marking the ledger and queue terminal.

Submissions are limited to 5 requests per 60 seconds per `requestor-id` by an
in-memory sliding window. Responses include `RateLimit-Limit`,
`RateLimit-Remaining`, and `RateLimit-Reset`; limited requests receive `429` and
`Retry-After`. The limiter is process-local and is not suitable for multiple API
instances.

## Configuration

Settings use the `DOCENG_` environment prefix and are defined in
[.env.example](.env.example). Copy the values into the process environment or a
local `.env` file:

| Variable | Default | Purpose |
| --- | --- | --- |
| `DOCENG_DATA_ROOT` | `./var/doceng` | Filesystem queue, ledger, result, audit, and temporary-write root. |
| `DOCENG_INPUT_ROOT` | `./var/doceng/input` | Allowed local input root. |
| `DOCENG_MAX_DOCUMENT_SIZE_BYTES` | `1048576` | Per-document byte ceiling (1 MiB). |
| `DOCENG_MAX_REQUEST_SIZE_BYTES` | `10485760` | Aggregate referenced-document byte ceiling for verification (10 MiB). |
| `DOCENG_MAX_DOCUMENTS` | `100` | Maximum documents in one submission. |
| `DOCENG_MAX_QUEUE_CAPACITY` | `100` | Maximum pending plus claimed requests in the filesystem queue. |
| `DOCENG_MAX_PROCESSING_ATTEMPTS` | `3` | Maximum attempts before a technical failure is dead-lettered. |
| `DOCENG_PROCESSING_STALE_THRESHOLD_SECONDS` | `300.0` | Age after which a processing manifest or orphaned incomplete ledger record can be reconciled on worker startup. |
| `DOCENG_WORKER_POLL_INTERVAL_SECONDS` | `1.0` | Idle worker polling interval. |
| `DOCENG_RATE_LIMIT_REQUESTS` | `5` | Submission requests allowed in the configured window. |
| `DOCENG_RATE_LIMIT_WINDOW_SECONDS` | `60` | Sliding-window duration. |
| `DOCENG_LOG_LEVEL` | `INFO` | Minimum level for structured JSON application logs (`DEBUG`, `INFO`, `WARNING`, `ERROR`, or `CRITICAL`). |

The API resolves and verifies local files before persistence. It blocks traversal,
symlinks, non-regular files, mismatched MIME/extensions, unsupported formats,
corrupt or encrypted PDFs, and configured size limits. The worker performs strict
PDF parsing and checks page presence before classification. S3/GCS values remain
in the schema but are not supported.

Application logs are written as JSON to stderr. Each request log includes the
`trace_id` from the request header or polling URL, `requestor_id` from its
header when available, and `document_id` for document-stage events. Logs include
component, event, timestamp, stage, and outcome metadata; they are separate from
the append-only audit trail. Log fields contain no extracted values or document
contents.

## Health and operational diagnostics

- `GET /health` confirms basic API process availability.
- `GET /ready` reports `200` only when persistence and input storage are available
  and a fresh worker heartbeat is present; otherwise it returns `503`.
- `GET /v1/diagnostics` reports queue capacity/counts, pending work, worker
  heartbeat status, failure/dead-letter counts, recovery-event count, rate-limit
  settings, and safe runtime limits. It does not expose filesystem paths,
  document contents, extracted values, or secrets.

The worker writes a local heartbeat at `DOCENG_DATA_ROOT/worker/heartbeat.json`.
Its status becomes stale after 30 seconds or ten worker poll intervals, whichever
is greater.

## Repeatable local verification

Run the synthetic end-to-end demonstration against a clean temporary runtime:

```bash
uv run python scripts/verify_e2e.py
```

The demonstration submits an invoice and payslip, runs the local mock worker,
polls status, retrieves the persisted results, calls health/readiness/diagnostics,
and prints only safe operational output. It creates no external network calls.

## Developer checks

Run the focused scaffold checks:

```bash
uv run pytest
uv run ruff check .
uv run ruff format --check .
uv run mypy
uv run lint-imports
```

The tests cover API contract/duplicate/capacity behavior, PDF verification,
deterministic classification and extraction routing, schema validation,
multi-document aggregation, worker lifecycle, review findings, bounded retries,
stale/orphan/final-result reconciliation, graceful shutdown, and equality between
the checked-in OpenAPI document and FastAPI's generated schema.

## Recovery and limitations

The worker is sequential and intended to run as one process. Recovery only
reclaims processing manifests older than the configured stale threshold, settles
terminal queue/ledger inconsistencies, requeues eligible orphaned ledger entries,
and completes the ledger from a persisted final result. A fresh processing
manifest is left alone. Retries are bounded by `DOCENG_MAX_PROCESSING_ATTEMPTS`
and apply only to explicitly recoverable technical failures (`TimeoutError`,
`RecoverableProcessingError`, or OS errors with transient `EAGAIN`, `EINTR`, or
`ETIMEDOUT` codes); permission and unknown exceptions are terminal.

Filesystem state is not transactional across queue, ledger, result, and audit
files. Processing is at-least-once: a crash before final result persistence can
repeat deterministic extraction, and audit history may contain duplicate
execution events. The final result is protected from replacement and audit
evidence is append-only, but neither is tamper-proof. There is no OCR, remote
storage access, authentication, tenant isolation, or multi-worker coordination.
The classifier uses simple deterministic text markers, not semantic document
understanding.