# Repository guidance for Claude

Use this file as working guidance for changes in this repository. Keep the project's documented intent and design in view, but inspect the current code before assuming a planned component or behavior exists.

## Start with the project context

- Read [`docs/intent.md`](docs/intent.md) for user needs, scope, constraints, and success criteria.
- Read [`docs/design.md`](docs/design.md) for the intended architecture, API lifecycle, data handling, and implementation plan.
- Consult [`docs/architecture.md`](docs/architecture.md), [`docs/decisions.md`](docs/decisions.md), [`docs/operate.md`](docs/operate.md), and [`docs/verify.md`](docs/verify.md) when relevant to the task.
- Treat the source code and tests as evidence of what is currently implemented. Design plans and examples may describe intended or illustrative structure, not existing functionality.
- Keep [`docs/agentic-workflow.md`](docs/agentic-workflow.md) current for meaningful AI-assisted work.

## Project boundaries

- This project is a local-first asynchronous document-processing workflow. Preserve traceability across intake, processing, audit, ledger, and results.
- Keep the implementation a modular monolith with a separate worker and filesystem-backed state unless the user explicitly changes scope.
- Classification and extraction are deterministic local mocks. Do not introduce a real LLM call, external service, cloud storage client, database, or queue broker without an explicit scope change.
- Resolve input files only beneath the configured local input root. Preserve path-containment, symlink, file-type, integrity, and configurable per-document and aggregate size protections.
- A caller-provided `document_type` is not a substitute for classification. Extraction fields must follow the classified type and its registered schema.
- Keep synthetic fixture data synthetic. Do not log secrets, unrestricted document contents, or unnecessary personal data; treat prompts, simulated responses, and audit records as potentially sensitive.
- Preserve the documented distinction between technical processing failures and business validation findings.

## How to make changes

1. Trace the relevant code, tests, and documented contract before editing. Search for existing helpers and patterns before adding new abstractions.
2. Make a precise, complete change that addresses the request without unrelated cleanup. Preserve established behavior unless an intentional behavior change is requested.
3. Keep types, validation, errors, and state transitions explicit. Do not silently hide failures or report success after an unsuccessful persistence or audit operation.
4. Update directly related documentation and keep the OpenAPI contract synchronized with API behavior when either changes.
5. Add or adjust focused tests for behavior changes, including relevant failure and security boundaries.
6. Run the smallest relevant configured verification command, then broader checks only if needed. Inspect the final diff and report exactly what was and was not verified.

## Working and recording with agents

- Break work into independent, reviewable steps only when that helps the task. Avoid delegation for a simple, continuous change.
- Give any delegated work a bounded objective and review its result before integrating it.
- Record meaningful AI-assisted work in [`docs/agentic-workflow.md`](docs/agentic-workflow.md): the ask and output, agent/tools, decomposition, representative steering and constraints, interventions/decisions, review/verification, and changed paths.
- Keep workflow entries concise. Summarize prompts rather than copying full conversations, distinguish paraphrases from exact quotes, and never claim checks passed unless they were run.
