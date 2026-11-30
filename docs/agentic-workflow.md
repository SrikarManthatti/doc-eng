# Agentic workflow log

This log records how AI-assisted work was directed and reviewed in this repository. Add a concise entry for each meaningful task or independently reviewable work item; it is a decision and provenance record, not a transcript or a copy of the complete generated output.

For recurring work, preserve the headings in the template below. Summarize prompts and instructions rather than pasting long conversations. Quote exact wording only when it is important to reproduce a decision. Record tools and validation that were actually used, and distinguish completed checks from checks that were not run.

## Entry template

### YYYY-MM-DD — Short task title

- **Ask:** What was requested and what outcome was needed?
- **Output:** What was delivered, including important behavior or decisions?
- **Agent and tools:** Which agent/tooling was used (and any delegated work)? Note when work was handled directly.
- **Decomposition:** What steps or work units were used? Include dependencies or parallel work only when relevant.
- **Representative steering:** Summarize the key prompt(s), constraints, and project instructions that shaped the work. Label paraphrases as paraphrases.
- **Interventions and decisions:** Where did a person or agent narrow scope, correct direction, resolve ambiguity, or make a design choice? Write “None” if there were none.
- **Review and verification:** How was the output inspected? List commands/checks and their outcomes; do not claim unrun checks passed.
- **Changes:** List changed paths and a brief description of each.

## Entries

### 2026-11-29 — Finalize documentation and local handover

- **Ask:** Reconcile all developer-facing documentation with `design.md`, the
  implemented API/worker, tests, and prior workflow records; provide accurate
  operation and verification guidance plus a repeatable synthetic demonstration.
- **Output:** Rewrote README, intent, design, architecture, decisions, operation,
  and verification guidance around the current filesystem-backed API/worker,
  updated scope/deviations, and expanded the in-process demo to cover a successful
  invoice, a classifier-routed payslip declared as the wrong type, an unclassified
  review outcome, status polling, result retrieval, and audit evidence.
- **Agent and tools:** Copilot SDK in VS Code; handled directly without
  delegation. Read implementation, tests, design, docs, and prior workflow log;
  used workspace views/search, `uv`, pytest, Ruff, mypy, import-linter, and Git
  diff checks.
- **Decomposition:** Reconciled actual API/configuration and worker behavior;
  corrected two implementation/documentation mismatches; updated handover docs
  and the synthetic demo; ran setup, tests, checks, and demo; recorded exact
  results and limitations.
- **Representative steering:** User instruction (summarized): document only
  implemented behavior; preserve design intent; describe setup, API/worker,
  formats, limits, retries/recovery, audit, testing, and known gaps; do not claim
  production readiness, real LLM integration, cloud storage, or unrun test/CI
  results; run setup and demo where possible.
- **Interventions and decisions:** The API intake verifier previously accepted
  image formats that the PDF-only worker could not process; intake now rejects
  non-PDF formats. `DOCENG_MAX_DOCUMENTS` was exposed in settings/diagnostics
  but its lower configured value was not enforced; the request service now
  enforces it and settings constrain its maximum to the schema's 100-document
  ceiling. Three previously ignored/empty handover docs are now tracked by
  removing their `.gitignore` exclusions. The demo remains in-process and is
  explicitly not represented as a live multi-process smoke test.
- **Review and verification:** `uv sync --all-groups` and `mkdir -p
  var/doceng/input` passed. `uv run pytest -q` passed (55 tests);
  `uv run ruff check .`, `uv run ruff format --check .`, `uv run mypy`
  (31 source files), `uv run lint-imports` (3 contracts), the synthetic
  `uv run python scripts/verify_e2e.py`, and `git diff --check` passed. The
  demo confirmed `QUEUED` to `COMPLETED`, one completed invoice, two
  `NEEDS_REVIEW` documents, classifier-driven payslip fields, and five mock
  classification/extraction audit events. No CI workflow/run or live separate
  API/worker process test was performed.
