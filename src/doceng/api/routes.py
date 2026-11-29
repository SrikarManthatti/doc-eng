from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, Header, status

from doceng.api.dependencies import get_request_service
from doceng.api.schemas import (
    AcceptedResponse,
    ApiError,
    DocumentResult,
    DocumentStatusResponse,
    ErrorResponse,
    RequestResultResponse,
    RequestStatusResponse,
    SubmissionEnvelope,
)
from doceng.application.request_service import DocumentRequestService
from doceng.domain.errors import DomainOutcome

router = APIRouter()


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
