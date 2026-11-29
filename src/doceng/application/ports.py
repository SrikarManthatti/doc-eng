from typing import Protocol
from uuid import UUID

from doceng.domain.models import (
    AuditEvent,
    ClassificationOutcome,
    DocumentReference,
    ExtractionRequest,
    ExtractionResult,
    ProcessingRecord,
    ProcessingResult,
    VerificationOutcome,
)


class JobRepository(Protocol):
    def get(self, trace_id: UUID) -> ProcessingRecord | None: ...

    def save(self, record: ProcessingRecord) -> None: ...

    def update(self, record: ProcessingRecord) -> None: ...

    def delete(self, trace_id: UUID) -> None: ...


class JobQueue(Protocol):
    def try_enqueue(self, trace_id: UUID) -> bool: ...

    def claim_next(self) -> UUID | None: ...

    def complete(self, trace_id: UUID) -> None: ...

    def dead_letter(self, trace_id: UUID) -> None: ...

    def cancel(self, trace_id: UUID) -> None: ...


class ResultStore(Protocol):
    def get(self, trace_id: UUID) -> ProcessingResult | None: ...

    def save(self, result: ProcessingResult) -> None: ...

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


class DocumentClassifier(Protocol):
    def classify(
        self,
        reference: DocumentReference,
        verified_document: dict[str, object],
    ) -> ClassificationOutcome: ...


class MockExtractor(Protocol):
    def extract(self, request: ExtractionRequest) -> ExtractionResult: ...


class DocumentTypeRegistry(Protocol):
    def selected_fields(
        self,
        document_type: object,
    ) -> tuple[str, ...]: ...
