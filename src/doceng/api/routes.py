import json
import os
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Request, status
from fastapi.responses import JSONResponse

from doceng.api.dependencies import get_request_service
from doceng.api.schemas import (
    AcceptedResponse,
    ApiError,
    DocumentResult,
    DocumentStatusResponse,
    ErrorResponse,
    HealthResponse,
    OperationalDiagnostics,
    QueueDiagnostics,
    ReadinessResponse,
    RequestResultResponse,
    RequestStatusResponse,
    RuntimeConfiguration,
    SubmissionEnvelope,
)
from doceng.application.request_service import DocumentRequestService
from doceng.domain.errors import DomainOutcome
from doceng.domain.models import QueueEntryState

router = APIRouter()


def _worker_status(settings: Any) -> tuple[str, float | None]:
    heartbeat = settings.data_root / "worker" / "heartbeat.json"
    if not heartbeat.exists():
        return "missing", None
    try:
        payload = json.loads(heartbeat.read_text(encoding="utf-8"))
        timestamp = datetime.fromisoformat(payload["timestamp"])
        if timestamp.tzinfo is None:
            timestamp = timestamp.replace(tzinfo=UTC)
        timestamp = timestamp.astimezone(UTC)
        age = max(0.0, (datetime.now(UTC) - timestamp).total_seconds())
        threshold = max(30.0, settings.worker_poll_interval_seconds * 10)
        return ("running" if age <= threshold else "stale"), age
    except (KeyError, TypeError, ValueError, json.JSONDecodeError, OSError):
        return "stale", None


def _recovery_event_count(data_root: Path) -> int:
    audit_root = data_root / "audit"
    if not audit_root.exists():
        return 0
    count = 0
    for path in audit_root.glob("*.jsonl"):
        try:
            for line in path.read_text(encoding="utf-8").splitlines():
                event = json.loads(line)
                event_type = str(event.get("event_type", ""))
                if "recovery" in event_type or "retry" in event_type:
                    count += 1
        except (json.JSONDecodeError, OSError):
            continue
    return count


@router.get(
    "/health",
    response_model=HealthResponse,
    summary="Basic application health",
)
async def health() -> HealthResponse:
    return HealthResponse(status="ok", service="doceng")


@router.get(
    "/ready",
    response_model=ReadinessResponse,
    responses={503: {"model": ReadinessResponse}},
    summary="Worker and pipeline readiness",
)
async def readiness(request: Request) -> JSONResponse:
    settings = request.app.state.settings
    service: DocumentRequestService = request.app.state.document_request_service
    try:
        service.queue_diagnostics()
        queue_available = True
    except Exception:
        queue_available = False
    data_available = settings.data_root.is_dir() and os.access(
        settings.data_root, os.W_OK
    )
    input_available = settings.input_root.is_dir() and os.access(
        settings.input_root, os.R_OK
    )
    worker_status, _ = _worker_status(settings)
    ready = (
        queue_available
        and data_available
        and input_available
        and worker_status == "running"
    )
    payload = ReadinessResponse(
        status="ready" if ready else "not_ready",
        worker_status=worker_status,
        queue_available=queue_available,
        persistence_available=data_available,
        input_available=input_available,
    )
    return JSONResponse(
        status_code=200 if ready else 503,
        content=payload.model_dump(mode="json"),
    )


@router.get(
    "/v1/diagnostics",
    response_model=OperationalDiagnostics,
    summary="Safe operational diagnostics",
)
async def diagnostics(request: Request) -> OperationalDiagnostics:
    settings = request.app.state.settings
    service: DocumentRequestService = request.app.state.document_request_service
    entries = service.queue_diagnostics()
    counts = {
        state: sum(1 for entry in entries if entry.state is state)
        for state in QueueEntryState
    }
    pending = counts[QueueEntryState.PENDING]
    worker_status, heartbeat_age = _worker_status(settings)
    return OperationalDiagnostics(
        worker_status=worker_status,
        worker_heartbeat_age_seconds=heartbeat_age,
        queue=QueueDiagnostics(
            capacity=settings.max_queue_capacity,
            pending=pending,
            processing=counts[QueueEntryState.PROCESSING],
            completed=counts[QueueEntryState.COMPLETED],
            dead_letter=counts[QueueEntryState.DEAD_LETTER],
            remaining_capacity=max(
                0,
                settings.max_queue_capacity
                - pending
                - counts[QueueEntryState.PROCESSING],
            ),
        ),
        pending_requests=pending,
        processing_failures=(
            counts[QueueEntryState.DEAD_LETTER] + service.processing_failure_count()
        ),
        recovery_events=_recovery_event_count(settings.data_root),
        rate_limit={
            "requests": settings.rate_limit_requests,
            "window_seconds": settings.rate_limit_window_seconds,
        },
        runtime=RuntimeConfiguration(
            max_document_size_bytes=settings.max_document_size_bytes,
            max_request_size_bytes=settings.max_request_size_bytes,
            max_documents=settings.max_documents,
            max_queue_capacity=settings.max_queue_capacity,
            max_processing_attempts=settings.max_processing_attempts,
            processing_stale_threshold_seconds=(
                settings.processing_stale_threshold_seconds
            ),
            worker_poll_interval_seconds=settings.worker_poll_interval_seconds,
            rate_limit_requests=settings.rate_limit_requests,
            rate_limit_window_seconds=settings.rate_limit_window_seconds,
            log_level=settings.log_level,
        ),
    )