- **Changes:**
  - `README.md`, `docs/intent.md`, `docs/design.md`, `docs/architecture.md`,
    `docs/decisions.md`, `docs/operate.md`, `docs/verify.md` — current system
    description, operational/verification handover, scope, limitations, and
    decisions.
  - `scripts/verify_e2e.py` — synthetic multi-document classification,
    extraction, review, polling, result, and audit demonstration.
  - `src/doceng/application/request_service.py`, `bootstrap.py`, `config.py`,
    `src/doceng/infrastructure/filesystem.py` — enforce configured count limit
    and PDF-only intake.
  - `tests/integration/test_api_contract.py`, `tests/unit/test_filesystem.py` —
    configurable count-limit and updated unsupported-format behavior tests.
  - `.gitignore` — stop excluding requested handover documentation.

### 2026-11-29 — Implement observability and end-to-end verification

- **Ask:** Add structured application logging, health/readiness and safe operational diagnostics, then extend the automated verification suite and repeatable local demonstration for the full document lifecycle.
- **Output:** Added JSON application-log metadata with trace/document correlation, API/worker heartbeat readiness state, safe queue/failure/recovery/rate-limit/runtime diagnostics, contract endpoints, a synthetic in-process E2E demo, health/diagnostics/logging tests, and synchronized README/OpenAPI documentation.
- **Agent and tools:** Copilot SDK in VS Code; handled directly without delegation. Read the workflow log and design/OpenAPI/implementation/tests before editing, then used Ruff, pytest, FastAPI OpenAPI generation, mypy, import-linter, and the repeatable verification script.
- **Decomposition:** Unified JSON log fields; added worker heartbeat and readiness; exposed diagnostics through existing application ports; extended API schemas/routes/OpenAPI; added health/logging tests and a temporary-runtime demo; updated documentation and this log.
- **Representative steering:** User instruction (summarized): keep logs operational and distinct from audit, correlate trace/document stages, provide basic and worker-aware readiness, expose only safe diagnostics, exercise the existing lifecycle with clean synthetic fixtures, run all checks, and document actual results without claims for unrun checks.
- **Interventions and decisions:** `/health` reports process availability and `/ready` additionally requires persistence/input availability and a fresh worker heartbeat. `/v1/diagnostics` deliberately omits filesystem paths and document/extracted values. The worker heartbeat is an operational filesystem record, not an audit event.
- **Review and verification:** Executed and passed `uv run pytest -q` (54 tests), `uv run ruff check .`, `uv run ruff format --check .`, `uv run mypy` (31 source files), `uv run lint-imports` (3 contracts), `uv run python scripts/verify_e2e.py`, and `git diff --check`. The OpenAPI equality test passed in the pytest suite.
- **Changes:**
  - `src/doceng/api/logging.py`, `routes.py`, `schemas.py`, `main.py` — structured metadata and operational endpoints.
  - `src/doceng/application/request_service.py`, `processing_service.py` — application lifecycle logging and heartbeat integration.
  - `src/doceng/worker/runner.py` — local worker heartbeat.
  - `src/doceng/infrastructure/filesystem.py` — correlated verification and queue operational logs.
  - `scripts/verify_e2e.py`, `tests/integration/test_api_contract.py`, `openapi/openapi.yaml`, `README.md` — repeatable demo, verification coverage, and contract/docs.

### 2026-11-29 — Implement mock extraction and filesystem reconciliation

