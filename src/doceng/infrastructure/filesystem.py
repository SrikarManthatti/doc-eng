import json
import logging
import os
import stat
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import asdict
from datetime import UTC, datetime
from fcntl import LOCK_EX, LOCK_UN, flock
from pathlib import Path
from threading import Lock
from typing import Any
from uuid import UUID

from doceng.application.ports import AuditWriter
from doceng.domain.enums import (
    ClassificationStatus,
    DocumentStatus,
    DocumentType,
    ProcessingOutcomeKind,
    RequestStatus,
    StorageType,
    ValidationSeverity,
)
from doceng.domain.errors import (
    BusinessValidationFailure,
    DocumentResolutionError,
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
    QueueEntry,
    QueueEntryState,
    StorageReference,
    VerificationOutcome,
)

logger = logging.getLogger("doceng")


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
                "document_type_ai": (
                    document.classification.document_type_ai.value
                    if document.classification.document_type_ai is not None
                    else None
                ),
                "confidence": document.classification.confidence,
                "status": document.classification.status.value,
                "findings": [
                    _json_value(item) for item in document.classification.findings
                ],
                "metadata": document.classification.metadata,
            }
            if document.classification is not None
            else None
        ),
        "extracted_info": document.extracted_info,
        "validation_findings": [
            _json_value(item) for item in document.validation_findings
        ],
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
                document_type_ai=(
                    DocumentType(classification["document_type_ai"])
                    if classification["document_type_ai"] is not None
                    else None
                ),
                confidence=classification["confidence"],
                status=ClassificationStatus(
                    classification.get("status", ClassificationStatus.CLASSIFIED)
                ),
                findings=tuple(
                    ValidationIssue(
                        code=item["code"],
                        message=item["message"],
                        location=tuple(item.get("location", ())),
                        severity=ValidationSeverity(
                            item.get("severity", ValidationSeverity.WARNING)
                        ),
                    )
                    for item in classification.get("findings", ())
                ),
                metadata=classification.get("metadata", {}),
            )
            if classification is not None
            else None
        ),
        extracted_info=value.get("extracted_info", {}),
        validation_findings=tuple(
            ValidationIssue(
                code=item["code"],
                message=item["message"],
                location=tuple(item.get("location", ())),
                severity=ValidationSeverity(
                    item.get("severity", ValidationSeverity.ERROR)
                ),
            )
            for item in value.get("validation_findings", ())
        ),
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
        "is_final": result.is_final,
    }


def _result_from_dict(value: dict[str, Any]) -> ProcessingResult:
    return ProcessingResult(
        trace_id=UUID(value["trace_id"]),
        requestor_id=value["requestor_id"],
        documents=tuple(_document_from_dict(item) for item in value["documents"]),
        additional_info=value.get("additional_info", {}),
        outcome_kind=ProcessingOutcomeKind(value["outcome_kind"]),
        errors=tuple(_outcome_from_dict(error) for error in value.get("errors", ())),
        is_final=value.get("is_final", False),
    )


