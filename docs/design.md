# DocEng design

## Design intent

DocEng is a local-first asynchronous document-processing demonstration. It
keeps intake, workflow orchestration, domain state, and filesystem adapters
separate while using a FastAPI process and a standalone sequential worker.
Filesystem persistence and deterministic mocks make the workflow inspectable
without external dependencies.

This document records the implemented design. The initial scaffold and proposed
future components are not descriptions of the current runtime; the development
history is recorded in [agentic-workflow.md](agentic-workflow.md), and actual
decisions and deviations are in [decisions.md](decisions.md).

## Implemented request lifecycle

1. The client sends `POST /v1/document-requests` with a UUID `trace-id`,
   `requestor-id`, one or more document references, and optional `additional_info`.
2. FastAPI/Pydantic validates headers and envelope shape. Application intake
   converts the request to domain types, enforces configured document count,
   resolves and verifies input PDFs, enforces per-document and aggregate byte
   limits, and rejects duplicate IDs.
3. Intake rejects a retained trace ID with `409`. Under a process-local
   submission lock it writes the initial ledger and result, an intake audit
   event, and a pending queue manifest. It compensates partial intake writes
   when a later persistence step fails. This is not a cross-file transaction.
4. The API returns `202` only after durable local admission. The response
   contains trace ID and status/result URLs. Initial status is `QUEUED`; the
   initial result usually contains no extraction values.
5. The single worker claims a pending manifest by atomically moving it into
   `processing`, then re-verifies each document using strict PDF parsing.
6. A deterministic classifier scans verified bytes for simple invoice/payslip
   markers. The classifier category selects the versioned schema and fields;
   the declared category is only a hint. A mismatch is a review finding, but
   extraction still uses the classified category.
7. Unclassified documents do not proceed to extraction. Classified documents
   use the deterministic mock extractor. Schema validation checks required
   fields, types, and simple formats; findings require review without being
   technical failures.
8. The worker persists final results before settling ledger and queue state.
   Clients poll status and retrieve the persisted result by trace ID.

Request statuses are `RECEIVED`, `QUEUED`, `PROCESSING`, `COMPLETED`, and
`FAILED`. Document statuses include `PENDING`, `VERIFYING`, `CLASSIFYING`,
`EXTRACTING`, `COMPLETED`, `FAILED`, and `NEEDS_REVIEW`. A request can be
`COMPLETED` while individual documents need review; infrastructure failure is
represented separately.

## Components and boundaries

- **API:** FastAPI contract, request validation, rate limiting, error mapping,
  health/readiness, diagnostics, and polling. It depends on application
  services, not filesystem adapters.
- **Application:** Request intake, worker orchestration, classification and
  extraction rules, schema registry/validation, retries, and recovery. Ports in
  `application/ports.py` describe infrastructure and processing collaborators.
- **Domain:** Typed requests, documents, lifecycle records, outcomes, errors,
  audit events, and state transition rules.
- **Infrastructure:** Atomic filesystem ledger/result writes, directory queue,
  append-only JSONL audit writer, local filesystem source/verifiers, and
  in-memory adapters retained for isolated composition/tests.
- **Worker:** Standalone CLI composition and runner. It shares the same data
  and input roots as the API and does not depend on FastAPI.

The YAML files in `prompts/classification/` and `prompts/extraction/` document
versioned prompt specifications for both stages. They are human-readable
references; the current deterministic classifier and extractor are implemented
in Python and do not load these files. The mock extractor may emit documented
synthetic defaults when labeled values are absent, while the prompt references
specify the desired behavior for a future model-backed adapter. No component
calls a real model, network provider, cloud object store, database, or queue
broker.

## Input and extraction policy

Supported end-to-end input is an unencrypted local PDF. References must resolve
under the configured input root, without symlink traversal, and refer to a
regular file. The API checks extension and optional metadata against file
signature, basic PDF structure, and configured size limits. The worker then
uses strict `pypdf` parsing and requires at least one page.

Document categories are `invoice` and `payslips`. The mock classifier searches
PDF bytes for simple marker words and produces a deterministic category or
`unclassified` result. This is not semantic classification.

| Category | Required fields | Optional fields |
| --- | --- | --- |
| `invoice` | `invoice_number` (non-empty string), `invoice_date` (ISO date), `total_amount` (decimal string), `currency` (three uppercase letters) | `supplier_reference` (non-empty string) |
| `payslips` | `employee_name` (non-empty string), `pay_period` (`YYYY-MM`), `gross_pay` and `net_pay` (decimal strings), `currency` (three uppercase letters) | `department` (non-empty string) |

These are synthetic schemas. No monetary reconciliation, tax, payroll, or
other undocumented business rule is applied. Mock extraction may produce
synthetic default values where no labeled value is found.

## Persistence, queue, audit, and recovery

The configured data root contains:

```text
<data-root>/
├── queue/{pending,processing,completed,dead-letter}/
├── ledger/<trace-id>.json
├── results/<trace-id>.json
├── audit/<trace-id>.jsonl
├── tmp/
└── worker/heartbeat.json
```

JSON writes use temporary files, `fsync`, and atomic replacement where
applicable. Queue claims move manifests atomically. Queue admission capacity
counts pending plus processing manifests, not terminal entries. Initial intake
uses compensating cleanup, not transactional persistence across files.

Audit events are appended to a per-request JSONL file and include verification,
classification, mock extraction, validation, lifecycle, retry, and recovery
evidence. Mock invocation data and estimated token counts are explicitly
synthetic. The audit writer uses append operations and restrictive local file
creation modes, but files are not tamper-proof, encrypted, retained, or
compliance-managed by this project.

The worker retries only `TimeoutError`, `RecoverableProcessingError`, and
`OSError` with `EAGAIN`, `EINTR`, or `ETIMEDOUT`, up to the configured total
attempt limit. Other failures and business findings are not retried. Startup
recovery uses the stale threshold to reconcile incomplete manifests, ledgers,
and results. One worker is assumed. The processing guarantee is at-least-once;
crashes can cause repeated execution/audit events, and there is no distributed
exactly-once or multi-worker coordination.

## Limits and API behavior

Defaults: 1 MiB per PDF, 10 MiB aggregate referenced PDF bytes per request, 100
documents maximum (configurable from 1 through 100), 100 active queue entries,
5 submissions per 60 seconds per requestor, 3 total processing attempts, 300
seconds stale threshold, and 1 second idle poll interval.

`trace-id` is a client-provided UUID, unique among retained state. `requestor-id`
is a rate-limit key, not authentication. Error responses use a structured
envelope. S3/GCS enum values are not implemented and receive validation errors.
See the README and OpenAPI file for complete route and response details.

## Operational and privacy boundary

API/worker application logs are JSON on stderr. Audit evidence is separate.
Health and readiness differ: `/health` confirms API process availability;
`/ready` also requires a usable queue, writable persistence root, readable input
root, and fresh worker heartbeat. Diagnostics provide operational counts and
runtime limits without document content.

Synthetic examples may contain personal-looking labels. Do not treat local
audit/result files as safe for untrusted sharing. The application does not
provide authentication, access control, tenant isolation, redaction, encryption
at rest, retention policies, or immutable audit.

## Future directions (not implemented)

Potential replacements behind existing boundaries include a managed queue,
database ledger, object storage, remote classifier/extractor adapters, OCR,
explicit business rules, stronger multi-worker idempotency, authentication,
authorization, operational deployment controls, and protected audit retention.
These are future work only; no production readiness is claimed.
