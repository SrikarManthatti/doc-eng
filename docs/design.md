# DocEng — Local-First Asynchronous Document Processing

## Architecture, decisions, API contract and implementation plan

**Purpose:** A locally runnable vertical slice that accepts asynchronous requests containing one or more document references, verifies and classifies documents, simulates LLM extraction without invoking a real LLM, validates extracted data, and exposes polling APIs. State is filesystem-backed and traceable by a caller-provided UUID `trace_id`.

**Architecture:** Modular monolith with a FastAPI intake/status API, a separate worker, filesystem queue/ledger/results/audit, and explicit ports/adapters. No database, message broker, cloud storage integration, real LLM, external API or UI is required for the local exercise.

**Implemented boundary:** The API validates and verifies local PDF references, persists ledger/result/audit state and a bounded filesystem queue, then returns typed acceptance. A standalone single-consumer worker re-verifies, deterministically classifies, routes to a versioned mock extraction schema, validates the assembled result, and reconciles stale filesystem work on restart.

## 1. Executive recommendation

Implement a request lifecycle with the following steps:

1. Client submits a UUID in the `trace-id` header, a `requestor-id` header, a `documents` array, and optional `additional_info`.
2. Intake validates the OpenAPI/Pydantic contract, unique trace ID, document storage metadata, supported document types, and size policy.
3. API resolves each source safely under the configured local input root, checks existence, regular-file status, extension, MIME/content consistency, file integrity/parseability, and per-file and aggregate size thresholds.
4. API stages the initial ledger/result and audit event, then enqueues a manifest; it compensates persisted state if a later intake write fails and returns `202 Accepted` only after durable local writes succeed. The filesystem does not provide a multi-file transaction.
5. Worker claims the job, verifies document contents, and classifies each document using the deterministic mock classification service. Extraction routing uses only verified context and the classifier category; the declared type remains a hint and mismatch finding.
6. The category registry selects a versioned schema. A deterministic mock extractor produces synthetic typed fields, and the validator checks required fields, types and formats. It does not apply undocumented business rules.
7. Unclassified or unsupported categories stop before extraction. Schema findings and declared-type mismatches become per-document `NEEDS_REVIEW` decisions; request processing completes with business outcomes. Recoverable technical failures use bounded retries; other technical failures are terminal. Final results are saved before terminal ledger and queue state.
8. Client polls status and retrieves results by `trace_id`.

This design is asynchronous, but not stateless. Filesystem state is shared by the API and worker and is deliberately the local persistence mechanism.

## 2. Architecture and flow

```mermaid
flowchart TD
  C[Client] -->|POST /v1/document-requests| A[FastAPI intake]
  A --> V[Request and trace_id validation]
  V --> D[Document source verification]
  D -->|valid| P[Persist ledger, audit, queue]
  P --> Q[Filesystem pending queue]
  Q --> W[Worker claims job]
  W --> CL[Classify document - mock]
  CL --> FS[Select fields/schema]
  FS --> EX[Mock extraction - no real LLM]
  EX --> VAL[Validate and apply business policy]
  VAL --> R[Result store]
  VAL --> L[Ledger update]
  CL -. prompts, simulated response, token estimates .-> AU[Append-only audit]
  EX -. prompts, simulated response, token estimates .-> AU
  A -. request and intake events .-> AU
  C -->|GET status/result by trace_id| A
```

API and worker run as separate processes and share the configured data root. Use one worker for this exercise. Avoid FastAPI BackgroundTasks for the processing lifecycle.

### Pipeline per document

1. **Resolve source:** use a storage adapter selected by `storage_info.storage_type`; local filesystem is planned for implementation.
2. **Identify content:** derive actual MIME/content and extension; do not trust caller-supplied metadata alone. Validate extension/MIME agreement and file signature where applicable.
3. **Verify document:** ensure the file exists, is readable, is a regular file, is not path traversal or symlink escape, and can be parsed/opened by the relevant verifier. Reject unsupported, corrupt or encrypted documents according to policy.
4. **Size controls:** the verification component enforces configured limits of 1 MiB per document and 10 MiB total before processing. The API does not inspect files or infer actual file sizes from references.
5. **Classify:** mock classifier returns a normalized document category and confidence/metadata. Classification is distinct from caller-provided `document_type`; caller type is a hint/declared type and may be checked against classification. A mismatch is a finding or failure according to configurable policy. For the demo, classification is deterministic.
6. **Choose extraction fields:** use a registry mapping classified type to schema and required/optional field set.
7. **Mock extraction:** deterministic local response generation based on synthetic fixture/content rules; no network call. The audit record represents the hypothetical LLM invocation.
8. **Validate and decide:** validate schema, normalization and business rules. Findings can lead to `NEEDS_REVIEW` without technical failure.
9. **Persist:** write document results and request-level aggregation, then update ledger and audit.

