from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Header, status

from doceng.api.schemas import (
    AcceptedResponse,
    ErrorResponse,
    RequestResultResponse,
    RequestStatusResponse,
    SubmissionEnvelope,
)

router = APIRouter()


class ApiException(Exception):
    def __init__(
        self,
        *,
        status_code: int,
        code: str,
        category: str,
        message: str,
        retryable: bool,
    ) -> None:
        self.status_code = status_code
        self.code = code
        self.category = category
        self.message = message
        self.retryable = retryable


def _workflow_unavailable() -> ApiException:
    return ApiException(
        status_code=status.HTTP_501_NOT_IMPLEMENTED,
        code="WORKFLOW_NOT_IMPLEMENTED",
        category="not_implemented",
        message="Document processing is not available in this scaffold.",
        retryable=False,
    )


@router.post(
    "/v1/document-requests",
    status_code=status.HTTP_202_ACCEPTED,
    response_model=AcceptedResponse,
    responses={
        status.HTTP_202_ACCEPTED: {
            "description": "Accepted after durable intake writes complete."
        },
        status.HTTP_409_CONFLICT: {
            "model": ErrorResponse,
            "description": "The trace ID is already in use.",
        },
        422: {
            "model": ErrorResponse,
            "description": (
                "The request does not match the contract or uses an unsupported source."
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
        status.HTTP_501_NOT_IMPLEMENTED: {
            "model": ErrorResponse,
            "description": "The document-processing workflow is not implemented.",
        },
        status.HTTP_503_SERVICE_UNAVAILABLE: {
            "model": ErrorResponse,
            "description": "A required persistence component is unavailable.",
        },
    },
    summary="Submit a document request",
    description=(
        "Requires trace-id and requestor-id headers. The initial scaffold validates "
        "the contract but does not yet persist or process submissions."
    ),
)
async def submit_document_request(
    envelope: SubmissionEnvelope,
    trace_id: Annotated[UUID, Header(alias="trace-id")],
    requestor_id: Annotated[
        str, Header(alias="requestor-id", min_length=1, max_length=128)
    ],
) -> AcceptedResponse:
    raise _workflow_unavailable()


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
        status.HTTP_501_NOT_IMPLEMENTED: {
            "model": ErrorResponse,
            "description": "The request status store is not implemented.",
        },
    },
    summary="Get request status",
    description="Returns request-level and per-document processing state.",
)
async def get_request_status(trace_id: UUID) -> RequestStatusResponse:
    raise _workflow_unavailable()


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
        status.HTTP_501_NOT_IMPLEMENTED: {
            "model": ErrorResponse,
            "description": "The request result store is not implemented.",
        },
    },
    summary="Get request result",
    description=(
        "Returns the submitted envelope with extracted_info and errors added "
        "to each document, plus request-level errors."
    ),
)
async def get_request_result(trace_id: UUID) -> RequestResultResponse:
    raise _workflow_unavailable()
