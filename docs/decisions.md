# Scaffold decisions

| Decision | Choice | Reason |
| --- | --- | --- |
| Python package | `doceng` | Matches the existing source package and repository name. |
| Request identity | Required `trace-id` UUID header | Explicitly selected for the initial API contract; returned in response bodies and used in polling paths. |
| Originator identity | Required `requestor-id` header | Explicitly selected as the per-originator rate-limit key; it is not authentication. |
| Rate limiting | Configurable in-memory sliding window; defaults to 5 requests per 60 seconds | Meets the scaffold requirement without a service dependency. It is process-local. |
| Request envelope | JSON contains `documents` and optional `additional_info` | Keeps caller context open-ended while preserving the design's optional metadata. |
| Document types | `payslips` and `invoice` | Initial values explicitly requested for the contract. |
| Storage types | `local_filesystem`, `s3`, and `gcs` | Preserve future-facing design values; only the contract is present at this stage. |
| Workflow behavior | Accept into a bounded in-memory queue and return `202`; keep requests `QUEUED` until a worker is implemented | Allows the API contract and intake behavior to be exercised without external services. This state is volatile and does not imply document processing. |

These are scaffold-level decisions. Any change to persistence, workflow, security,
or deployment boundaries must be reviewed against [design.md](design.md).