### Why API and worker are separate

A separate worker process survives independent API restarts and makes queue ownership, recovery and processing lifecycle explicit. It is not a distributed worker system; scaling to multiple workers requires stronger coordination.

## 3. Repository scaffold

```text
doceng/
├── pyproject.toml
├── uv.lock
├── README.md
├── .gitignore
├── .env.example
├── docs/
│   ├── intent.md
│   ├── design.md                 # this design document
│   ├── architecture.md
│   ├── agentic-workflow.md
│   ├── verify.md
│   ├── operate.md
│   ├── decisions.md
│   └── openapi.yaml
├── scripts/
│   ├── setup-local.sh
│   └── verify.sh
├── sample-data/
│   └── synthetic/
├── var/doceng/                  # runtime only; ignored by Git
│   ├── input/
│   ├── queue/{pending,processing,completed,dead-letter}/
│   ├── ledger/
│   ├── results/
│   ├── audit/
│   └── tmp/
├── src/doceng/
│   ├── __init__.py
│   ├── config.py
│   ├── bootstrap.py
│   ├── domain/
│   │   ├── models.py
│   │   ├── enums.py
│   │   ├── errors.py
│   │   └── document_types/
│   │       ├── registry.py
│   │       └── invoice.py
│   ├── application/
│   │   ├── ports/
│   │   │   ├── job_repository.py
│   │   │   ├── job_queue.py
│   │   │   ├── result_store.py
│   │   │   ├── audit_writer.py
│   │   │   ├── document_source.py
│   │   │   ├── document_verifier.py
│   │   │   ├── classifier.py
│   │   │   └── mock_extractor.py
│   │   └── use_cases/
│   │       ├── submit_request.py
│   │       ├── get_status.py
│   │       ├── get_result.py
│   │       └── process_request.py
│   ├── infrastructure/
│   │   ├── filesystem/
│   │   │   ├── ledger_repository.py
│   │   │   ├── directory_queue.py
│   │   │   ├── result_store.py
│   │   │   ├── jsonl_audit_writer.py
│   │   │   └── local_document_source.py
│   │   ├── verification/
│   │   │   └── file_verifier.py
│   │   └── mocks/
│   │       ├── mock_classifier.py
│   │       └── mock_llm_extractor.py
│   ├── api/
│   │   ├── main.py
│   │   ├── routes.py
│   │   ├── schemas.py
│   │   └── middleware.py           # trace_id log context
│   └── worker/
│       └── runner.py
└── tests/
    ├── unit/
    ├── api/
    └── worker/
```

Keep scope proportional; not every suggested file needs a class. Runtime data is not committed; synthetic fixtures are.

## 4. API contract (OpenAPI)

The authoritative contract is `openapi/openapi.yaml`. FastAPI should expose the same contract through generated Swagger UI and OpenAPI endpoints; keep the checked-in contract synchronized with implementation.

### Submit request

`POST /v1/document-requests`

Required headers:

```text
trace-id: 7d3dfcc0-ec61-4bda-a31b-77b711cd8122
requestor-id: local-demo
```

```json
{
  "documents": [
    {
      "document_id": "invoice-001",
      "storage_info": {
        "storage_type": "local_filesystem",
        "path": "invoices/invoice-001.pdf",
        "file_name": "invoice-001.pdf",
        "content_type": "application/pdf"
      },
      "document_type": "invoice"
    }
  ],
  "additional_info": {
    "source_system": "local-demo",
    "external_reference": "CASE-12345"
  }
}
```

- `trace-id`: required UUID header, unique across accepted requests. Reusing a trace ID returns `409 TRACE_ID_ALREADY_EXISTS`; it does not overwrite or silently requeue a prior request. This provides request identity/duplicate protection, not exactly-once execution.
- `requestor-id`: required header identifying the originator for rate limiting; it is not an authentication credential.
- `documents`: one or more documents; each has a `document_id` unique within the request, `storage_info`, and a required `document_type` (`payslips` or `invoice`). Duplicate document IDs are rejected as request validation errors.
- `storage_info.storage_type`: enum includes `local_filesystem`, `s3`, and `gcs`. Only local filesystem is implemented; S3/GCS are contract values only and return a clear unsupported-source validation error.
- `storage_info.path`: local path relative to the configured input root. Future storage kinds can use object key/URI formats without changing the envelope. `file_name` and `content_type` are optional metadata.
- `additional_info`: optional JSON object for client/business context; avoid sensitive information unless needed.
- File checks and size thresholds apply per document and across the request in the verification component. Intake verifies local PDF files before accepting them and rejects malformed references and unsupported storage types.
- The default in-memory submission limit is five requests per 60 seconds per `requestor-id`; both values are configurable. The limiter is process-local and returns `429` with rate-limit headers and `Retry-After`.

