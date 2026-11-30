# DocEng

DocEng is a local-first asynchronous document-processing demonstration. A
FastAPI service validates and queues local PDF references; a separate worker
verifies each file, classifies it with deterministic rules, selects a
classification-specific schema, generates synthetic extraction output, and
validates that output. Request state, results, queue manifests, and JSONL audit
events are stored under a local runtime directory.

Classification and extraction are local mocks. There is no real LLM, cloud
storage, database, broker, OCR, or external service integration. This is a
developer/assessment implementation, not a production-ready service.

## Architecture

The API and one worker are separate processes sharing a filesystem data root.
The API verifies local PDF inputs before it durably accepts a bounded queue
entry and returns `202 Accepted`. The worker then claims one request at a time,
re-verifies its files, classifies, extracts using the classified category's
versioned schema, validates the extracted fields, persists a final result, and
settles queue and ledger state. Clients poll status and retrieve results using
the caller-provided UUID `trace-id`.

The package uses explicit domain models and application ports to separate
business workflow from filesystem adapters. See
[architecture](docs/architecture.md) for component boundaries and filesystem
layout, and [design](docs/design.md) for the implemented lifecycle and
architectural intent.

## Project structure

```text
.
├── docs/                 # Intent, design, architecture, decisions, operations,
│                         # verification, and AI-assisted workflow notes
├── openapi/openapi.yaml  # Checked-in OpenAPI 3.1 contract
├── prompts/classification/
│   ├── invoice.yaml      # Classification prompt reference
│   └── payslip.yaml      # Classification prompt reference
├── prompts/extraction/
│   ├── invoice.yaml      # Invoice extraction prompt reference
│   └── payslip.yaml      # Payslip extraction prompt reference
├── scripts/verify_e2e.py # Synthetic end-to-end demo with retained runtime evidence
├── src/doceng/
│   ├── api/              # FastAPI routes, schemas, errors, logging
│   ├── application/      # Request/processing services, policies, mock pipeline
│   ├── domain/           # Lifecycle models, states, outcomes
│   ├── infrastructure/   # Filesystem stores, queue, audit, PDF verification
│   └── worker/           # Standalone worker entry point and runner
├── tests/
│   ├── unit/
│   └── integration/
├── sample-data/
│   ├── invoices/         # Synthetic invoice PDF used by the demo
│   ├── payslips/         # Synthetic payslip PDF used by the demo
│   └── fixtures/         # Other demo fixtures, including an unclassified PDF
├── pyproject.toml
└── uv.lock
```

## Requirements and installation

