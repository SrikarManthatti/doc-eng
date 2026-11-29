import json
import os
import tempfile
from dataclasses import asdict
from datetime import datetime
from fcntl import LOCK_EX, flock
from pathlib import Path
from threading import Lock
from typing import Any
from uuid import UUID

from doceng.domain.enums import (
    DocumentStatus,
    DocumentType,
    ProcessingOutcomeKind,
    RequestStatus,
    StorageType,
    ValidationSeverity,
)
from doceng.domain.errors import (
    BusinessValidationFailure,
    DomainFailure,
    DomainOutcome,
    ReviewRequiredOutcome,
    TechnicalFailure,
    ValidationIssue,
)
from doceng.domain.models import (
    AuditEvent,
    ClassificationOutcome,
    DocumentProcessingRecord,
    DocumentReference,
    ProcessingRecord,
    ProcessingRequest,
    ProcessingResult,
    StorageReference,
)


def _json_value(value: Any) -> Any:
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, UUID):
        return str(value)
    if hasattr(value, "value"):
        return value.value
    if isinstance(value, tuple | list):
        return [_json_value(item) for item in value]
    if isinstance(value, dict):
        return {key: _json_value(item) for key, item in value.items()}
    if hasattr(value, "__dataclass_fields__"):
        return {key: _json_value(item) for key, item in asdict(value).items()}
    return value


def _write_json_atomic(
    path: Path,
    payload: dict[str, Any],
    temporary_root: Path,
) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary_root.mkdir(parents=True, exist_ok=True)
    temporary_directory = (
        temporary_root
        if os.stat(temporary_root).st_dev == os.stat(path.parent).st_dev
        else path.parent
    )
    temporary_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=temporary_directory,
            prefix=".write-",
            suffix=".tmp",
            delete=False,
        ) as temporary:
            temporary_path = Path(temporary.name)
            json.dump(payload, temporary, ensure_ascii=False, separators=(",", ":"))
            temporary.flush()
            os.fsync(temporary.fileno())
        os.replace(temporary_path, path)
        _fsync_directory(path.parent)
    finally:
        if temporary_path is not None:
            temporary_path.unlink(missing_ok=True)


def _create_json_exclusive(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=path.parent,
            prefix=".create-",
            suffix=".tmp",
            delete=False,
        ) as temporary:
            temporary_path = Path(temporary.name)
            json.dump(payload, temporary, ensure_ascii=False, separators=(",", ":"))
            temporary.flush()
            os.fsync(temporary.fileno())
        os.link(temporary_path, path)
        _fsync_directory(path.parent)
    finally:
        if temporary_path is not None:
            temporary_path.unlink(missing_ok=True)


def _fsync_directory(path: Path) -> None:
    descriptor = os.open(path, os.O_RDONLY)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def _outcome_to_dict(outcome: DomainOutcome) -> dict[str, Any]:
    result: dict[str, Any] = {
        "kind": outcome.kind.value,
        "code": outcome.code,
        "message": outcome.message,
        "retryable": outcome.retryable,
        "details": outcome.details,
    }
    if isinstance(outcome, BusinessValidationFailure):
        result["issues"] = [_json_value(issue) for issue in outcome.issues]
    elif isinstance(outcome, ReviewRequiredOutcome):
        result["findings"] = [_json_value(issue) for issue in outcome.findings]
    return result


def _outcome_from_dict(value: dict[str, Any]) -> DomainOutcome:
    kind = ProcessingOutcomeKind(value["kind"])
    if kind is ProcessingOutcomeKind.BUSINESS_VALIDATION_FAILURE:
        return BusinessValidationFailure(
            code=value["code"],
            message=value["message"],
            issues=tuple(
                ValidationIssue(
                    code=issue["code"],
                    message=issue["message"],
                    location=tuple(issue.get("location", ())),
                    severity=ValidationSeverity(issue["severity"]),
                )
                for issue in value.get("issues", ())
            ),
            retryable=value["retryable"],
            details=value.get("details"),
        )
    if kind is ProcessingOutcomeKind.REVIEW_REQUIRED:
        return ReviewRequiredOutcome(
            code=value["code"],
            message=value["message"],
            findings=tuple(
                ValidationIssue(
                    code=issue["code"],
                    message=issue["message"],
                    location=tuple(issue.get("location", ())),
                    severity=ValidationSeverity(issue["severity"]),
                )
                for issue in value.get("findings", ())
            ),
            retryable=value["retryable"],
            details=value.get("details"),
        )
    if kind is ProcessingOutcomeKind.TECHNICAL_FAILURE:
        return TechnicalFailure(
            code=value["code"],
            message=value["message"],
            retryable=value["retryable"],
            details=value.get("details"),
        )
    return DomainFailure(
        kind=kind,
        code=value["code"],
        message=value["message"],
        retryable=value["retryable"],
        details=value.get("details"),
    )