Response `202` includes `trace_id`, `status`, `status_url`, `result_url`. The client-supplied trace ID is the identifier throughout; do not generate a separate request UUID.
The API returns `202` only after verification and successful filesystem persistence. Duplicate trace IDs return `409`; capacity includes pending and processing manifests. The queue claim and recovery behavior target one worker; multi-worker exactly-once processing is not provided. The worker completes deterministic classification, schema-driven mock extraction, validation, and result aggregation.

### Status and result endpoints

- `GET /v1/document-requests/{trace_id}/status`
- `GET /v1/document-requests/{trace_id}` (status alias)
- `GET /v1/document-requests/{trace_id}/result`

Status represents request-level state and per-document state. Result echoes the request envelope, with `extracted_info` and document-level `errors` added to each document, plus request-level `errors`. Result aggregates each document's classification, extraction, validation findings and outcomes. Status/result responses must not expose local absolute paths.

### Error contract

Stable envelope: `error.code`, `error.category`, `error.message`, `error.retryable`, and `trace_id` where trace context is known. Intake validation errors use 4xx. Duplicate trace ID uses 409. Storage/persistence unavailability uses 5xx. Do not leak paths, stack traces or secrets.

## 5. Request state and document state

Request-level statuses: `RECEIVED`, `QUEUED`, `PROCESSING`, `COMPLETED`, `FAILED`. Document-level statuses may include `PENDING`, `VERIFYING`, `CLASSIFYING`, `EXTRACTING`, `COMPLETED`, `FAILED`, `NEEDS_REVIEW` (the latter is a business outcome/findings marker; avoid conflating it with infrastructure failure).

Request state machine:

```text
RECEIVED -> QUEUED -> PROCESSING -> COMPLETED
                               \-> FAILED
```

A request can complete technically while one or more documents have business findings or require review. Define request aggregation explicitly: completed processing with findings is `COMPLETED`; per-document decision is `NEEDS_REVIEW`. Technical failures use `FAILED`.

## 6. Ledger, result and audit

### Ledger — operational source of truth

Ledger tracks request lifecycle and current state, including:

- `trace_id`, timestamps, status, attempt count
- `additional_info` (subject to minimization)
- document IDs, source metadata (prefer sanitized/reference metadata), current stage, classification summary, state and error summary
- result reference/locations internal to the service

The ledger is not the detailed evidence trail and does not need to retain complete prompts/responses.

### Result store

A result JSON per trace ID contains request-level outcome and per-document result records: document ID, declared and classified type, extracted fields, validation findings, decision, timestamps, and safe errors. Monetary values are decimal strings. The initial result record is marked non-final; the worker's final result is persisted before request terminal state.

### Audit — evidence of what happened

Append-only JSONL per trace ID, with events including intake, source verification, size checks, classification, field selection, mock extraction, validation, state transitions, retry/failure and completion. Each audit event should include:

- `trace_id`, timestamp, event name, document ID (when applicable), stage and attempt
- prompt template/version and the rendered prompt or safe prompt representation
- mock request/invocation parameters and simulated response payload
- token counts/estimates (input/output/total), clearly marked estimates, not provider-reported usage
- classifier output, selected fields/schema, validation findings
- durations, outcome, stable error codes

**Audit privacy boundary:** Prompts and responses may contain document-derived or personal data. This demo uses synthetic documents and may store prompt/response payloads in audit to demonstrate evidence. In a real system, use explicit redaction, access controls, encryption, retention and policy review; never log secrets or unrestricted raw documents. Audit files are append-only by application convention, not tamper-proof.

## 7. Traceability and structured logging

- Validate `trace_id` as UUID at intake. The trace ID must be unique for the lifetime of retained records.
- Include `trace_id` in every structured log event from API intake through worker completion, including failures and retries. Include document ID when relevant.
- Propagate it in queue manifests, ledger, audit events and results.
- Configure logging context (middleware for API and context binding in worker). Avoid logging document contents, full absolute paths, credentials or sensitive `additional_info`.
- If request validation fails before a valid trace ID is parsed, log a generated internal correlation value only for that rejection; it is not accepted as the caller trace ID.

