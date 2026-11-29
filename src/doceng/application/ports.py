from typing import Protocol
from uuid import UUID

from doceng.domain.models import (
    AuditEvent,
    ClassificationOutcome,
    DocumentReference,
    ExtractionRequest,
    ExtractionResult,
    ExtractionSchema,
    ProcessingRecord,
    ProcessingResult,
    QueueEntry,
    VerificationOutcome,
    VerifiedDocument,
)


class JobRepository(Protocol):
    def get(self, trace_id: UUID) -> ProcessingRecord | None: ...

    def list_all(self) -> tuple[ProcessingRecord, ...]: ...

    def save(self, record: ProcessingRecord) -> None: ...

    def update(self, record: ProcessingRecord) -> None: ...

    def delete(self, trace_id: UUID) -> None: ...


class JobQueue(Protocol):
    def contains(self, trace_id: UUID) -> bool: ...

    def try_enqueue(self, trace_id: UUID) -> bool: ...

    def claim_next(self) -> UUID | None: ...

    def complete(self, trace_id: UUID) -> None: ...

    def dead_letter(self, trace_id: UUID) -> None: ...

    def cancel(self, trace_id: UUID) -> None: ...

    def retry(self, trace_id: UUID) -> None: ...

    def entries(self) -> tuple[QueueEntry, ...]: ...


class ResultStore(Protocol):
    def get(self, trace_id: UUID) -> ProcessingResult | None: ...

    def save(self, result: ProcessingResult) -> None: ...

    def list_all(self) -> tuple[ProcessingResult, ...]: ...

    def delete(self, trace_id: UUID) -> None: ...


class AuditWriter(Protocol):
    def write(self, event: AuditEvent) -> None: ...


class DocumentSource(Protocol):
    def resolve(
        self,
        reference: DocumentReference,
    ) -> dict[str, object]: ...


class DocumentVerifier(Protocol):
    def verify(
        self,
        reference: DocumentReference,
        trace_id: UUID | None = None,
    ) -> VerificationOutcome: ...


class DocumentContentVerifier(Protocol):
    def verify(
        self,
        reference: DocumentReference,
    ) -> VerifiedDocument: ...


class DocumentClassifier(Protocol):
    def classify(
        self,
        reference: DocumentReference,
        verified_document: VerifiedDocument,
    ) -> ClassificationOutcome: ...


class MockExtractor(Protocol):
    def extract(self, request: ExtractionRequest) -> ExtractionResult: ...


class DocumentTypeRegistry(Protocol):
    def schema_for(self, document_type: object) -> ExtractionSchema | None: ...

    def selected_fields(
        self,
        document_type: object,
    ) -> tuple[str, ...]: ...