def _document_to_dict(document: DocumentProcessingRecord) -> dict[str, Any]:
    return {
        "document_id": document.document_id,
        "declared_type": document.declared_type.value,
        "status": document.status.value,
        "classification": (
            {
                "document_type_ai": document.classification.document_type_ai.value,
                "confidence": document.classification.confidence,
                "metadata": document.classification.metadata,
            }
            if document.classification is not None
            else None
        ),
        "extracted_info": document.extracted_info,
        "outcome_kind": document.outcome_kind.value,
        "errors": [_outcome_to_dict(error) for error in document.errors],
    }


def _document_from_dict(value: dict[str, Any]) -> DocumentProcessingRecord:
    classification = value.get("classification")
    return DocumentProcessingRecord(
        document_id=value["document_id"],
        declared_type=DocumentType(value["declared_type"]),
        status=DocumentStatus(value["status"]),
        classification=(
            ClassificationOutcome(
                document_type_ai=DocumentType(classification["document_type_ai"]),
                confidence=classification["confidence"],
                metadata=classification.get("metadata", {}),
            )
            if classification is not None
            else None
        ),
        extracted_info=value.get("extracted_info", {}),
        outcome_kind=ProcessingOutcomeKind(value["outcome_kind"]),
        errors=tuple(_outcome_from_dict(error) for error in value.get("errors", ())),
    )


def _record_to_dict(record: ProcessingRecord) -> dict[str, Any]:
    return {
        "trace_id": str(record.trace_id),
        "requestor_id": record.requestor_id,
        "request": {
            "trace_id": str(record.request.trace_id),
            "requestor_id": record.request.requestor_id,
            "documents": [
                {
                    "document_id": item.document_id,
                    "storage": {
                        "storage_type": item.storage.storage_type.value,
                        "path": item.storage.path,
                        "file_name": item.storage.file_name,
                        "content_type": item.storage.content_type,
                    },
                    "declared_type": item.declared_type.value,
                }
                for item in record.request.documents
            ],
            "additional_info": record.request.additional_info,
        },
        "status": record.status.value,
        "documents": [_document_to_dict(item) for item in record.documents],
        "attempt_count": record.attempt_count,
        "created_at": _json_value(record.created_at),
        "updated_at": _json_value(record.updated_at),
        "outcome_kind": record.outcome_kind.value,
        "errors": [_outcome_to_dict(error) for error in record.errors],
    }


def _record_from_dict(value: dict[str, Any]) -> ProcessingRecord:
    request_value = value["request"]
    references = tuple(
        DocumentReference(
            document_id=item["document_id"],
            storage=StorageReference(
                storage_type=StorageType(item["storage"]["storage_type"]),
                path=item["storage"]["path"],
                file_name=item["storage"].get("file_name"),
                content_type=item["storage"].get("content_type"),
            ),
            declared_type=DocumentType(item["declared_type"]),
        )
        for item in request_value["documents"]
    )
    return ProcessingRecord(
        trace_id=UUID(value["trace_id"]),
        requestor_id=value["requestor_id"],
        request=ProcessingRequest(
            trace_id=UUID(request_value["trace_id"]),
            requestor_id=request_value["requestor_id"],
            documents=references,
            additional_info=request_value.get("additional_info", {}),
        ),
        status=RequestStatus(value["status"]),
        documents=tuple(_document_from_dict(item) for item in value["documents"]),
        attempt_count=value["attempt_count"],
        created_at=(
            datetime.fromisoformat(value["created_at"])
            if value.get("created_at")
            else None
        ),
        updated_at=(
            datetime.fromisoformat(value["updated_at"])
            if value.get("updated_at")
            else None
        ),
        outcome_kind=ProcessingOutcomeKind(value["outcome_kind"]),
        errors=tuple(_outcome_from_dict(error) for error in value.get("errors", ())),
    )


def _result_to_dict(result: ProcessingResult) -> dict[str, Any]:
    return {
        "trace_id": str(result.trace_id),
        "requestor_id": result.requestor_id,
        "documents": [_document_to_dict(item) for item in result.documents],
        "additional_info": result.additional_info,
        "outcome_kind": result.outcome_kind.value,
        "errors": [_outcome_to_dict(error) for error in result.errors],
    }


def _result_from_dict(value: dict[str, Any]) -> ProcessingResult:
    return ProcessingResult(
        trace_id=UUID(value["trace_id"]),
        requestor_id=value["requestor_id"],
        documents=tuple(_document_from_dict(item) for item in value["documents"]),
        additional_info=value.get("additional_info", {}),
        outcome_kind=ProcessingOutcomeKind(value["outcome_kind"]),
        errors=tuple(_outcome_from_dict(error) for error in value.get("errors", ())),
    )