## 8. Filesystem layout and reliability

Use configurable root such as `./var/doceng`:

```text
var/doceng/
├── input/
├── queue/{pending,processing,completed,dead-letter}/
├── ledger/<trace_id>.json
├── results/<trace_id>.json
├── audit/<trace_id>.jsonl
└── tmp/
```

- Atomic JSON writes: temporary file, flush/close, atomic replace on same filesystem.
- Claim: atomic move pending manifest to processing.
- Audit: append event; audit write failure must be visible and must not be represented as successful audit persistence.
- Recovery: reconcile orphaned ledger entries, stale processing manifests and final results before considering request terminal. A configurable stale threshold prevents active claims from being reclaimed.
- Retries: bounded, configurable retries for explicitly recoverable technical failures only. The worker retries timeouts, `RecoverableProcessingError`, and OS errors with `EAGAIN`, `EINTR`, or `ETIMEDOUT`; unknown exceptions, verification failures, unsupported inputs and business findings are not retried.
- Duplicate execution: use trace ID as stable job identity and avoid overwriting terminal results. No distributed exactly-once guarantee.

## 9. Ports and extensibility

Core ports: `JobRepository`, `JobQueue`, `ResultStore`, `AuditWriter`, `DocumentSource`, `DocumentVerifier`, `DocumentClassifier`, `MockExtractor`, and document-type registry.

- `DocumentSource` interface is storage-kind aware. Implement local filesystem adapter; define S3/GCS adapter shapes but do not implement credentials, clients or network connections.
- `DocumentVerifier` performs safe path containment, file existence, extension/MIME/signature checks, parser validation and size limits.
- `DocumentClassifier` returns normalized classification. The demo adapter is mock/deterministic.
- `MockExtractor` accepts the classifier category, selected schema/fields and verified document context, then returns deterministic synthetic data. It emits explicitly mock prompt/invocation/response, estimated token counts and duration to the audit interface. No real model client or external connection is allowed.
- The document registry maps the classifier category to a versioned extraction schema. Validation findings are limited to that schema's required fields, types and formats; no implicit arithmetic or policy rules are applied.

## 10. Security and privacy considerations

- Only relative local paths under a configured input root; resolve and verify containment and reject symlink escape.
- Do not let callers control ledger, audit, queue or result paths.
- Require regular files, safe parser handling, extension/MIME/content checks and configurable per-file/aggregate limits.
- Do not implement remote storage access in this exercise. S3/GCS contract enums are future-facing only.
- Mock LLM means no document content leaves the process. Clearly label simulated prompts/responses and token counts in audit.
- Avoid sensitive logging. Use synthetic fixtures. Audit content needs stricter protection than ordinary operational logs.
- No authentication, authorization or multi-tenant isolation is included; state this limitation.

## 11. Local setup and operation

Prerequisites: Python 3.11+, `uv`, no Docker or cloud credentials.

```bash
uv sync --all-groups
uv run uvicorn doceng.bootstrap:app --reload
```

The OpenAPI contract and Swagger UI are available from FastAPI. Start `uv run doceng-worker` in a separate process using the same `DOCENG_DATA_ROOT` and `DOCENG_INPUT_ROOT`. The worker finishes an in-progress request on graceful shutdown and reconciles stale claimed manifests on restart using `DOCENG_PROCESSING_STALE_THRESHOLD_SECONDS`. Mock extraction and schema validation are implemented without external calls.

## 12. Testing and verification

Unit tests: trace UUID/uniqueness, request schema, path containment/symlink rejection, per-document and aggregate size thresholds, MIME/extension/signature mismatch, parser failures, classifier/extraction registries, classification-driven field selection, mock output determinism, schema validation, token estimate recording, audit events and atomic writes, state transition rules, bounded retries and stale recovery.

API integration: valid multi-document request accepted; invalid UUID; duplicate trace ID; malformed request; missing file; unsupported S3/GCS source; path traversal; per-file/aggregate oversize; status/result lifecycle; unknown trace ID.

Worker integration: verification/classification/extraction sequence; classification-driven fields; mock prompt/response audit and token estimates; no network invocation; single- and multi-document result/ledger/audit consistency; business findings vs technical failure; retry exhaustion and dead-letter; stale/orphan reconciliation and final-result recovery.

