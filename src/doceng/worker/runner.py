import json
import logging
import signal
import threading
from datetime import UTC, datetime
from typing import Any

from doceng.application.extraction_registry import ExtractionSchemaRegistry
from doceng.application.extraction_validation import ExtractionValidator
from doceng.application.mock_classifier import DeterministicMockClassifier
from doceng.application.mock_extractor import DeterministicMockExtractor
from doceng.application.processing_service import DocumentProcessingService
from doceng.config import Settings
from doceng.infrastructure.document_verification import LocalPdfDocumentVerifier
from doceng.infrastructure.filesystem import (
    FilesystemAuditWriter,
    FilesystemJobQueue,
    FilesystemJobRepository,
    FilesystemResultStore,
)


class WorkerJsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        entry: dict[str, Any] = {
            "timestamp": datetime.now(UTC)
            .isoformat(timespec="milliseconds")
            .replace("+00:00", "Z"),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
            "trace_id": getattr(record, "trace_id", None),
        }
        for field in (
            "event",
            "stage",
            "document_id",
            "attempt",
            "category",
            "status",
            "outcome",
            "duration_seconds",
            "error_code",
            "error_type",
        ):
            if hasattr(record, field):
                entry[field] = getattr(record, field)
        if record.exc_info:
            entry["exception"] = self.formatException(record.exc_info)
        return json.dumps(entry)


def configure_worker_logging(level: str) -> None:
    logger = logging.getLogger("doceng")
    logger.setLevel(level)
    logger.propagate = False
    if not logger.handlers:
        handler = logging.StreamHandler()
        handler.setFormatter(WorkerJsonFormatter())
        logger.addHandler(handler)


def write_worker_heartbeat(settings: Settings) -> None:
    directory = settings.data_root / "worker"
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / "heartbeat.json"
    temporary = directory / ".heartbeat.tmp"
    temporary.write_text(
        json.dumps(
            {
                "timestamp": datetime.now(UTC).isoformat().replace("+00:00", "Z"),
                "status": "running",
            }
        ),
        encoding="utf-8",
    )
    temporary.replace(path)


def create_worker(settings: Settings | None = None) -> DocumentProcessingService:
    worker_settings = settings or Settings()
    queue = FilesystemJobQueue(
        worker_settings.data_root,
        worker_settings.max_queue_capacity,
    )
    return DocumentProcessingService(
        repository=FilesystemJobRepository(worker_settings.data_root),
        queue=queue,
        result_store=FilesystemResultStore(worker_settings.data_root),
        audit_writer=FilesystemAuditWriter(worker_settings.data_root),
        verifier=LocalPdfDocumentVerifier(
            worker_settings.input_root,
            worker_settings.max_document_size_bytes,
        ),
        classifier=DeterministicMockClassifier(),
        max_attempts=worker_settings.max_processing_attempts,
        extractor=DeterministicMockExtractor(),
        document_type_registry=ExtractionSchemaRegistry(),
        extraction_validator=ExtractionValidator(),
        stale_processing_threshold_seconds=(
            worker_settings.processing_stale_threshold_seconds
        ),
    )


def main() -> None:
    settings = Settings()
    configure_worker_logging(settings.log_level)
    worker = create_worker(settings)
    stop_event = threading.Event()

    def request_shutdown(signum: int, frame: object) -> None:
        logging.getLogger("doceng.worker").info(
            "Worker shutdown requested",
            extra={"event": "worker_shutdown_requested", "signal": signum},
        )
        stop_event.set()

    signal.signal(signal.SIGINT, request_shutdown)
    signal.signal(signal.SIGTERM, request_shutdown)
    logging.getLogger("doceng.worker").info(
        "Worker started",
        extra={"event": "worker_started", "stage": "worker"},
    )
    worker.run(
        stop_event,
        settings.worker_poll_interval_seconds,
        heartbeat_callback=lambda: write_worker_heartbeat(settings),
    )


if __name__ == "__main__":
    main()