- Python 3.11 or newer
- [uv](https://docs.astral.sh/uv/)

From a clean checkout:

```bash
uv sync --all-groups
mkdir -p var/doceng/input
```

`uv sync --all-groups` installs the project and its development dependencies
from the lockfile. No credentials, Docker, or external services are needed.

## Configuration

Settings use the `DOCENG_` environment prefix. Pydantic Settings loads a local
`.env` file from the current working directory when present; defaults are also
listed in [.env.example](.env.example). Relative paths are relative to the
process working directory. Configure the same `DOCENG_DATA_ROOT` and
`DOCENG_INPUT_ROOT` for the API and worker.

| Variable | Default | Meaning |
| --- | --- | --- |
| `DOCENG_DATA_ROOT` | `./var/doceng` | Queue, ledger, result, audit, temp-write, and worker-heartbeat root. |
| `DOCENG_INPUT_ROOT` | `./var/doceng/input` | Root under which input references must resolve. |
| `DOCENG_MAX_DOCUMENT_SIZE_BYTES` | `1048576` | Maximum size of each PDF (1 MiB). |
| `DOCENG_MAX_REQUEST_SIZE_BYTES` | `10485760` | Maximum combined size of PDFs in a request (10 MiB). |
| `DOCENG_MAX_DOCUMENTS` | `100` | Per-request document count, configurable from 1 through 100. |
| `DOCENG_MAX_QUEUE_CAPACITY` | `100` | Pending plus claimed requests; completed and dead-letter entries do not consume active capacity. |
| `DOCENG_MAX_PROCESSING_ATTEMPTS` | `3` | Maximum total processing attempts for a request. |
| `DOCENG_PROCESSING_STALE_THRESHOLD_SECONDS` | `300.0` | Age before a claimed/incomplete request can be recovered at worker startup. |
| `DOCENG_WORKER_POLL_INTERVAL_SECONDS` | `1.0` | Worker idle poll interval. |
| `DOCENG_RATE_LIMIT_REQUESTS` | `5` | Allowed submission POSTs per rate-limit window and requestor. |
| `DOCENG_RATE_LIMIT_WINDOW_SECONDS` | `60` | Sliding-window duration in seconds. |
| `DOCENG_LOG_LEVEL` | `INFO` | `DEBUG`, `INFO`, `WARNING`, `ERROR`, or `CRITICAL`. |

For example, set overrides in the shell before starting both processes:

```bash
export DOCENG_DATA_ROOT=./var/doceng
export DOCENG_INPUT_ROOT=./var/doceng/input
export DOCENG_LOG_LEVEL=DEBUG
```

## Running the API

Place PDFs below the input root using paths relative to it, then start the API:

```bash
uv run uvicorn doceng.bootstrap:app --host 127.0.0.1 --port 8000 --reload
```

The API listens at `http://127.0.0.1:8000`. Interactive OpenAPI documentation
is at `/docs`; the generated schema is at `/openapi.json`. The checked-in
contract is [openapi/openapi.yaml](openapi/openapi.yaml).

## Running the worker

In another terminal, with the same environment and working directory:

```bash
uv run doceng-worker
```

Equivalent module command:

```bash
uv run python -m doceng.worker
```

The standalone worker runs sequentially and handles SIGINT/SIGTERM by stopping
its polling loop. It writes a heartbeat at
`$DOCENG_DATA_ROOT/worker/heartbeat.json`; `/ready` considers it running while
the heartbeat age is no more than the greater of 30 seconds or ten poll
intervals. Startup recovery reconciles stale/inconsistent filesystem state
before processing new work.

## Supported documents and processing behavior

- Storage: `local_filesystem` only. `s3` and `gcs` appear in the contract enum
  for future compatibility but are rejected as unsupported.
- File format: unencrypted, parseable PDF only. The API checks root containment,
  symlinks, regular-file status, `.pdf` extension, declared MIME/name metadata
  when supplied, and PDF signature/EOF. The worker performs strict PDF parsing
  and requires at least one page.
- Document categories: `invoice` and `payslips`.
- Classification: deterministic byte/text-marker rules for the words
  “invoice” or “payslip” (including “salary slip”). This is not semantic
  document understanding.
- Extraction fields are selected using the classifier's category, not the
  caller's declared category. A mismatch still uses the classified schema and
  marks the document `NEEDS_REVIEW`.
- The mock extractor uses labeled values when found and otherwise emits
  synthetic defaults. It does not call a model. The invoice and payslip schemas
  validate required fields, types, and simple formats only; they do not
  implement tax, payroll, or arithmetic policy.

The schemas are:

| Category | Required fields | Optional fields |
| --- | --- | --- |
| `invoice` | `invoice_number` (non-empty), `invoice_date` (ISO date), `total_amount` (decimal string), `currency` (three uppercase letters) | `supplier_reference` (non-empty) |
| `payslips` | `employee_name` (non-empty), `pay_period` (`YYYY-MM`), `gross_pay` and `net_pay` (decimal strings), `currency` (three uppercase letters) | `department` (non-empty) |

## Submitting, polling, and retrieving

Every submission requires:

- `trace-id`: a UUID unique among retained requests; it is used as the request
  identity in status, result, queue, ledger, and audit records.
- `requestor-id`: a non-empty identifier used as the in-memory rate-limit key.
  It is not authentication.

The JSON envelope has a non-empty `documents` array and optional
`additional_info` object. Each document has a unique `document_id`, `storage_info`
with `storage_type` and an input-root-relative `path`, and a `document_type`
(`invoice` or `payslips`). `file_name` and `content_type` are optional hints.
Avoid putting sensitive values in `additional_info`.

The API and worker must both be running, and the PDF must already be present
under the input root. Example (assuming `./var/doceng/input/invoices/demo.pdf`
exists):

```bash
TRACE_ID="$(python -c 'import uuid; print(uuid.uuid4())')"
curl -sS -X POST http://127.0.0.1:8000/v1/document-requests \
  -H "Content-Type: application/json" \
  -H "trace-id: $TRACE_ID" \
  -H "requestor-id: local-demo" \
  -d '{
    "documents": [{
      "document_id": "invoice-demo",
      "storage_info": {
        "storage_type": "local_filesystem",
        "path": "invoices/demo.pdf",
        "content_type": "application/pdf"
      },
      "document_type": "invoice"
    }],
    "additional_info": {"source": "local-demo"}
  }'
```

On successful intake, the response is `202` with status and result URLs. Poll
the status URL (or its alias without `/status`) until request status becomes
`COMPLETED` or `FAILED`:

```bash
curl -sS "http://127.0.0.1:8000/v1/document-requests/$TRACE_ID/status"
```

Retrieve the result after processing:

```bash
curl -sS "http://127.0.0.1:8000/v1/document-requests/$TRACE_ID/result"
```

The result echoes submitted documents and adds `extracted_info` and document
`errors`, plus request-level `errors`. Before worker completion it is an
initial, usually empty result. Request-level `COMPLETED` can include documents
in `NEEDS_REVIEW`; review/business findings are not technical worker failures.

## Errors, rate limits, and capacity

Errors use a structured `error` object containing `code`, `category`,
`message`, and `retryable`; request-validation responses can also contain
`issues`. Typical HTTP outcomes:

| HTTP | Meaning |
| --- | --- |
| `202` | Valid request persisted and queued. |
| `404` | Unknown trace ID for status/result lookup. |
| `409` | Trace ID already exists; existing records are not overwritten. |
| `422` | Invalid envelope/reference, unsupported storage/format, failed document verification, document count, or configured size limit. |
| `429` | Submission rate limit exceeded; includes `Retry-After` and rate-limit headers. |
| `503` | Active queue capacity exhausted or durable intake persistence unavailable. |

Submissions are limited by an in-memory sliding window, default 5 per 60 seconds
per `requestor-id`. `RateLimit-Limit`, `RateLimit-Remaining`, and
`RateLimit-Reset` are returned for evaluated submissions. Limited requests also
include `Retry-After`. State is process-local and resets on API restart; do not
use this as a distributed limit.

Queue capacity defaults to 100 and counts pending plus processing/claimed
manifests. Completed and dead-letter items remain on disk but do not count
toward active capacity. `GET /v1/diagnostics` reports queue counts, capacity,
heartbeat status, failures, recovery event count, limits, and safe runtime
configuration.

## Retry, recovery, logging, and audit

The worker retries only explicitly recoverable technical errors: `TimeoutError`,
`RecoverableProcessingError`, and `OSError` with `EAGAIN`, `EINTR`, or
`ETIMEDOUT`. The default maximum is three total attempts. Unsupported inputs,
verification failures, business findings, and other/unknown errors are not
retried. Exhausted or terminal technical failures mark the request failed and
move the queue entry to `dead-letter`.

On startup the worker reconciles stale processing manifests, incomplete or
orphaned ledger entries, final results, and queue/ledger inconsistencies using
the configured stale threshold. Fresh claims are not reclaimed. The filesystem
does not provide a multi-file transaction or distributed exactly-once
execution: processing is at-least-once, and crash recovery may produce duplicate
audit execution events. Final results are protected from replacement.

API and worker operational logs are JSON on stderr, with timestamps, component,
event/stage, and trace/document correlation where available. Application logs
are distinct from the per-request append-only JSONL audit file at
`$DOCENG_DATA_ROOT/audit/<trace-id>.jsonl`. Audit events include intake and
verification evidence, classification and extraction mock request/response
payloads, selected category/schema, validation, token estimates, outcomes, and
recovery/retry events. Token counts are estimates, not provider usage. Audit
files are append-only by application convention, not tamper-proof or a
compliance-grade record. Use synthetic data; audit payloads may contain
document-derived values.

Operational endpoints:

- `GET /health`: API process responds.
- `GET /ready`: checks filesystem queue, writable persistence root, readable
  input root, and fresh worker heartbeat; returns `503` when not ready.
- `GET /v1/diagnostics`: safe queue, worker, failure/recovery, rate-limit, and
  runtime-limit summary.

## Repeatable synthetic demo

After installation, run:

```bash
uv run python scripts/verify_e2e.py
```

The script uses the checked-in synthetic PDFs under `sample-data/`, submits a
three-document request through the FastAPI ASGI app, confirms initial queued
status, processes it with the worker service, polls final status, retrieves
results, and prints audit evidence and the paths of the retained runtime files.
The invoice completes; the payslip is deliberately declared as an invoice to
demonstrate that classification selects the payslip extraction schema and
returns `NEEDS_REVIEW`; a third unclassified PDF also returns `NEEDS_REVIEW`.
Each run uses a new trace ID and keeps its ledger, result, completed queue entry,
and audit log under `var/doceng/`. Runtime state is ignored by Git. This is an
in-process integration demonstration, not a live two-process deployment test.

## Testing and verification

Run the test suite and configured static checks:

```bash
uv run pytest -q
uv run ruff check .
uv run ruff format --check .
uv run mypy
uv run lint-imports
```

Run the repeatable demonstration with the command above. For verification
commands, known gaps, and actual local-versus-CI status, see
[docs/verify.md](docs/verify.md). For startup, runtime directories, and
troubleshooting, see [docs/operate.md](docs/operate.md).

## Limitations and future improvements

- Local filesystem persistence and a directory queue; one sequential worker
  only, with no distributed coordination or horizontal scaling.
- No production authentication, authorization, tenant isolation, quotas, or
  compliance controls.
- No cloud/object storage adapters despite S3/GCS contract enum values.
- No real LLM, OCR, remote API, or semantic classification. Mock rules inspect
  PDF bytes and handle only simple synthetic markers.
- Small demonstration schemas; validation is structural and is not business
  policy.
- Local files may be lost, altered, or become inaccessible; audit is not
  tamper-proof. Cross-file persistence is not transactional.
- API/worker settings and filesystem state must be coordinated manually.

Potential future work, not implemented: managed database/queue/storage, robust
multi-worker idempotency, OCR and real model-provider adapters behind the
existing ports, business-rule validation, authentication/authorization,
retention/redaction/encryption controls, and deployment/monitoring automation.
None of these capabilities should be inferred from this demonstration.
