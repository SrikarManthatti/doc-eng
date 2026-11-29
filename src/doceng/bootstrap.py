from fastapi import FastAPI

from doceng.api.main import create_app as create_api_app
from doceng.application.request_service import DocumentRequestService
from doceng.config import Settings
from doceng.infrastructure.memory import (
    InMemoryRequestQueue,
    InMemoryRequestRepository,
)


def create_app(
    settings: Settings | None = None,
    request_service: DocumentRequestService | None = None,
) -> FastAPI:
    app_settings = settings or Settings()
    service = request_service
    if service is None:
        service = DocumentRequestService(
            repository=InMemoryRequestRepository(),
            queue=InMemoryRequestQueue(app_settings.max_queue_capacity),
        )
    return create_api_app(app_settings, service)


app = create_app()