- **Ask:** Complete classification-dependent mock extraction, schema validation/result assembly, bounded retry, worker restart recovery, reconciliation, tests, and current documentation without external calls or infrastructure.
- **Output:** Added versioned invoice/payslip schemas, deterministic synthetic extraction, schema-only validation, detailed per-document findings and request aggregation, append-only extraction/validation audit evidence, bounded explicitly recoverable retries, stale-processing reconciliation, orphan ledger/queue handling, and final-result recovery/protection.
- **Agent and tools:** Copilot SDK in VS Code; handled directly without delegation. Read this workflow log first, then `docs/design.md`, README, domain models/states, ports, classifier, worker, filesystem queue/ledger/result/audit adapters, API contract, and existing tests. Used Pylance signature compatibility and diagnostics.
- **Decomposition:** Implemented schemas/extractor/validator in the application layer; extended typed domain and persistence state; wired the worker; added bounded retry and stale startup recovery; covered unit/integration behavior; synchronized README, design, environment example, and this log.
- **Representative steering:** User instruction (summarized): route only from verified context and classifier output; block after verification/classification failures; use synthetic mocks only; validate schemas without inventing undocumented business rules; distinguish review/business/technical outcomes; bound retries and reconcile local state; preserve single-consumer and at-least-once limitations; update README and this log.
- **Interventions and decisions:** The design defines no concrete field sets or additional business rules, so the invoice/payslip schemas are documented synthetic demonstration schemas. Validation checks required fields, types and formats only. Declared/classified mismatch remains review-required but extraction uses the classifier category. Retries are limited to timeouts, `RecoverableProcessingError`, and transient OS error codes; other technical failures are terminal. Recovery uses queue-manifest modification time and the configured stale threshold; final results are immutable once persisted.
- **Review and verification:** `uv run pytest -q` passed (52 tests); Ruff lint/format, strict mypy, import-linter (3 contracts), `uv lock --check`, `uv build`, and `git diff --check` passed. Pylance confirmed both `DocumentProcessingService` constructor call sites remain compatible and reported no errors; its workspace diagnostics retain two unrelated warnings in existing filesystem context-manager typing and worker signal-handler parameters.
- **Changes:**
  - `src/doceng/application/extraction_registry.py`, `mock_extractor.py`, `extraction_validation.py` — supported schemas, deterministic mock outputs, and schema validation.
  - `src/doceng/application/ports.py`, `processing_service.py`, `src/doceng/domain/`, `src/doceng/config.py` — typed extraction, result assembly, explicit retry classification, and configurable stale recovery.
  - `src/doceng/infrastructure/filesystem.py`, `src/doceng/worker/runner.py`, `.env.example` — result finality, queue/ledger/result reconciliation, and stale-threshold wiring.
  - `tests/unit/`, `tests/integration/test_worker.py` — routing, validation, aggregation, retry exhaustion, and restart/reconciliation coverage.
  - `README.md`, `docs/design.md`, `docs/agentic-workflow.md` — supported schemas, recovery semantics, limitations, and task provenance.

### 2026-11-29 — Implement local document resolver and verifier

- **Ask:** Implement a local filesystem source and verification pipeline without remote providers, OCR, extraction, or external API calls.
- **Output:** Added strict input-root resolution, regular-file and symlink checks, per-document and aggregate size enforcement, supported-format signature/MIME/extension validation, basic PDF/image integrity checks, encrypted-PDF rejection, and verification audit/normal-log events. Rejected documents stop before ledger, queue, and result persistence.
- **Agent and tools:** Copilot SDK in VS Code; handled directly without delegation. Read the workflow log, design, intent, OpenAPI, configuration, ports, request service, bootstrap, and existing filesystem tests.
- **Decomposition:** Added typed verification outcomes, local source/verifier adapters, request and submission document limits, API verification wiring, focused unit/integration tests, and synchronized README/OpenAPI/configuration.
- **Representative steering:** User instruction (summarized): keep raw filesystem paths behind the storage abstraction, verify strictly inside `DOCENG_INPUT_ROOT`, enforce configured limits, cross-check extension/MIME/signatures, reject mismatches/corruption/encrypted files, audit and log verification, and never modify inputs.
- **Interventions and decisions:** Unsupported, mismatched, corrupt, encrypted, traversal, symlink, and oversize outcomes are structured as verification failures. Supported verification formats are PDF, JPEG, PNG, and TIFF. The default submission document limit is 100. Audit and operational logs receive one verification event per document.
- **Review and verification:** Focused verifier/API tests passed (23 tests). The full suite passed (26 tests); Ruff lint and format checks passed; strict mypy passed; import-linter kept all 3 contracts; and `git diff --check` passed.
- **Changes:**
  - `src/doceng/infrastructure/filesystem.py` — local source and verifier implementations.
  - `src/doceng/domain/models.py`, `src/doceng/domain/errors.py`, `src/doceng/application/ports.py`, `src/doceng/application/request_service.py`, `src/doceng/config.py`, `src/doceng/bootstrap.py` — typed verification, aggregation, and API wiring.
  - `src/doceng/api/schemas.py`, `openapi/openapi.yaml` — 100-document submission limit.
  - `tests/unit/test_filesystem.py`, `tests/integration/test_api_contract.py` — resolver/verifier and valid fixture coverage.
  - `README.md`, `.env.example`, `docs/agentic-workflow.md` — configuration and implementation documentation.

