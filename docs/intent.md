# Intent

## Problem statement
Build a local-first asynchronous document processing workflow that accepts one or more document references, verifies files, classifies them, selects extraction fields, simulates extraction, validates results and allows clients to poll progress/results.

## Intended users
- Developers and assessors evaluating a compact AI-engineering workflow.
- API clients submitting document-processing requests and polling outcomes.

## Assumptions
- Python 3.11+ and local filesystem are available.
- Documents are placed under a configured input directory.
- Requests use a client-supplied UUID `trace_id` unique across retained requests.
- Sample data is synthetic. Classification and extraction are deterministic mocks; no real LLM is called.
- Local single-worker execution is sufficient for the exercise.
- Solution is a monolithic implementation, however while productionizing it will be converted to Microservices architecture
- Extraction schemas/fields are predefined, in addition to the business/ai rules that needs to be run after extraction


## Constraints
- Approximately three-hour implementation.
- No database, queue broker, cloud credentials, S3/GCS clients, external API or real model call.
- Per-document and aggregate file size limits must be configurable and enforced.
- Contract should be extensible to cloud storage kinds.

## In scope
- Accept document-processing requests through a REST API.
- Accept multiple documents within a single request (`documents[]`), and `additional_info` to get any metadata info
- Each request is related to one application - included in the `additional_info`
- Resolve document references against a configured local input directory and prevent path traversal and unauthorised file system access
- Enforce per document and total document size limits
- Consumers will submit requests to an endpoint (receive 202 accepted), poll a `status` endpoint, use `results` endpoint to get the results back
- Ledger system stores the state of the processing,  and audit store the full llm history audit for any future purposes
- Only matching document_type with ai classified document_type would get the extracted results


## Out of scope
- S3/GCS connection implementation, upload UI, production auth/multi-tenancy, distributed queue, horizontal worker scaling, real LLM inference, immutable/compliance-grade audit service.
- Not integrating with external databases, or warehouses

## Success criteria
- OpenAPI request/response contract; unique trace ID; traceability in logs, ledger, audit, queue and results.
- Multi-document submission with `additional_info`.
- Safe file verification, content/MIME/extension checks, parser/integrity verification and size controls.
- Classification before extraction and field selection based on classified type.
- Mock invocation audit with prompts, simulated responses and token estimates.
- End-to-end local API/worker/result workflow and automated tests.