class LocalFilesystemDocumentSource:
    def __init__(self, input_root: Path) -> None:
        self._root = input_root.resolve(strict=False)

    def resolve(self, reference: DocumentReference) -> dict[str, object]:
        if reference.storage.storage_type is not StorageType.LOCAL_FILESYSTEM:
            raise DocumentResolutionError(
                "only local_filesystem document sources are supported"
            )

        relative = Path(reference.storage.path)
        if (
            relative.is_absolute()
            or "\\" in reference.storage.path
            or ".." in relative.parts
            or "\0" in reference.storage.path
        ):
            raise DocumentResolutionError(
                "document path must be relative and contain no traversal"
            )

        candidate = self._root / relative
        try:
            resolved = candidate.resolve(strict=True)
        except (FileNotFoundError, RuntimeError):
            raise DocumentResolutionError("document file does not exist") from None

        if not resolved.is_relative_to(self._root):
            raise DocumentResolutionError(
                "document path escapes the configured input root"
            )

        current = self._root
        for part in relative.parts:
            current = current / part
            try:
                os.lstat(current)
            except FileNotFoundError:
                raise DocumentResolutionError("document file does not exist") from None
            if os.path.islink(current):
                raise DocumentResolutionError("document path contains a symbolic link")
            if os.path.basename(current) != part:
                raise DocumentResolutionError("invalid document path")
            if part != relative.parts[-1] and not os.path.isdir(current):
                raise DocumentResolutionError("document path is not a directory")

        try:
            file_stat = os.stat(resolved, follow_symlinks=False)
        except FileNotFoundError:
            raise DocumentResolutionError("document file does not exist") from None
        if not os.path.isfile(resolved) or not stat.S_ISREG(file_stat.st_mode):
            raise DocumentResolutionError("document source is not a regular file")

        return {
            "document_id": reference.document_id,
            "resolved": True,
            "path": str(resolved),
        }