### 2026-11-29 — Implement intake, worker, and deterministic classification

- **Ask:** Complete the filesystem-backed intake and single-consumer worker pipeline from `design.md`, add deterministic invoice/payslip classification prompts, cover recovery and shutdown with tests, and update user-facing documentation.
- **Output:** Intake now verifies local PDFs and aggregate size before accepting, rejects duplicates, applies persisted queue capacity, and compensates staged ledger/result/audit writes on failure. A standalone worker claims and processes jobs sequentially, records verification/classification outcomes, persists results before terminal states, retries technical failures, and recovers claimed work. Classification is deterministic and stores mock prompt/response evidence, confidence, findings, duration, and estimated token counts.
- **Agent and tools:** Copilot SDK in VS Code; handled directly without delegation. Read this workflow log first, then design, domain/API contracts, filesystem adapters, verification-related code, tests, and README.
- **Decomposition:** Extended domain outcomes and application ports; added strict local PDF verification; implemented intake validation and compensation; added deterministic classifier and YAML prompt files; implemented worker lifecycle, retries, recovery, logging and signal shutdown; added focused integration/unit tests; updated docs and packaging.
- **Representative steering:** User instruction (summarized): implement the three requested components end-to-end, keep application orchestration decoupled from FastAPI/adapters, use no external model/network calls or nondeterminism, preserve verification, avoid extraction and distributed infrastructure, and test duplicates, capacity, unclassified documents, crashes and graceful shutdown.
- **Interventions and decisions:** Used `pypdf` strict parsing for actual PDF validation rather than signature-only checks. Queue capacity counts persisted pending and processing manifests. Intake uses staged writes and compensating cleanup; the filesystem does not offer a multi-file transaction. Extraction remains intentionally absent per the explicit constraint, so classification is the completed pipeline stage and `extracted_info` stays empty. Retries are bounded to technical failures; business verification failures and review findings are not retried.
- **Review and verification:** `uv run pytest` passed (34 tests); `uv run ruff check .`, `uv run ruff format --check .`, `uv run mypy`, `uv run lint-imports`, `uv lock --check`, `uv build`, and `git diff --check` passed. A standalone `python -m doceng.worker` smoke test confirmed startup and clean SIGTERM shutdown with structured logs.
- **Changes:**
  - `src/doceng/application/`, `src/doceng/domain/`, `src/doceng/infrastructure/`, `src/doceng/worker/` — typed verification/classification outcomes, durable intake orchestration, deterministic classifier, PDF verifier, queue recovery/retry support, and standalone worker lifecycle.
  - `prompts/classification/` — versioned YAML invoice and payslip prompt definitions.
  - `tests/integration/`, `tests/unit/` — API verification/capacity/duplicate assertions, worker lifecycle/recovery/shutdown/retry coverage, classifier and PDF verification tests.
  - `pyproject.toml`, `uv.lock`, `.env.example`, `openapi/openapi.yaml` — PDF parser dependency, worker entry point/configuration, and synchronized API description.
  - `README.md`, `docs/design.md`, `docs/agentic-workflow.md` — current operation, scope, limitations, and this work record.

### 2026-11-29 — Simplify audit model identity fields

