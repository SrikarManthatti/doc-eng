from typing import cast

from fastapi import Request

from doceng.application.request_service import DocumentRequestService


def get_request_service(request: Request) -> DocumentRequestService:
    return cast(
        DocumentRequestService,
        request.app.state.document_request_service,
    )