def _api_error(error: DomainOutcome) -> ApiError:
    kind = error.kind.value
    category = (
        "technical"
        if kind == "technical_failure"
        else "business_validation"
        if kind == "business_validation_failure"
        else "review"
        if kind == "review_required"
        else "failure"
    )
    return ApiError(
        code=error.code,
        category=category,
        message=error.message,
        retryable=error.retryable,
    )


@router.post(
    "/v1/document-requests",
    status_code=status.HTTP_202_ACCEPTED,
    response_model=AcceptedResponse,
    responses={
        status.HTTP_202_ACCEPTED: {
            "description": "Accepted into the bounded filesystem request queue."
        },
        status.HTTP_409_CONFLICT: {
            "model": ErrorResponse,
            "description": "The trace ID is already in use.",
        },
        422: {
            "model": ErrorResponse,
            "description": (
                "The request does not match the contract, or the source is unsupported."
            ),
        },
        status.HTTP_429_TOO_MANY_REQUESTS: {
            "model": ErrorResponse,
            "description": "The requestor exceeded the configured submission limit.",
            "headers": {
                "RateLimit-Limit": {
                    "description": "Maximum submissions allowed in the window.",
                    "schema": {"type": "integer"},
                },
                "RateLimit-Remaining": {
                    "description": "Submissions remaining in the current window.",
                    "schema": {"type": "integer"},
                },
                "RateLimit-Reset": {
                    "description": (
                        "Seconds until the oldest counted submission expires."
                    ),
                    "schema": {"type": "integer"},
                },
                "Retry-After": {
                    "description": "Seconds to wait before retrying.",
                    "schema": {"type": "integer"},
                },
            },
        },
        status.HTTP_503_SERVICE_UNAVAILABLE: {
            "model": ErrorResponse,
            "description": "The filesystem request queue is at capacity.",
        },
    },
    summary="Submit a document request",
    description=(
        "Requires trace-id and requestor-id headers. Accepted requests are queued "
        "on the configured filesystem for worker processing."
    ),
)
async def submit_document_request(
    envelope: SubmissionEnvelope,
    trace_id: Annotated[UUID, Header(alias="trace-id")],
    requestor_id: Annotated[
        str, Header(alias="requestor-id", min_length=1, max_length=128)
    ],
    service: Annotated[DocumentRequestService, Depends(get_request_service)],
) -> AcceptedResponse:
    request = service.submit(
        trace_id=trace_id,
        requestor_id=requestor_id,
        submission=envelope.model_dump(mode="json"),
    )
    return AcceptedResponse(
        trace_id=request.trace_id,
        status=request.status,
        status_url=f"/v1/document-requests/{trace_id}/status",
        result_url=f"/v1/document-requests/{trace_id}/result",
    )


@router.get(
    "/v1/document-requests/{trace_id}",
    response_model=RequestStatusResponse,
    responses={
        status.HTTP_404_NOT_FOUND: {
            "model": ErrorResponse,
            "description": "No request exists for this trace ID.",
        },
        422: {
            "model": ErrorResponse,
            "description": "The trace ID is not a UUID.",
        },
    },
    summary="Get request status",
    description="Returns request-level and per-document processing state.",
)
@router.get(
    "/v1/document-requests/{trace_id}/status",
    response_model=RequestStatusResponse,
    responses={
        status.HTTP_404_NOT_FOUND: {
            "model": ErrorResponse,
            "description": "No request exists for this trace ID.",
        },
        422: {
            "model": ErrorResponse,
            "description": "The trace ID is not a UUID.",
        },
    },
    summary="Get request status",
    description="Returns request-level and per-document processing state.",
)
async def get_request_status(
    trace_id: UUID,
    service: Annotated[DocumentRequestService, Depends(get_request_service)],
) -> RequestStatusResponse:
    request = service.get_status(trace_id)
    return RequestStatusResponse(
        trace_id=request.trace_id,
        status=request.status,
        documents=[
            DocumentStatusResponse(
                document_id=document.document_id,
                status=document.status,
                errors=[_api_error(error) for error in document.errors],
            )
            for document in request.documents
        ],
        errors=[_api_error(error) for error in request.errors],
    )


@router.get(
    "/v1/document-requests/{trace_id}/result",
    response_model=RequestResultResponse,
    responses={
        status.HTTP_404_NOT_FOUND: {
            "model": ErrorResponse,
            "description": "No result exists for this trace ID.",
        },
        422: {
            "model": ErrorResponse,
            "description": "The trace ID is not a UUID.",
        },
    },
    summary="Get request result",
    description=(
        "Returns the submitted envelope with extracted_info and errors added "
        "to each document, plus request-level errors."
    ),
)
async def get_request_result(
    trace_id: UUID,
    service: Annotated[DocumentRequestService, Depends(get_request_service)],
) -> RequestResultResponse:
    result = service.get_result(trace_id)
    request = service.get_status(trace_id)
    submission: dict[str, Any] = request.submission
    results_by_document = {
        document.document_id: document for document in result.documents
    }
    return RequestResultResponse(
        trace_id=request.trace_id,
        requestor_id=request.requestor_id,
        documents=[
            DocumentResult.model_validate(
                {
                    **document,
                    "extracted_info": (
                        results_by_document[document["document_id"]].extracted_info
                        if document["document_id"] in results_by_document
                        else {}
                    ),
                    "errors": [
                        _api_error(error)
                        for error in (
                            results_by_document[document["document_id"]].errors
                            if document["document_id"] in results_by_document
                            else ()
                        )
                    ],
                }
            )
            for document in submission["documents"]
        ],
        additional_info=result.additional_info,
        errors=[_api_error(error) for error in result.errors],
    )