- **Ask:** Update `AuditEvent` so model identity is represented by `model_name` only; remove the separate provider and version fields.
- **Output:** Removed `model_provider` and `model_version` from the audit event. `model_parameters` remains available for supplementary model settings or version metadata.
- **Agent and tools:** Copilot SDK in VS Code; handled directly without delegation. Read the relevant domain model, persistence test, and workflow entry.
- **Decomposition:** Updated the audit model, adjusted its serialization assertion test, and aligned the earlier persistence entry with the final field set.
- **Representative steering:** User instruction (summarized): keep only `model_name` rather than separate provider/name/version fields; model parameters are sufficient for the remaining information.
- **Interventions and decisions:** None.
- **Review and verification:** `uv run pytest tests/unit/test_filesystem.py` passed (3 tests); Ruff lint and formatting checks passed for the touched Python files; `uv run mypy` and `git diff --check` passed. A Python-source search confirmed there were no remaining `model_provider` or `model_version` references.
- **Changes:**
  - `src/doceng/domain/models.py` — removed provider and version fields from `AuditEvent`.
  - `tests/unit/test_filesystem.py` — validates persisted model name and parameters.
  - `docs/agentic-workflow.md` — recorded the decision and aligned the filesystem-adapter entry.

### 2026-11-29 — Implement filesystem persistence adapters

- **Ask:** Implement filesystem-backed ledger, queue, result, and audit adapters from the design, wire the application/API interfaces, preserve unique trace IDs and safe single-consumer claims, and update user-facing documentation.
- **Output:** Added atomic JSON ledger/result persistence, a directory queue with atomic pending-to-processing claims and terminal directories, an append-only per-trace JSONL audit writer, persisted result retrieval, and filesystem-backed API composition. Audit events include request/response payloads, a model name and parameters, token information, and stage metadata.
- **Agent and tools:** Copilot SDK in VS Code; work was handled directly without delegation. Read this workflow log first, then the design, OpenAPI contract, ports, domain/application/API code, configuration, tests, and current README.
- **Decomposition:** Implemented adapters and persistence serialization; updated application ports and request/result handling; wired configured storage at bootstrap; added adapter round-trip, queue-claim, audit metadata, and API restart persistence tests; synchronized README and OpenAPI.
- **Representative steering:** User instruction (summarized): implement only filesystem persistence with safe atomic writes and paths derived from identifiers/configuration; keep ledger, queue, result, and audit responsibilities separate; do not add databases, cloud/external providers, or unnecessary abstractions; ask about audit decisions. User follow-up requested model identity in audit records.
- **Interventions and decisions:** Followed `docs/design.md`'s existing choice of append-only JSONL audit records. Added model provider, name, version, and parameters to audit events. The default API now uses filesystem adapters; request and result records are persisted before acceptance. Queue claims use atomic renames for the documented single-consumer architecture, not multi-worker coordination.
- **Review and verification:** `uv run pytest` passed (21 tests); `uv run ruff check .` and `uv run ruff format --check .` passed; `uv run mypy` passed; `uv run lint-imports` passed (3 contracts); `git diff --check` passed. The checked-in OpenAPI contract is compared against FastAPI's generated schema by integration tests.
- **Changes:**
  - `src/doceng/infrastructure/filesystem.py` — filesystem ledger, queue, result, and audit adapters plus JSON serialization and atomic-write helpers.
  - `src/doceng/application/ports.py`, `src/doceng/application/request_service.py`, `src/doceng/domain/models.py` — persistence operations, result retrieval, and validated audit-event data including model metadata.
  - `src/doceng/bootstrap.py`, `src/doceng/api/routes.py`, `openapi/openapi.yaml` — filesystem composition, persisted results/status errors, and synchronized API description.
  - `tests/unit/test_filesystem.py`, `tests/integration/test_api_contract.py` — adapter persistence and queue/audit behavior, restart persistence, and isolated filesystem state.
  - `README.md`, `docs/agentic-workflow.md` — filesystem behavior and task provenance.

