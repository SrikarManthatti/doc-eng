import json
import logging
from contextvars import ContextVar
from datetime import UTC, datetime
from typing import Any

trace_id_context: ContextVar[str | None] = ContextVar("trace_id", default=None)
requestor_id_context: ContextVar[str | None] = ContextVar("requestor_id", default=None)


class JsonLogFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        log_entry: dict[str, Any] = {
            "timestamp": datetime.now(UTC)
            .isoformat(timespec="milliseconds")
            .replace("+00:00", "Z"),
            "level": record.levelname,
            "logger": record.name,
            "component": getattr(record, "component", record.name),
            "message": record.getMessage(),
            "trace_id": getattr(record, "trace_id", trace_id_context.get()),
            "requestor_id": getattr(record, "requestor_id", requestor_id_context.get()),
            "document_id": getattr(record, "document_id", None),
        }
        for field in (
            "event",
            "stage",
            "method",
            "path",
            "status",
            "status_code",
            "outcome",
            "attempt",
            "category",
            "duration_seconds",
            "error_code",
            "error_type",
        ):
            if hasattr(record, field):
                log_entry[field] = getattr(record, field)
        if record.exc_info:
            log_entry["exception"] = self.formatException(record.exc_info)
        return json.dumps(log_entry)


def configure_logging(level: str) -> None:
    logger = logging.getLogger("doceng")
    logger.setLevel(level)
    logger.propagate = False

    if not logger.handlers:
        handler = logging.StreamHandler()
        handler.setFormatter(JsonLogFormatter())
        logger.addHandler(handler)