class LocalFilesystemDocumentVerifier:
    _MIME_BY_EXTENSION = {
        ".pdf": "application/pdf",
        ".jpg": "image/jpeg",
        ".jpeg": "image/jpeg",
        ".png": "image/png",
        ".tif": "image/tiff",
        ".tiff": "image/tiff",
    }

    def __init__(
        self,
        input_root: Path,
        max_document_size_bytes: int,
        max_request_size_bytes: int,
        audit_writer: AuditWriter | None = None,
    ) -> None:
        if max_document_size_bytes < 1 or max_request_size_bytes < 1:
            raise ValueError("document size limits must be positive")
        self._source = LocalFilesystemDocumentSource(input_root)
        self._max_document_size_bytes = max_document_size_bytes
        self._max_request_size_bytes = max_request_size_bytes
        self._audit_writer = audit_writer

    def verify(
        self,
        reference: DocumentReference,
        trace_id: UUID | None = None,
    ) -> VerificationOutcome:
        try:
            resolved = self._source.resolve(reference)
        except DocumentResolutionError as exc:
            outcome = VerificationOutcome(
                document_id=reference.document_id,
                valid=False,
                error_code="document_resolution_failed",
                message=str(exc),
            )
            self._record_event(reference, trace_id, outcome)
            return outcome

        path = Path(str(resolved["path"]))
        extension = path.suffix.lower()
        size = path.stat(follow_symlinks=False).st_size
        mime_type = self._MIME_BY_EXTENSION.get(extension)
        if mime_type is None:
            outcome = VerificationOutcome(
                document_id=reference.document_id,
                valid=False,
                size_bytes=size,
                extension=extension or None,
                error_code="unsupported_type",
                message="The document extension or type is unsupported.",
            )
            self._record_event(reference, trace_id, outcome)
            return outcome
        if size > self._max_document_size_bytes:
            outcome = VerificationOutcome(
                document_id=reference.document_id,
                valid=False,
                mime_type=mime_type,
                size_bytes=size,
                extension=extension,
                error_code="document_size_exceeded",
                message=(
                    f"Document exceeds the {self._max_document_size_bytes}-byte "
                    "per-document limit."
                ),
            )
            self._record_event(reference, trace_id, outcome)
            return outcome

        supplied_mime = reference.storage.content_type
        supplied_name = reference.storage.file_name
        declared_mime = (
            supplied_mime.lower().split(";", 1)[0].strip() if supplied_mime else None
        )
        if declared_mime is not None and declared_mime != mime_type:
            outcome = VerificationOutcome(
                document_id=reference.document_id,
                valid=False,
                mime_type=mime_type,
                size_bytes=size,
                extension=extension,
                error_code="extension_content_mismatch",
                message="The declared MIME type does not match the file extension.",
            )
            self._record_event(reference, trace_id, outcome)
            return outcome
        if supplied_name:
            supplied_extension = Path(supplied_name).suffix.lower()
            if supplied_extension not in self._MIME_BY_EXTENSION or (
                self._MIME_BY_EXTENSION[supplied_extension] != mime_type
            ):
                outcome = VerificationOutcome(
                    document_id=reference.document_id,
                    valid=False,
                    mime_type=mime_type,
                    size_bytes=size,
                    extension=extension,
                    error_code="extension_content_mismatch",
                    message="The declared file name does not match the file content.",
                )
                self._record_event(reference, trace_id, outcome)
                return outcome

        try:
            with path.open("rb") as document:
                header = document.read(16)
                document.seek(max(0, size - 1024))
                tail = document.read()
        except OSError:
            outcome = VerificationOutcome(
                document_id=reference.document_id,
                valid=False,
                mime_type=mime_type,
                size_bytes=size,
                extension=extension,
                error_code="unreadable_file",
                message="The document could not be read.",
            )
            self._record_event(reference, trace_id, outcome)
            return outcome

        actual_mime = self._detect_mime(header)
        if actual_mime != mime_type:
            outcome = VerificationOutcome(
                document_id=reference.document_id,
                valid=False,
                mime_type=actual_mime,
                size_bytes=size,
                extension=extension,
                error_code="extension_content_mismatch",
                message="The file signature does not match the document extension.",
            )
            self._record_event(reference, trace_id, outcome)
            return outcome
        if not self._valid_structure(mime_type, header, tail):
            outcome = VerificationOutcome(
                document_id=reference.document_id,
                valid=False,
                mime_type=mime_type,
                size_bytes=size,
                extension=extension,
                error_code="corrupt_document",
                message="The document failed basic integrity checks.",
            )
            self._record_event(reference, trace_id, outcome)
            return outcome
        if mime_type == "application/pdf" and self._pdf_is_encrypted(header, tail):
            outcome = VerificationOutcome(
                document_id=reference.document_id,
                valid=False,
                mime_type=mime_type,
                size_bytes=size,
                extension=extension,
                error_code="encrypted_document",
                message="Encrypted or password-protected PDF documents are rejected.",
            )
            self._record_event(reference, trace_id, outcome)
            return outcome

        outcome = VerificationOutcome(
            document_id=reference.document_id,
            valid=True,
            mime_type=mime_type,
            size_bytes=size,
            extension=extension,
            metadata={"read_only": True},
        )
        self._record_event(reference, trace_id, outcome)
        return outcome

    def verify_many(
        self,
        references: tuple[DocumentReference, ...] | list[DocumentReference],
        trace_id: UUID | None = None,
    ) -> tuple[VerificationOutcome, ...]:
        if len(references) > 100:
            return tuple(
                VerificationOutcome(
                    document_id=reference.document_id,
                    valid=False,
                    error_code="document_list_limit_exceeded",
                    message="The request exceeds the 100-document list limit.",
                )
                for reference in references
            )

        outcomes = tuple(self.verify(reference, trace_id) for reference in references)
        valid_sizes = tuple(outcome.size_bytes for outcome in outcomes if outcome.valid)
        if sum(valid_sizes) > self._max_request_size_bytes:
            rejected = tuple(
                VerificationOutcome(
                    document_id=outcome.document_id,
                    valid=False,
                    mime_type=outcome.mime_type,
                    size_bytes=outcome.size_bytes,
                    extension=outcome.extension,
                    error_code="request_size_exceeded",
                    message=(
                        f"The request exceeds the "
                        f"{self._max_request_size_bytes}-byte aggregate limit."
                    ),
                )
                for outcome in outcomes
            )
            for reference, outcome in zip(references, rejected, strict=True):
                self._record_event(reference, trace_id, outcome)
            return rejected
        return outcomes

    @staticmethod
    def _detect_mime(header: bytes) -> str | None:
        if header.startswith(b"%PDF-"):
            return "application/pdf"
        if header.startswith(b"\xff\xd8\xff"):
            return "image/jpeg"
        if header.startswith(b"\x89PNG\r\n\x1a\n"):
            return "image/png"
        if header.startswith((b"II*\x00", b"MM\x00*")):
            return "image/tiff"
        return None

    @staticmethod
    def _valid_structure(mime_type: str, header: bytes, tail: bytes) -> bool:
        if mime_type == "application/pdf":
            return header.startswith(b"%PDF-") and b"%%EOF" in tail
        if mime_type == "image/jpeg":
            return header.startswith(b"\xff\xd8\xff") and tail.rstrip().endswith(
                b"\xff\xd9"
            )
        if mime_type == "image/png":
            return (
                header.startswith(b"\x89PNG\r\n\x1a\n")
                and b"IHDR" in header + tail
                and b"IEND" in tail
            )
        if mime_type == "image/tiff":
            return header.startswith((b"II*\x00", b"MM\x00*"))
        return False

    @staticmethod
    def _pdf_is_encrypted(header: bytes, tail: bytes) -> bool:
        return b"/Encrypt" in header + tail

    def _record_event(
        self,
        reference: DocumentReference,
        trace_id: UUID | None,
        outcome: VerificationOutcome,
    ) -> None:
        if trace_id is not None and self._audit_writer is not None:
            self._audit_writer.write(
                AuditEvent(
                    trace_id=trace_id,
                    event_type="document_verified",
                    timestamp=datetime.now(UTC),
                    outcome="success" if outcome.valid else "rejected",
                    document_id=reference.document_id,
                    stage="verification",
                    metadata={
                        "mime_type": outcome.mime_type,
                        "extension": outcome.extension,
                        "size_bytes": outcome.size_bytes,
                        "error_code": outcome.error_code,
                    },
                )
            )
        if outcome.valid:
            logger.info(
                "Document verification passed",
                extra={
                    "event": "document_verification",
                    "trace_id": str(trace_id) if trace_id else None,
                    "document_id": reference.document_id,
                    "component": "infrastructure.verification",
                    "stage": "verification",
                    "outcome": "success",
                },
            )
        else:
            logger.warning(
                "Document verification rejected",
                extra={
                    "event": "document_verification",
                    "trace_id": str(trace_id) if trace_id else None,
                    "document_id": reference.document_id,
                    "error_code": outcome.error_code,
                    "component": "infrastructure.verification",
                    "stage": "verification",
                    "outcome": "rejected",
                },
            )