### 2026-11-29 — Implement domain models and application ports

- **Ask:** Implement the DocEng domain layer and application-facing interfaces from `docs/design.md` and the OpenAPI contract without adding infrastructure adapters, API routes, worker orchestration, databases, or external providers.
- **Output:** Added validated domain models for processing requests and document references, processing and document records, classification with `document_type_ai`, extraction requests/results, processing results, validation issues, and distinct technical, business-validation, and review outcomes. Added request and per-document state-machine transition rules and protocol-based application ports.
- **Agent and tools:** Copilot SDK in VS Code; work was handled directly without delegation. Read `docs/design.md`, the OpenAPI contract, project structure, existing API/application code, and prior workflow logs before editing. Used pytest, Ruff, mypy, import-linter, and Pylance fact-grounded coding guidance.
- **Decomposition:** Replaced the dictionary-shaped application request record with domain-backed processing records, preserved the existing submit/status/result service behavior, added explicit ledger transitions and failure/outcome types, and added focused domain tests.
- **Representative steering:** User instruction (summarized): implement validated models and state rules; distinguish technical failures from business validation failures and review-required outcomes; define swap-ready application interfaces; do not implement filesystem adapters, FastAPI routes, orchestration, databases, or external calls; update README and this workflow log.
- **Interventions and decisions:** Kept storage kinds in the domain contract but did not implement source or storage behavior. Preserved `QUEUED` API behavior and existing in-memory adapters while making `ProcessingRecord` the typed domain record used by the application service. Kept classification, extraction, verification, audit, result, ledger, and queue behind protocols.
- **Review and verification:** Added five focused domain tests. `uv run pytest` passed 17 tests; `uv run ruff check .` and `uv run ruff format --check .` passed; `uv run mypy` passed; `uv run lint-imports` kept all 3 contracts; `git diff --check` passed.
- **Changes:**
  - `src/doceng/domain/models.py`, `src/doceng/domain/errors.py`, `src/doceng/domain/state_machine.py`, `src/doceng/domain/enums.py` — domain types and lifecycle rules.
  - `src/doceng/application/ports.py` — swap-ready application protocols.
  - `src/doceng/application/request_service.py` — domain-backed request records and request admission.
  - `tests/unit/test_domain.py` — focused model and state-machine validation tests.
  - `README.md`, `docs/agentic-workflow.md` — architecture and task documentation.

### 2026-11-29 — Add structured request logging

- **Ask:** Add configurable structured logging to the working API, ensuring log records carry `trace_id` and `requestor_id`; keep the change limited to logging and update this workflow log.
- **Output:** Added JSON application logs to stderr, request context fields on every application log record, request lifecycle events, and configurable log levels with `INFO` as the default. Documented the setting and output format.
- **Agent and tools:** Copilot SDK in VS Code; work was handled directly without delegation. Read this workflow log and prior task prompts before inspecting the current API and configuration.
- **Decomposition:** Reused the existing HTTP middleware to establish per-request context; added a JSON formatter/configuration helper; exposed log level through settings and `.env.example`; documented and validated the change.
- **Representative steering:** User instruction (summarized): implement structured logging only, include trace and requestor IDs on every log statement, use configurable `INFO` as the default, avoid unnecessary tests, and update the workflow log.
- **Interventions and decisions:** Used standard-library logging and JSON to avoid adding dependencies. Emitted logs to stderr rather than creating repository-local log files, preserving compatibility with local and container execution. Missing identity values appear as `null`.
- **Review and verification:** `uv run ruff check .`, `uv run ruff format --check .`, `uv run mypy`, `uv run lint-imports`, `uv run pytest` (12 passed), and `git diff --check` passed. A live `httpx` smoke check verified the `202` intake and status-polling responses plus JSON request logs containing the trace ID from the header or polling URL, and the requestor ID when supplied. No logging-specific test was added, per scope.
- **Changes:**
  - `src/doceng/api/logging.py`, `src/doceng/api/main.py` — JSON formatting, request context, and request lifecycle logs.
  - `src/doceng/config.py`, `.env.example` — configurable `DOCENG_LOG_LEVEL`, defaulting to `INFO`.
  - `README.md` — documented log configuration and output.
  - `docs/agentic-workflow.md` — recorded this task.

