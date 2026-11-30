# Local operation

## Install and prepare runtime directories

Requirements: Python 3.11+ and `uv`. From the repository root:

```bash
uv sync --all-groups
mkdir -p var/doceng/input
```

The API/worker adapters create the data-root queue, ledger, result, audit,
temporary-write, and heartbeat directories as they are used. The input root
must exist and be readable; create it and stage PDFs there before submission.
By default, runtime data is under `var/doceng/`, which is ignored by Git.

## Configuration

Both processes load `DOCENG_` settings and `.env` from the current working
directory. Set the same `DOCENG_DATA_ROOT` and `DOCENG_INPUT_ROOT` for the API
and worker. See [.env.example](../.env.example) and the setting table in the
[README](../README.md#configuration).

Changing the input/data root while requests are queued can make existing
manifests and referenced PDFs unavailable to the worker. Treat the runtime root
as a shared state directory; do not run the API and worker with different
settings.

## Start the API

```bash
uv run uvicorn doceng.bootstrap:app --host 127.0.0.1 --port 8000 --reload
```

`--reload` is convenient for development. It is not a production deployment
recommendation. The app serves Swagger at `/docs` and OpenAPI at `/openapi.json`.

## Start and stop the worker

In another terminal using the same project directory/configuration:

```bash
uv run doceng-worker
```

The equivalent is `uv run python -m doceng.worker`. The worker processes one
request at a time, writes `worker/heartbeat.json`, and performs startup
reconciliation before normal polling. Send SIGINT (Ctrl-C) or SIGTERM to
request graceful shutdown; the worker stops polling and finishes the current
processing call before exiting.

Check `GET /health` for API liveness, `GET /ready` for filesystem/input/worker
readiness, and `GET /v1/diagnostics` for queue and runtime state. Readiness
requires an input directory and a fresh worker heartbeat, so the API alone is
expected to return not-ready.

## Logging and audit

Application logs are JSON lines written to stderr. Set `DOCENG_LOG_LEVEL` to
choose the minimum level. API logs include request/response lifecycle events;
worker logs include worker and processing lifecycle events. Use `trace_id` and,
where present, `document_id` to correlate events.

Audit evidence is separate from application logs and is written to
`$DOCENG_DATA_ROOT/audit/<trace-id>.jsonl`. Inspect it as local sensitive
runtime data. It includes mock classification/extraction inputs and outputs,
validation outcomes, and recovery/retry details. Do not use real personal data
with the demo, and do not treat the file as tamper-proof or a compliance record.

The repeatable demo uses the checked-in PDFs in `sample-data/` and keeps its
runtime evidence under `var/doceng/`. Its JSON output includes the run's trace
ID and paths to the audit, ledger, result, and completed queue files. You can
also inspect the records directly:

```bash
find var/doceng/audit var/doceng/ledger var/doceng/results \
  var/doceng/queue/completed -type f -print
```

The `var/` directory is ignored by Git, so these files remain local and are not
included in commits.

## Recovery

At startup the worker compares processing/ledger state with the configured
stale threshold and reconciles stale claims, orphan/incomplete records, and
already persisted final results. A fresh processing manifest is left alone.
Recoverable technical errors are retried up to `DOCENG_MAX_PROCESSING_ATTEMPTS`;
the limit is total attempts, not retries in addition to the first attempt.
Other failures and review findings are not retried. Exhausted/terminal
technical failures are marked failed and moved to `queue/dead-letter`.

Do not manually move or edit queue, ledger, result, or audit files while either
process is running. Stop both processes and preserve a copy of the runtime tree
before any manual investigation. There is no supported repair CLI or
transactional rollback mechanism.

## Troubleshooting

| Symptom | Checks |
| --- | --- |
| `/ready` returns 503 with worker `missing` | Start `uv run doceng-worker`; verify both processes use the same `DOCENG_DATA_ROOT`. |
| `/ready` returns 503 with worker `stale` | Check whether the worker exited or is blocked; inspect stderr and heartbeat timestamp. Restarting the worker triggers recovery. |
| `/ready` reports input unavailable or POST gets file errors | Create/check `DOCENG_INPUT_ROOT`, ensure readable permissions, stage the PDF under it, and submit a relative path. |
| Submission returns 422 | Check the JSON contract, unique document IDs, local storage type, PDF extension/content, encrypted/corrupt state, size/count limits, and path containment. |
| Submission returns 409 | The trace ID already exists. Use a new UUID; existing request state is not overwritten. |
| Submission returns 429 | Honor `Retry-After`. Limits are process-local and keyed by `requestor-id`. |
| Submission returns 503 capacity error | Check `/v1/diagnostics` pending/processing counts; wait for worker progress or increase capacity only if local disk/process limits permit. |
| Request remains queued | Check worker heartbeat, stderr, shared runtime settings, and whether a previous process owns an in-progress request. Restarting the worker invokes reconciliation. |
| Request is `COMPLETED` but a document is `NEEDS_REVIEW` | Inspect result errors and the audit file. This is an expected business/review outcome for unclassified content, declared-type mismatch, or schema findings. |
| Result lookup returns 404 | Confirm the trace ID and that intake was accepted. |

Never delete the whole runtime directory as a troubleshooting shortcut. Runtime
state may contain request results and audit evidence. The demo's runtime state
is retained under `var/doceng/`, as is state from ordinary API/worker operation.

## Runtime-directory handling

- `DOCENG_DATA_ROOT`: mutable application state; back it up only while processes
  are stopped or through a filesystem snapshot mechanism outside this project.
- `DOCENG_INPUT_ROOT`: operator-managed source PDFs; references must stay below
  this root and may not traverse symlinks.
- `queue/completed` and `queue/dead-letter` entries are retained and are not
  pruned automatically.
- Ledger, result, audit, and heartbeat files are also retained. Plan storage
  usage and data retention manually; no cleanup/rotation feature is implemented.
