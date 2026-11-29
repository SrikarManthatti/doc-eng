# DocEng

DocEng is a local-first, asynchronous document-processing project. The FastAPI
intake API verifies and durably queues local documents under the configured data
root. A separate single-consumer worker verifies and classifies documents,
persists results, and records append-only audit events. No real model or external
service is called.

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
payslip terms represented by the YAML files in [prompts/classification](prompts/classification);
unrecognized or mismatched documents complete with a review finding. Classification
audit entries contain mock prompt/response evidence, estimated token counts, and
duration. No extraction logic is implemented. Only local PDF files are supported;
S3/GCS remain contract values without adapters. The filesystem queue is designed
for one worker, not distributed consumers or exactly-once execution.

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
after a crash, claimed queue manifests are recovered and reprocessed on startup.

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
document-level `errors` to every document, plus request-level `errors`. Extraction
is intentionally not implemented, so `extracted_info` remains empty.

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
`trace_id` from the request header or polling URL, and `requestor_id` from its
header; unavailable identities are emitted as `null`.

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
deterministic classification, worker lifecycle, review findings, retries, claimed
job recovery, graceful shutdown, and equality between the checked-in OpenAPI
document and FastAPI's generated schema.

## Recovery and limitations

The worker is sequential and intended to run as one process. A restart moves
claimed work back to the pending queue and resets non-terminal document states;
bounded retries apply only to technical failures. Processing is at-least-once:
a crash after result persistence can cause deterministic results and audit events
to be written again. Filesystem writes are compensated during intake, but the
filesystem does not provide a multi-file transaction. There is no OCR, extraction,
S3/GCS access, authentication, tenant isolation, or multi-worker coordination.
The classifier uses simple deterministic text markers, not semantic document
understanding.