### 2026-11-29 — Implement asynchronous FastAPI intake API

- **Ask:** Implement the FastAPI intake, status, and result endpoints against the design and OpenAPI contract; add validation, duplicate detection, rate limiting, capacity rejection, tests, and current README/workflow documentation. Do not implement worker, classification, extraction, file inspection, or external infrastructure.
- **Output:** Added `202 Accepted` in-process intake, `409 trace_id_already_exists`, structured validation/rate-limit/capacity/not-found errors, bounded queue and request store adapters, status and result polling, and both requested status URL forms. The API reports queued/pending state and does not resolve or process documents.
- **Agent and tools:** Copilot SDK in VS Code; work was handled directly without delegation. Read `log/First_prompt.txt`, this workflow log, the design, contract, package, and tests before implementation. Used Pylance diagnostics, `uv`, pytest, Ruff, mypy, import-linter, and package build.
- **Decomposition:** Reconciled API requirements with existing schema and design; implemented application services, ports, in-memory adapters, FastAPI dependencies and handlers; regenerated OpenAPI; expanded endpoint/configuration tests; updated user-facing documentation.
- **Representative steering:** User instruction (summarized): implement a thin, injectable FastAPI layer with `POST /v1/document-requests`, status and result GETs, rate limiting, bounded queue admission, and contract-aligned errors; do not implement worker or processing behavior. User clarified that actual file-byte enforcement belongs to verification, so intake does not inspect files.
- **Interventions and decisions:** Preserved the contract's `/status` route and also exposed the explicitly requested `GET /v1/document-requests/{trace_id}` as a status alias. The bounded in-memory queue is non-durable and retains queued IDs until restart because no worker exists. Configured limits are 1 MiB per document and 10 MiB aggregate, but actual file-size checks are deferred to verification. Moved in-memory adapter wiring into `doceng.bootstrap` to preserve the API/infrastructure import boundary. Kept `openapi/openapi.yaml` as the checked-in contract because `docs/` is ignored in the pre-existing worktree.
- **Review and verification:** `uv run pytest` passed (12 tests); `uv run ruff check .` and `uv run ruff format --check .` passed; `uv run mypy` passed; `uv run lint-imports` passed (3 contracts); `uv build` succeeded; Pylance workspace diagnostics returned no issues; `git diff --check` passed. Tests compare `openapi/openapi.yaml` to FastAPI's generated schema. No worker or file-verification behavior was tested because those are out of scope.
- **Changes:**
  - `src/doceng/api/` and `src/doceng/bootstrap.py` — dependency-injected FastAPI routes, structured handlers, and application composition.
  - `src/doceng/application/` and `src/doceng/infrastructure/memory.py` — request lifecycle service, application errors, bounded in-memory queue, and repository.
  - `src/doceng/config.py`, `.env.example` — 1 MiB/10 MiB verification thresholds and configurable queue capacity.
  - `openapi/openapi.yaml` — generated contract synchronized to the API.
  - `tests/` — success/polling, validation, duplicate trace ID, rate-limit, queue-capacity, unknown-trace, size configuration, and contract checks.
  - `README.md`, `docs/design.md`, `docs/decisions.md`, `docs/agentic-workflow.md` — current runtime boundary, setup, contract, decision, and task record.

### 2026-11-29 — Establish initial API scaffold and developer tooling

