from fastapi import FastAPI

from doceng.api.main import create_app as create_api_app
from doceng.application.request_service import DocumentRequestService
from doceng.config import Settings
from doceng.infrastructure.filesystem import (
    FilesystemAuditWriter,
    FilesystemJobQueue,
    FilesystemJobRepository,
    FilesystemResultStore,
)


def create_app(
    settings: Settings | None = None,
    request_service: DocumentRequestService | None = None,
) -> FastAPI:
    app_settings = settings or Settings()
    service = request_service
    if service is None:
        service = DocumentRequestService(
            repository=FilesystemJobRepository(app_settings.data_root),
            queue=FilesystemJobQueue(
                app_settings.data_root,
                app_settings.max_queue_capacity,
            ),
            result_store=FilesystemResultStore(app_settings.data_root),
            audit_writer=FilesystemAuditWriter(app_settings.data_root),
        )
    return create_api_app(app_settings, service)


app = create_app()