class FilesystemJobRepository:
    def __init__(self, data_root: Path) -> None:
        self._root = data_root / "ledger"
        self._tmp = data_root / "tmp"
        self._lock = Lock()

    def _path(self, trace_id: UUID) -> Path:
        return self._root / f"{trace_id}.json"

    def get(self, trace_id: UUID) -> ProcessingRecord | None:
        path = self._path(trace_id)
        if not path.exists():
            return None
        return _record_from_dict(json.loads(path.read_text(encoding="utf-8")))

    def save(self, record: ProcessingRecord) -> None:
        with self._lock:
            _create_json_exclusive(self._path(record.trace_id), _record_to_dict(record))

    def update(self, record: ProcessingRecord) -> None:
        with self._lock:
            path = self._path(record.trace_id)
            if not path.exists():
                raise FileNotFoundError(
                    f"ledger record does not exist: {record.trace_id}"
                )
            _write_json_atomic(path, _record_to_dict(record), self._tmp)

    def delete(self, trace_id: UUID) -> None:
        self._path(trace_id).unlink(missing_ok=True)


class FilesystemJobQueue:
    def __init__(self, data_root: Path, capacity: int) -> None:
        if capacity < 1:
            raise ValueError("capacity must be positive")
        self._root = data_root / "queue"
        self._capacity = capacity
        self._lock = Lock()
        for directory in ("pending", "processing", "completed", "dead-letter"):
            (self._root / directory).mkdir(parents=True, exist_ok=True)

    def try_enqueue(self, trace_id: UUID) -> bool:
        with self._lock:
            pending = self._root / "pending"
            if len(tuple(pending.glob("*.json"))) >= self._capacity:
                return False
            path = pending / f"{trace_id}.json"
            try:
                if any(
                    (self._root / directory / path.name).exists()
                    for directory in ("processing", "completed", "dead-letter")
                ):
                    return False
                _create_json_exclusive(path, {"trace_id": str(trace_id)})
            except FileExistsError:
                return False
            return True

    def claim_next(self) -> UUID | None:
        pending = self._root / "pending"
        processing = self._root / "processing"
        for source in sorted(pending.glob("*.json")):
            destination = processing / source.name
            try:
                os.rename(source, destination)
            except FileNotFoundError:
                continue
            _fsync_directory(pending)
            _fsync_directory(processing)
            return UUID(destination.stem)
        return None

    def complete(self, trace_id: UUID) -> None:
        self._move(trace_id, "processing", "completed")

    def dead_letter(self, trace_id: UUID) -> None:
        self._move(trace_id, "processing", "dead-letter")

    def cancel(self, trace_id: UUID) -> None:
        (self._root / "pending" / f"{trace_id}.json").unlink(missing_ok=True)

    def _move(self, trace_id: UUID, source: str, destination: str) -> None:
        os.replace(
            self._root / source / f"{trace_id}.json",
            self._root / destination / f"{trace_id}.json",
        )
        _fsync_directory(self._root / source)
        _fsync_directory(self._root / destination)


class FilesystemResultStore:
    def __init__(self, data_root: Path) -> None:
        self._root = data_root / "results"
        self._tmp = data_root / "tmp"

    def get(self, trace_id: UUID) -> ProcessingResult | None:
        path = self._root / f"{trace_id}.json"
        if not path.exists():
            return None
        return _result_from_dict(json.loads(path.read_text(encoding="utf-8")))

    def save(self, result: ProcessingResult) -> None:
        _write_json_atomic(
            self._root / f"{result.trace_id}.json",
            _result_to_dict(result),
            self._tmp,
        )

    def delete(self, trace_id: UUID) -> None:
        (self._root / f"{trace_id}.json").unlink(missing_ok=True)


class FilesystemAuditWriter:
    def __init__(self, data_root: Path) -> None:
        self._root = data_root / "audit"
        self._lock = Lock()

    def write(self, event: AuditEvent) -> None:
        self._root.mkdir(mode=0o700, parents=True, exist_ok=True)
        path = self._root / f"{event.trace_id}.jsonl"
        line = (
            json.dumps(_json_value(event), ensure_ascii=False, separators=(",", ":"))
            + "\n"
        ).encode("utf-8")
        with self._lock:
            descriptor = os.open(path, os.O_APPEND | os.O_CREAT | os.O_WRONLY, 0o600)
            try:
                flock(descriptor, LOCK_EX)
                offset = 0
                while offset < len(line):
                    offset += os.write(descriptor, line[offset:])
                os.fsync(descriptor)
                _fsync_directory(self._root)
            finally:
                os.close(descriptor)