- **Ask:** Verify the project design, establish a modular-monolith Python scaffold, define the document API contract and tooling, and update the README and workflow log without implementing processing.
- **Output:** Added a buildable FastAPI/Pydantic package, strict request/result/status schemas, a generated OpenAPI 3.1 contract, environment-backed settings, import/lint/format/type/test checks, and an in-memory configurable submission limiter. Processing routes return structured `501` responses until durable intake and worker behavior exist.
- **Agent and tools:** Copilot SDK in VS Code; work was handled directly without delegation. Read `docs/design.md` and this workflow log before editing; used `uv`, pytest, Ruff, mypy, and import-linter.
- **Decomposition:** Read design and current scaffold; clarified API identity placement and the required limiter policy; implemented package/config/API boundaries; generated the OpenAPI contract; wrote focused tests and updated design/README/decision documentation.
- **Representative steering:** User instruction (summarized): “Create the project scaffold, API contract, developer tooling, and foundational docs; do not implement processing, database/queue/cloud infrastructure, or real LLM calls.” Follow-up decisions: use `trace-id` and `requestor-id` headers, and make a default five-requests-per-minute per-requestor in-memory limit configurable.
- **Interventions and decisions:** The design originally placed `trace_id` in the body and did not define requestor identity or rate limiting. User selected header identity and the limiter policy. The contract now uses a `trace-id` header, keeps `documents` and optional `additional_info` in the body, and uses `payslips`/`invoice` and `local_filesystem`/`s3`/`gcs` enum values. To avoid false acceptance before durable writes exist, the scaffold returns `501 WORKFLOW_NOT_IMPLEMENTED`; the planned `202` remains documented.
- **Review and verification:** `uv sync --all-groups` completed; `uv run pytest` passed (6 tests); `uv run ruff check .` and `uv run ruff format --check .` passed; `uv run mypy` passed; `uv run lint-imports` passed; `uv build` created source and wheel distributions; `uv lock --check` passed. Tests compare checked-in OpenAPI to FastAPI's generated schema. No end-to-end processing checks were run because processing is intentionally absent.
- **Changes:**
  - `pyproject.toml`, `uv.lock`, `.env.example`, `.gitignore` — package metadata, locked dependencies, configuration example, and generated-file ignores.
  - `src/doceng/` — configuration, domain enums, request/response models, API entry point/routes, sliding-window limiter, and modular package boundaries.
  - `tests/` — contract, validation, configuration, and rate-limit scaffold tests.
  - `docs/openapi.yaml`, `docs/design.md`, `docs/decisions.md`, `README.md` — synchronized contract, scaffold boundary, decisions, setup, and checks.
  - `docs/agentic-workflow.md` — added this task record.

### 2026-11-29 — Document repository guidance and workflow logging

- **Ask:** Add a recurring `agentic-workflow.md` record for AI tools, task decomposition, representative steering, interventions, output review, and changes; add `claude.md` with project-specific working guidance informed by the intent and design documents.
- **Output:** Added this reusable log format and its first entry, plus repository guidance for Claude-assisted work.
- **Agent and tools:** Copilot SDK in VS Code; work was handled directly without delegation. Used workspace file reads to inspect the intent, design, architecture, decisions, operation, verification, and README material; checked the repository worktree with `git status`.
- **Decomposition:** Read the project brief and design constraints; identify how to keep the recurring record concise; write project instructions grounded in documented scope; add this task as the first log entry.
- **Representative steering:** User instruction (summarized): “Create `agentic-workflow.md` to record agent tools, work decomposition, representative prompts/instructions, interventions, output review, and changes as a recurring concise log. Add `claude.md` describing how to work in this repository, using `intent.md` and `design.md` as context.” Project guidance emphasized using existing patterns, making precise documentation changes, and checking the exact result.
- **Interventions and decisions:** Treated `docs/intent.md` as the statement of scope and `docs/design.md` as the intended architecture, while instructing future work to verify the current implementation rather than assume the design plan is already implemented. Kept the workflow record as summaries rather than a full prompt transcript. No subagents were used.
- **Review and verification:** Read the referenced project documents and repository contents before writing; reviewed both final documents and checked `git status` after editing. Documentation-only changes do not require build or test validation, and no tests or build were run.
- **Changes:**
  - `docs/agentic-workflow.md` — added the recurring entry template and this initial record.
  - `claude.md` — added project-specific instructions for Claude-assisted changes.
