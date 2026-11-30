# Project intent

## Purpose

Provide a compact, locally runnable asynchronous document-processing workflow
for developers and assessors. It demonstrates safe local-file intake, explicit
request lifecycle state, classifier-driven extraction schema selection,
validation, audit evidence, and recovery without requiring cloud credentials,
external services, or a real model.

## Users and use cases

- Developers can run and inspect the API/worker lifecycle on synthetic files.
- API clients can submit one or more local PDF references and poll status and
  results using a caller-supplied UUID.
- Assessors can verify classification-driven routing, extraction validation,
  failure/review outcomes, operational diagnostics, and filesystem recovery.

## Implemented scope

- FastAPI request submission, status alias and status endpoint, result endpoint,
  health/readiness endpoints, and safe runtime diagnostics.
- Required `trace-id` UUID and `requestor-id` headers, duplicate protection,
  structured API errors, and configurable in-memory sliding-window rate limit.
- Local filesystem source resolution under a configured input root, symlink
  and traversal rejection, PDF extension/signature/EOF checks, parser
  verification, encrypted/corrupt PDF rejection, and configurable byte limits.
- Filesystem-backed request ledger, bounded directory queue, initial/final
  result files, atomic JSON replacement, append-only per-request JSONL audit,
  and worker heartbeat.
- Standalone sequential worker with explicit lifecycle transitions, bounded
  retries for selected recoverable technical errors, and stale/inconsistent
  state recovery.
- Deterministic mock classification and extraction for `invoice` and
  `payslips`, category-specific versioned schemas, structural validation, and
  review-required outcomes.
- Synthetic end-to-end demo and unit/integration tests.
- Mock prompts for classification and extraction

## Scope changes from the initial design

The initial scaffold described intake-only behavior and an in-memory queue
while the worker and extraction stages were future work. The implementation
now has filesystem persistence, a directory queue, a standalone worker, mock
extraction, schema validation, bounded retry/recovery, and operational
health/diagnostics.

The implementation remains a local-first modular monolith, not the originally
suggested future microservices deployment. It supports only local PDFs in the
end-to-end worker pipeline. S3/GCS remain enum values without adapters. The
classifier and extractor are deterministic mocks; there is no real LLM,
external service, OCR, cloud storage, database, or broker.

## Constraints and assumptions

- Python 3.11+ and `uv`; no Docker, credentials, or remote dependencies.
- Input files are staged under a local configured root before submission.
- One API process and one worker share one filesystem root.
- Synthetic inputs only; audit and result data are local and not
  compliance-grade.
- A retained `trace-id` is unique; reuse returns conflict rather than
  overwriting existing state.

## Out of scope

- Production deployment, horizontal or multi-worker coordination, authentication,
authorization, multi-tenancy, distributed rate limiting, remote storage,
upload UI, OCR, real model inference, managed queue/database, production
business policy, immutable audit, and cloud operations.
- No prompt evals are added to the current process

## Success criteria

- A clean checkout can install from the lockfile and run tests and the local
  demonstration.
- API acceptance is durable in local filesystem state before returning 202.
- Clients can observe request and document status and retrieve results.
- Classification determines the extraction schema; declared-type mismatches and
  unclassified documents are visible review outcomes.
- Audit evidence is correlated by trace/document ID and explicitly labels mock
  data and estimated token counts.
- Documentation accurately states implemented behavior, verification evidence,
  and known limitations without implying production readiness.
