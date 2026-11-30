# Implemented decisions and deviations

| Topic | Implemented decision | Reason / deviation from initial scaffold |
| --- | --- | --- |
| Application shape | Modular Python package with FastAPI API and standalone worker | Preserves explicit boundaries without introducing microservices. |
| Request identity | Required client UUID `trace-id` header | Stable correlation and duplicate protection; retained IDs cannot be reused. |
| Requestor identity | Required `requestor-id` header | Used only as a rate-limit key; it is not authentication. |
| Input envelope | `documents[]` plus optional `additional_info` object | Supports multi-document submissions and caller context. |
| Document categories | `invoice` and `payslips` | Two deterministic demonstration categories. |
| Storage kinds | Contract enum retains `local_filesystem`, `s3`, and `gcs`; only local is accepted | Preserves future contract extensibility without implying cloud adapters. |
| Supported format | Local PDF only end-to-end | Worker uses strict PDF parsing; broader intake-side image acceptance was removed because it could not be processed downstream. |
| Queue | Bounded filesystem directory queue | Replaced the initial in-memory scaffold queue; capacity counts pending and claimed work. |
| Persistence | JSON ledger/results and per-request JSONL audit | Keeps local state inspectable; compensating writes are not a transaction. |
| Worker concurrency | One sequential worker | Queue locking supports safe local claim operations, not a distributed worker service. |
| Classification | Deterministic Python mock using simple markers | No real model or external call; classification YAML prompt specs are references, not runtime inputs. |
| Extraction | Deterministic local mock routed by classified category | Implements the later extraction scope without claiming semantic or LLM behavior; extraction YAML prompt specs document the intended field-level instructions but are not runtime inputs. |
| Validation | Required fields, types, simple formats | No undocumented business, tax, payroll, or arithmetic policy. |
| Declared/classified mismatch | Extract with the classified schema and mark `NEEDS_REVIEW` | Caller declaration does not override classification; avoids discarding potentially useful mock output. |
| Unclassified category | Stop before extraction and mark review-required | Unknown content is not routed to a guessed schema. |
| Request aggregation | A request may be `COMPLETED` with per-document `NEEDS_REVIEW` | Business findings are distinct from technical process failure. |
| Rate limiting | Configurable process-local sliding window; defaults to 5/60 seconds per requestor | No distributed coordination or persistence dependency. |
| Size/count limits | 1 MiB per document, 10 MiB aggregate, maximum 100 documents; byte limits configurable, count configurable up to 100 | Enforces processing bounds at intake and reports active runtime values. |
| Retries | Only explicit recoverable technical failures, up to 3 total attempts by default | Business/verification findings and unknown exceptions are not retried. |
| Recovery | Startup reconciliation for stale/inconsistent queue, ledger, and result state | Reduces stranded local work without claiming exactly-once behavior. |
| Result persistence | Final result written before terminal ledger/queue settlement; final result is not replaced | Supports recovery from interrupted terminal updates. |
| Audit | Append-only local JSONL by application convention with mock payloads and estimated token counts | Demonstrates trace evidence; not immutable or compliance-grade. |
| Logging | JSON operational logs to stderr, separate from audit | Works locally and in process/container log collection without local log-file management. |
| Runtime directories | Queue/store adapters create data-root subdirectories; operator creates input root and stages source files | Avoids treating missing input as a valid empty source. |
| Demo | In-process ASGI and worker-service demonstration with generated temporary PDFs | Repeatable and self-cleaning, but not a live process/deployment smoke test. |

## Outstanding design gaps

- Filesystem writes across queue, ledger, results, and audit are not transactional.
- Crash recovery can repeat processing and audit events; no multi-worker
  idempotency or coordination is provided.
- No cleanup/retention policy prunes completed data, dead letters, audit files,
  or heartbeats.
- Rate limiting and health state are process-local/filesystem observations,
  not distributed availability controls.
- Synthetic classifier/extractor and schemas require replacement and domain
  review before any real document workflow.
- No authentication, authorization, tenant isolation, encryption-at-rest, or
  compliance-grade audit.