CI checks: Ruff format/lint, type checks, pytest, coverage target, package/build check, dependency and secret scans as time permits. Synthetic fixtures only.

## 13. Three-hour implementation plan

| Time | Work | Deliverable |
|---|---|---|
| 0–15 min | Confirm scope, contract, workflow, states and limits | Design + OpenAPI |
| 15–35 min | Scaffold, config, models, ports, docs | Runnable skeleton |
| 35–60 min | Ledger, queue, result and audit adapters | Persistence tested |
| 60–80 min | API, trace_id enforcement, multi-document intake and validation | Intake/status/result |
| 80–110 min | Worker, verifier, classifier mock and routing | End-to-end workflow |
| 110–130 min | Mock extraction, prompt/response audit, token estimates | Deterministic results |
| 130–150 min | Failure paths, limits, retries and recovery | Guarded failures |
| 150–170 min | Unit/integration tests and verify script | Repeatable checks |
| 170–180 min | README/docs, evidence, incremental commits | Demo-ready slice |

If behind schedule, reduce document types and advanced recovery—not the trace contract, verification, happy path or basic tests.

## 14. AI-assisted engineering workflow

Use one primary coding agent as implementer and retain architectural ownership/review. Decompose work into scaffold, models/ports, persistence, contract/API, verification/classification, mock extraction/audit, tests and adversarial review. Representative steering prompts and review notes are captured in `agentic-workflow.md`.

Review each diff, run focused tests then full verification, inspect OpenAPI and curl the workflow, verify no real LLM/network integration, and commit coherent increments. Never accept claims of tests passing without executing them.

## 15. Decisions and trade-offs

| Decision | Choice | Rationale |
|---|---|---|
| API lifecycle | Async API + worker | Intake is decoupled from processing |
| Request identity | Client UUID `trace_id` | End-to-end correlation and duplicate protection |
| Storage | Local filesystem adapters | Self-contained exercise |
| Queue | Directory queue | No broker dependency |
| Classification | Mock stage before extraction | Demonstrates routing and schema selection |
| LLM | Deterministic mock | No real model call; audit evidence is demonstrable |
| Audit | Append-only JSONL with prompt/response/token estimates | Evidence of processing; distinct from state ledger |
| API contract | OpenAPI 3.1 | Explicit, extensible storage metadata and multi-doc envelope |
| Deployment | Modular monolith, API + worker | Separation without microservice overhead |

## 16. Limitations and future production shape

Limitations: local state not shared across machines; single worker; no multi-replica safety; disk loss risk; no transactional database; audit not tamper-proof; no real LLM or storage integrations; synthetic invoice/payslip schemas are demonstration schemas, not a production tax/payroll policy; no authentication or tenant isolation; client-side trace UUID reuse returns conflict; a path on caller's machine is not accessible unless shared/mounted; mock token counts are estimates.

Future replacements behind ports: local source → GCS/S3 adapters; directory queue → Pub/Sub or other broker; ledger → database; results → object store/database; audit → protected audit platform; mock classification/extraction → model service with explicit controls. Production requires idempotent consumers, consistency strategy, authn/authz, data retention, redaction, encryption, monitoring, replay and concurrency controls.

## 17. Definition of done

- [ ] Clean local setup without external credentials.
- [ ] OpenAPI contract checked in and served by API.
- [ ] Requests require unique UUID `trace_id`; duplicate returns conflict.
- [ ] Every accepted request is traceable through logs, queue, ledger, audit and results.
- [ ] Multi-document intake and `additional_info` supported.
- [ ] Storage metadata includes local filesystem, S3 and GCS contract values; only local filesystem implemented.
- [ ] Document verification includes actual content/MIME, extension, parse/integrity and path checks.
- [ ] Per-document and aggregate request size thresholds enforced.
- [x] Classification occurs before extraction and controls field/schema selection.
- [ ] Mock classification/extraction; no real LLM/network call.
- [ ] Audit captures prompt, simulated response, token estimates and workflow evidence.
- [ ] Ledger reflects current operational state and remains distinct from audit.
- [ ] Worker writes result before ledger terminal completion.
- [x] Business findings distinct from technical failures.
- [ ] Tests cover happy path and meaningful failure paths.
- [ ] Verification command, README and supporting docs included.

**Final recommendation:** deliver a filesystem-backed, async modular monolith with explicit OpenAPI, UUID trace identity, source verification, classification-first routing and mock extraction. Preserve clean ports so future infrastructure changes remain adapters rather than a rewrite.