LocalFilesystemVerifier = LocalFilesystemDocumentVerifier
FilesystemDocumentVerifier = LocalFilesystemDocumentVerifier
FilesystemDocumentSource = LocalFilesystemDocumentSource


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

    def list_all(self) -> tuple[ProcessingRecord, ...]:
        if not self._root.exists():
            return ()
        return tuple(
            _record_from_dict(json.loads(path.read_text(encoding="utf-8")))
            for path in sorted(self._root.glob("*.json"))
        )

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
        self._lock_path = self._root / ".queue.lock"

    @contextmanager
    def _exclusive(self) -> Iterator[None]:
        with self._lock:
            descriptor = os.open(self._lock_path, os.O_CREAT | os.O_RDWR, 0o600)
            try:
                flock(descriptor, LOCK_EX)
                yield
            finally:
                flock(descriptor, LOCK_UN)
                os.close(descriptor)

    def try_enqueue(self, trace_id: UUID) -> bool:
        with self._exclusive():
            pending = self._root / "pending"
            processing = self._root / "processing"
            if (
                len(tuple(pending.glob("*.json")))
                + len(tuple(processing.glob("*.json")))
                >= self._capacity
            ):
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

    def contains(self, trace_id: UUID) -> bool:
        name = f"{trace_id}.json"
        with self._exclusive():
            return any(
                (self._root / directory / name).exists()
                for directory in ("pending", "processing", "completed", "dead-letter")
            )

    def claim_next(self) -> UUID | None:
        with self._exclusive():
            pending = self._root / "pending"
            processing = self._root / "processing"
            for source in sorted(pending.glob("*.json")):
                destination = processing / source.name
                try:
                    os.rename(source, destination)
                except FileNotFoundError:
                    continue
                os.utime(destination, None)
                _fsync_directory(pending)
                _fsync_directory(processing)
                trace_id = UUID(destination.stem)
                logger.info(
                    "Filesystem queue claimed request",
                    extra={
                        "trace_id": str(trace_id),
                        "component": "infrastructure.queue",
                        "event": "queue_claimed",
                        "stage": "queue",
                        "outcome": "claimed",
                    },
                )
                return trace_id
            return None

    def complete(self, trace_id: UUID) -> None:
        self._settle(trace_id, "completed")

    def dead_letter(self, trace_id: UUID) -> None:
        self._settle(trace_id, "dead-letter")

    def cancel(self, trace_id: UUID) -> None:
        with self._exclusive():
            (self._root / "pending" / f"{trace_id}.json").unlink(missing_ok=True)

    def retry(self, trace_id: UUID) -> None:
        self._move(trace_id, "processing", "pending")

    def entries(self) -> tuple[QueueEntry, ...]:
        with self._exclusive():
            entries: list[QueueEntry] = []
            locations = (
                ("pending", QueueEntryState.PENDING),
                ("processing", QueueEntryState.PROCESSING),
                ("completed", QueueEntryState.COMPLETED),
                ("dead-letter", QueueEntryState.DEAD_LETTER),
            )
            for directory, state in locations:
                for path in sorted((self._root / directory).glob("*.json")):
                    entries.append(
                        QueueEntry(
                            trace_id=UUID(path.stem),
                            state=state,
                            modified_at=datetime.fromtimestamp(
                                path.stat().st_mtime,
                                UTC,
                            ),
                        )
                    )
            return tuple(entries)

    def _move(self, trace_id: UUID, source: str, destination: str) -> None:
        with self._exclusive():
            os.replace(
                self._root / source / f"{trace_id}.json",
                self._root / destination / f"{trace_id}.json",
            )
            _fsync_directory(self._root / source)
            _fsync_directory(self._root / destination)

    def _settle(self, trace_id: UUID, destination: str) -> None:
        with self._exclusive():
            target = self._root / destination / f"{trace_id}.json"
            if target.exists():
                return
            other_terminal = (
                "dead-letter" if destination == "completed" else "completed"
            )
            if (self._root / other_terminal / target.name).exists():
                raise FileExistsError(
                    f"queue entry already has terminal state: {trace_id}"
                )
            for source in ("processing", "pending"):
                source_path = self._root / source / target.name
                if source_path.exists():
                    os.rename(source_path, target)
                    _fsync_directory(self._root / source)
                    _fsync_directory(self._root / destination)
                    return
            _create_json_exclusive(target, {"trace_id": str(trace_id)})


class FilesystemResultStore:
    def __init__(self, data_root: Path) -> None:
        self._root = data_root / "results"
        self._tmp = data_root / "tmp"

    def get(self, trace_id: UUID) -> ProcessingResult | None:
        path = self._root / f"{trace_id}.json"
        if not path.exists():
            return None
        return _result_from_dict(json.loads(path.read_text(encoding="utf-8")))

    def list_all(self) -> tuple[ProcessingResult, ...]:
        if not self._root.exists():
            return ()
        return tuple(
            _result_from_dict(json.loads(path.read_text(encoding="utf-8")))
            for path in sorted(self._root.glob("*.json"))
        )

    def save(self, result: ProcessingResult) -> None:
        existing = self.get(result.trace_id)
        if existing is not None and existing.is_final:
            if existing == result:
                return
            raise FileExistsError(f"final result already exists: {result.trace_id}")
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
