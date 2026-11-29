# DocEng

DocEng is a local-first, asynchronous document-processing project. This repository
currently contains the initial modular-monolith scaffold and API contract. It does
not yet persist submissions or process documents.

## Architecture and scope

The package is organized around the boundaries in [the design](docs/design.md):

- `domain` contains shared document and lifecycle types.
- `api` contains the FastAPI application, request/response models, and HTTP contract.
- `application` contains application policies, currently the submission rate limiter.
- `infrastructure` is reserved for filesystem and other adapters.
- `worker` is reserved for the separate processing process.

The submission and polling routes publish their contract. Valid requests return a
structured `501 WORKFLOW_NOT_IMPLEMENTED` response until the filesystem queue,
ledger, and processing workflow are built; invalid submissions still receive
validation errors and submission attempts are rate-limited. No processing success
is implied.
There is no database, broker, cloud client, real LLM integration, authentication,
or document-processing pipeline in this scaffold.

The checked-in OpenAPI 3.1 contract is
[docs/openapi.yaml](docs/openapi.yaml). FastAPI serves the generated contract at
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
uv run uvicorn doceng.api.main:app --reload
```

The local API is available at `http://127.0.0.1:8000`. Processing routes are
intentionally not operational yet; `/docs` and `/openapi.json` are available for
contract inspection.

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

The planned acceptance response is `202` with the trace ID and status/result URLs.
The scaffold currently returns `501` until submission is backed by durable queue
and ledger writes. Duplicate document IDs and malformed input receive a structured
`422`; the contract defines `409` for duplicate trace IDs. Errors use a stable
`error` object containing `code`, `category`, `message`, and `retryable`.

Polling contracts:

- `GET /v1/document-requests/{trace_id}/status`
- `GET /v1/document-requests/{trace_id}/result`

The result contract echoes the submitted envelope and adds `extracted_info` and
document-level `errors` to every document, plus request-level `errors`. The status
and result routes also return `501` until workflow persistence is implemented.
Results must not reveal absolute local paths.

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
| `DOCENG_DATA_ROOT` | `./var/doceng` | Future filesystem state root. |
| `DOCENG_INPUT_ROOT` | `./var/doceng/input` | Future allowed local input root. |
| `DOCENG_MAX_DOCUMENT_SIZE_BYTES` | `10485760` | Configured per-document size ceiling. |
| `DOCENG_MAX_REQUEST_SIZE_BYTES` | `26214400` | Configured aggregate size ceiling. |
| `DOCENG_RATE_LIMIT_REQUESTS` | `5` | Submission requests allowed in the configured window. |
| `DOCENG_RATE_LIMIT_WINDOW_SECONDS` | `60` | Sliding-window duration. |

File-size settings establish configuration only; file verification and enforcement
belong to the not-yet-implemented intake workflow.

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