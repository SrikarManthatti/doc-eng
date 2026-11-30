# Implemented architecture

## Runtime shape

```mermaid
flowchart LR
  Client -->|POST /v1/document-requests| API[FastAPI API]
  API --> AppIntake[DocumentRequestService]
  AppIntake --> Verify[Local filesystem verifier]
  AppIntake --> Ledger[Filesystem ledger]
  AppIntake --> Results[Filesystem results]
  AppIntake --> Audit[Append-only JSONL audit]
  AppIntake --> Queue[Directory queue]
  Queue --> Worker[Standalone sequential worker]
  Worker --> Proc[DocumentProcessingService]
  Proc --> PDF[Strict local PDF verifier]
  Proc --> Classifier[Deterministic mock classifier]
  Proc --> Registry[Versioned extraction schema registry]
  Registry --> Extractor[Deterministic mock extractor]
  Proc --> Validator[Schema validator]
  Proc --> Ledger
  Proc --> Results
  Proc --> Audit
  Client -->|GET status/result| API
```

The API and worker are separate processes but share `DOCENG_DATA_ROOT` and
`DOCENG_INPUT_ROOT`. The runtime assumes one worker. The worker does not import
FastAPI; both process composition and service boundaries use application-layer
ports.

## Component boundaries

### API (`src/doceng/api`)

- `main.py`: app construction, middleware, error mapping, and route wiring.
- `routes.py`: submission, request status/result, health, readiness, diagnostics.
- `schemas.py`: Pydantic request/response contract and validation.
- `logging.py`: JSON stderr formatting and request context.

`src/doceng/bootstrap.py` composes the API with filesystem implementations.
The API layer uses an injected `DocumentRequestService`, not direct filesystem
adapters.

### Application (`src/doceng/application`)

- `request_service.py`: domain conversion, input validation orchestration,
  deduplication, persistence order/compensation, status and result lookup.
- `processing_service.py`: queue processing, document state transitions,
  classification-driven schema selection, extraction, validation,
  request aggregation, retry, and stale-state recovery.
- `ports.py`: adapter protocols for ledger, queue, result, audit, source,
  verification, classifier, extractor, and schemas.
- `mock_classifier.py`, `mock_extractor.py`: deterministic local mock behavior.
- `extraction_registry.py`, `extraction_validation.py`: versioned field schemas
  and structural validation.
- `rate_limiter.py`: in-memory sliding-window submission policy.
- `errors.py`: application-to-HTTP error categories and status codes.

### Domain (`src/doceng/domain`)

Defines request/document types, statuses, records, extraction models, audit
events, typed processing outcomes, and allowed transitions. It does not import
FastAPI or infrastructure.

### Infrastructure (`src/doceng/infrastructure`)

- `filesystem.py`: input-root source resolution and intake verification,
  persistent ledger and result stores, queue manifests, audit JSONL writer, and
  serialization.
- `document_verification.py`: strict worker-side PDF parsing.
- `memory.py`: in-memory adapters for tests/isolated composition; the normal
  application bootstrap uses filesystem state.

### Worker (`src/doceng/worker`)

`runner.py` composes the processing service, JSON logging, heartbeat, signal
handling, polling, and startup recovery. `python -m doceng.worker` and the
`doceng-worker` script invoke the same runner.

## Filesystem state

```text
<DOCENG_DATA_ROOT>/
├── queue/
│   ├── pending/<trace-id>.json
│   ├── processing/<trace-id>.json
│   ├── completed/<trace-id>.json
│   └── dead-letter/<trace-id>.json
├── ledger/<trace-id>.json
├── results/<trace-id>.json
├── audit/<trace-id>.jsonl
├── tmp/
└── worker/heartbeat.json
```

Input PDFs are outside that tree by default, at `DOCENG_INPUT_ROOT`. Queue
admission capacity counts only pending and processing manifests. Terminal queue
entries, ledgers, results, audit files, and heartbeats are not automatically
pruned.

## Data flow and consistency

Intake validates a local reference before persistence. It writes an initial
ledger/result, audit event, and queue manifest, and attempts compensating
cleanup if a later step fails. The filesystem cannot make these multiple writes
atomic.

The worker claims by moving a pending manifest to processing, re-verifies the
document, classifies it, selects an extraction schema using the AI/mock
category, extracts deterministic values, validates the selected schema, and
persists the final result before terminal state changes. A declared type
mismatch is a finding; it does not override the classifier's schema choice.
Unclassified content is marked review-required and is not extracted.

Atomic JSON replacement and queue moves reduce partial-file states, but do not
create a transaction across queue, ledger, result, and audit. Recovery is
designed for one local worker and gives at-least-once processing semantics.

## External contract and observability

The API serves OpenAPI and Swagger at `/openapi.json` and `/docs`. The
independently checked-in contract is [../openapi/openapi.yaml](../openapi/openapi.yaml);
a test compares it with FastAPI's generated schema.

`/health` is process health. `/ready` also checks persistence/input availability
and heartbeat freshness. `/v1/diagnostics` reports queue counts, runtime limits,
failures, and recovery counts. These endpoints do not establish production
security or availability guarantees.

## Not part of this architecture

No LLM provider, remote API, OCR, object storage client, database, message
broker, microservice deployment, multi-worker coordination, authentication,
or compliance audit platform is implemented. Classification and extraction
prompt YAML files are references and are not loaded by the deterministic mock
classifier or extractor.
