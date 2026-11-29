# DocEng

DocEng is a local-first, asynchronous document-processing project. The FastAPI
intake API persists request state, queue entries, initial results, and audit events
under the configured data root, verifies local documents, and exposes status and
result polling. There is no classification or extraction worker yet.

## Architecture and scope

The package is organized around the boundaries in [the design](docs/design.md):

- `domain` contains shared document and lifecycle types.
- `api` contains the FastAPI application, request/response models, and HTTP contract.
- `application` contains request intake, polling, queue-capacity, and rate-limit policies.
- `infrastructure` contains atomic filesystem ledger/result stores, a directory
  queue, an append-only JSONL audit writer, and local document source/verifier
  adapters. In-memory request adapters remain
  available for isolated use.
- `worker` is reserved for the separate processing process.

The domain layer defines typed processing requests and document references,
classified and extracted outcomes, validation findings, review outcomes,
technical failures, and processing records. Request and document state transitions
are explicit and reject terminal or skipped-state transitions. Application ports
define replaceable boundaries for ledger storage, queues, results, audit, document
sources and verification, classification, and extraction. Local filesystem source
and verifier adapters are implemented; S3/GCS, classification, and extraction
remain out of scope.

The API validates requests, rejects duplicate trace IDs, applies per-requestor
rate limits, and accepts requests with `202 Accepted` after persistence succeeds.
Accepted requests stay in `QUEUED`/`PENDING` until a worker is implemented.
Results are immediately retrievable and are updated by the result-store port when
processing is added. Queue claims move manifests atomically from `pending` to
`processing`; this is intended for the designed single-consumer worker, not
multi-worker coordination. Audit is append-only JSONL, with each event carrying
trace, stage/outcome and optional model request/response, model identity, and token
metadata. There is no database, broker, cloud client, real LLM integration,
authentication, classification, extraction, or document-processing pipeline.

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

The local API is available at `http://127.0.0.1:8000`. Intake and polling use
filesystem state shared through `DOCENG_DATA_ROOT`; no worker consumes requests,
and no document processing is performed.

## API contract

`POST /v1/document-requests` takes a JSON envelope with a non-empty `documents`
list and optional, free-form `additional_info`. Supply these required headers:

| Header | Meaning |
| --- | --- |
| `trace-id` | Client-supplied UUID; the request identity used by status and result URLs. |
| `requestor-id` | Originator identifier used as the in-memory rate-limit key. |

Each document has a unique `document_id`, `storage_info` (`storage_type` and
relative `path`, with optional file metadata), and a `document_type`. Supported
contract values are `local_filesystem`, `s3`, and `gcs` for storage and `payslips`
and `invoice` for document type. S3 and GCS are contract values only; no connectors
are implemented.

The acceptance response is `202` with the trace ID and status/result URLs. Duplicate
trace IDs return `409` with `trace_id_already_exists`; duplicate document IDs,
invalid references, unsupported storage types, and malformed input receive
structured `422` responses. A full in-memory queue returns structured `503`.
Errors use a stable `error` object containing `code`, `category`, `message`, and
`retryable`.

Polling contracts:

- `GET /v1/document-requests/{trace_id}` (status)
- `GET /v1/document-requests/{trace_id}/status`
- `GET /v1/document-requests/{trace_id}/result`

The result contract echoes the submitted envelope and adds `extracted_info` and
document-level `errors` to every document, plus request-level `errors`. Until a
worker is implemented, status reports `QUEUED` and `PENDING`, while `extracted_info`
and errors are empty. Results must not reveal absolute local paths.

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
| `DOCENG_MAX_QUEUE_CAPACITY` | `100` | Maximum number of requests held in the filesystem pending queue. |
| `DOCENG_RATE_LIMIT_REQUESTS` | `5` | Submission requests allowed in the configured window. |
| `DOCENG_RATE_LIMIT_WINDOW_SECONDS` | `60` | Sliding-window duration. |
| `DOCENG_LOG_LEVEL` | `INFO` | Minimum level for structured JSON application logs (`DEBUG`, `INFO`, `WARNING`, `ERROR`, or `CRITICAL`). |

The API resolves and verifies local files before persistence. It blocks traversal,
symlinks, non-regular files, mismatched MIME/extensions, unsupported formats,
corrupt or encrypted PDF files, and configured size limits. S3/GCS values remain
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

The tests check the rate-limit policy, structured request validation, route
availability, and equality between the checked-in OpenAPI document and FastAPI's
generated schema.