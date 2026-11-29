import errno
import logging
from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from threading import Event
from time import perf_counter
from typing import Any
from uuid import UUID

from doceng.application.extraction_registry import ExtractionSchemaRegistry
from doceng.application.extraction_validation import ExtractionValidator
from doceng.application.mock_extractor import DeterministicMockExtractor
from doceng.application.ports import (
    AuditWriter,
    DocumentClassifier,
    DocumentContentVerifier,
    DocumentTypeRegistry,
    JobQueue,
    JobRepository,
    MockExtractor,
    ResultStore,
)
from doceng.domain.enums import (
    ClassificationStatus,
    DocumentStatus,
    ProcessingOutcomeKind,
    RequestStatus,
)
from doceng.domain.errors import (
    BusinessValidationFailure,
    DocumentVerificationFailure,
    DomainOutcome,
    RecoverableProcessingError,
    ReviewRequiredOutcome,
    TechnicalFailure,
    ValidationIssue,
)
from doceng.domain.models import (
    AuditEvent,
    DocumentProcessingRecord,
    ExtractionRequest,
    ProcessingRecord,
    ProcessingResult,
    QueueEntryState,
)
from doceng.domain.state_machine import transition_document, transition_request

logger = logging.getLogger("doceng.worker")


class DocumentProcessingService:
    def __init__(
        self,
        repository: JobRepository,
        queue: JobQueue,
        result_store: ResultStore,
        audit_writer: AuditWriter,
        verifier: DocumentContentVerifier,
        classifier: DocumentClassifier,
        max_attempts: int = 3,
        extractor: MockExtractor | None = None,
        document_type_registry: DocumentTypeRegistry | None = None,
        extraction_validator: ExtractionValidator | None = None,
        stale_processing_threshold_seconds: float = 300.0,
    ) -> None:
        if max_attempts < 1:
            raise ValueError("max_attempts must be positive")
        if stale_processing_threshold_seconds <= 0:
            raise ValueError("stale processing threshold must be positive")
        self._repository = repository
        self._queue = queue
        self._result_store = result_store
        self._audit_writer = audit_writer
        self._verifier = verifier
        self._classifier = classifier
        self._max_attempts = max_attempts
        self._extractor = extractor or DeterministicMockExtractor()
        self._document_type_registry = (
            document_type_registry or ExtractionSchemaRegistry()
        )
        self._extraction_validator = extraction_validator or ExtractionValidator()
        self._stale_processing_threshold = timedelta(
            seconds=stale_processing_threshold_seconds
        )

    def recover(self) -> None:
        now = datetime.now(UTC)
        stale_before = now - self._stale_processing_threshold
        entries = self._queue.entries()
        entries_by_id = {entry.trace_id: entry for entry in entries}
        records = {record.trace_id: record for record in self._repository.list_all()}

        for entry in entries:
            record = records.get(entry.trace_id)
            if record is None:
                self._audit_recovery_event(
                    entry.trace_id,
                    "recovery_missing_ledger",
                    "dead_lettered",
                    {"queue_state": entry.state.value},
                )
                if entry.state in {
                    QueueEntryState.PENDING,
                    QueueEntryState.PROCESSING,
                }:
                    self._queue.dead_letter(entry.trace_id)
                continue

            result = self._result_store.get(entry.trace_id)
            if result is not None and result.is_final:
                self._complete_from_result(record, result, queue_state=entry.state)
                continue

            if record.status in {RequestStatus.COMPLETED, RequestStatus.FAILED}:
                if entry.state in {
                    QueueEntryState.COMPLETED,
                    QueueEntryState.DEAD_LETTER,
                }:
                    self._reconcile_terminal_queue_entry(record, entry.state)
                else:
                    self._settle_terminal(record)
                continue

            if entry.state in {
                QueueEntryState.COMPLETED,
                QueueEntryState.DEAD_LETTER,
            }:
                self._reconcile_terminal_queue_entry(record, entry.state)
                continue
            if entry.state is QueueEntryState.PROCESSING:
                if entry.modified_at > stale_before:
                    continue
                self._recover_incomplete(record, queue_state=entry.state)
                continue
            if record.status is RequestStatus.PROCESSING:
                if record.updated_at is not None and record.updated_at > stale_before:
                    continue
                self._recover_incomplete(record, queue_state=entry.state)
            elif record.status is RequestStatus.RECEIVED:
                self._recover_incomplete(record, queue_state=entry.state)

        known_ids = set(entries_by_id)
        for record in records.values():
            if record.trace_id in known_ids:
                continue
            result = self._result_store.get(record.trace_id)
            if result is not None and result.is_final:
                self._complete_from_result(record, result, queue_state=None)
                continue
            if record.status in {RequestStatus.COMPLETED, RequestStatus.FAILED}:
                self._settle_terminal(record)
                if record.status is RequestStatus.COMPLETED and result is None:
                    self._audit_recovery_event(
                        record.trace_id,
                        "recovery_terminal_result_missing",
                        "inconsistent",
                        {},
                        attempt=record.attempt_count,
                    )
                continue
            updated_at = record.updated_at or record.created_at
            if updated_at is not None and updated_at > stale_before:
                continue
            self._recover_incomplete(record, queue_state=None)

        for result in self._result_store.list_all():
            if result.trace_id not in records:
                self._audit_recovery_event(
                    result.trace_id,
                    "recovery_orphan_result",
                    "preserved",
                    {"is_final": result.is_final},
                )

    def _recover_incomplete(
        self,
        record: ProcessingRecord,
        queue_state: QueueEntryState | None,
    ) -> None:
        if record.status in {RequestStatus.COMPLETED, RequestStatus.FAILED}:
            self._settle_terminal(record)
            return
        if record.attempt_count >= self._max_attempts:
            self._audit_recovery_event(
                record.trace_id,
                "request_recovery_exhausted",
                "terminal_failure",
                {"attempt_limit": self._max_attempts},
                attempt=record.attempt_count,
            )
            self._fail_request(
                record,
                code="retry_exhausted",
                message="The processing attempt limit was reached during recovery.",
                reason="retry_exhausted",
                error_type="WorkerRestart",
            )
            return

        reset_documents = tuple(
            self._reset_incomplete_document(document) for document in record.documents
        )
        queued = replace(
            record,
            status=RequestStatus.QUEUED,
            documents=reset_documents,
            updated_at=datetime.now(UTC),
        )
        if queued != record:
            self._repository.update(queued)
        if queue_state is QueueEntryState.PROCESSING:
            self._queue.retry(record.trace_id)
        elif queue_state is None and not self._queue.try_enqueue(record.trace_id):
            self._audit_recovery_event(
                record.trace_id,
                "request_recovery_deferred",
                "queue_capacity",
                {"attempt": record.attempt_count},
                attempt=record.attempt_count,
            )
            logger.error(
                "Recovery deferred because the queue is at capacity",
                extra={
                    "event": "request_recovery_deferred",
                    "trace_id": str(record.trace_id),
                    "stage": "recovery",
                    "attempt": record.attempt_count,
                    "error_code": "queue_capacity_exceeded",
                },
            )
            return
        self._audit_recovery_event(
            record.trace_id,
            "request_recovered",
            "requeued",
            {
                "previous_status": record.status.value,
                "queue_state": queue_state.value if queue_state else None,
            },
            attempt=record.attempt_count,
        )
        logger.info(
            "Incomplete request reconciled and queued",
            extra={
                "event": "request_recovered",
                "trace_id": str(record.trace_id),
                "stage": "recovery",
                "attempt": record.attempt_count,
            },
        )

    def _complete_from_result(
        self,
        record: ProcessingRecord,
        result: ProcessingResult,
        queue_state: QueueEntryState | None,
    ) -> None:
        if result.trace_id != record.trace_id:
            raise ValueError("persisted result trace_id does not match ledger")
        status = (
            RequestStatus.FAILED
            if result.outcome_kind is ProcessingOutcomeKind.TECHNICAL_FAILURE
            else RequestStatus.COMPLETED
        )
        if record.status in {RequestStatus.COMPLETED, RequestStatus.FAILED}:
            if record.status is not status:
                self._audit_recovery_event(
                    record.trace_id,
                    "recovery_terminal_state_conflict",
                    "preserved_ledger",
                    {
                        "ledger_status": record.status.value,
                        "result_status": status.value,
                    },
                    attempt=record.attempt_count,
                )
                return
            self._settle_terminal(record)
            return
        reconciled = replace(
            record,
            status=status,
            documents=result.documents,
            outcome_kind=result.outcome_kind,
            errors=result.errors,
            updated_at=datetime.now(UTC),
        )
        self._repository.update(reconciled)
        if queue_state in {QueueEntryState.COMPLETED, QueueEntryState.DEAD_LETTER}:
            expected = (
                QueueEntryState.COMPLETED
                if status is RequestStatus.COMPLETED
                else QueueEntryState.DEAD_LETTER
            )
            if queue_state is not expected:
                self._audit_recovery_event(
                    record.trace_id,
                    "recovery_terminal_state_conflict",
                    "preserved_queue",
                    {
                        "queue_state": queue_state.value,
                        "result_status": status.value,
                    },
                    attempt=record.attempt_count,
                )
        elif status is RequestStatus.COMPLETED:
            self._queue.complete(record.trace_id)
        else:
            self._queue.dead_letter(record.trace_id)
        self._audit_recovery_event(
            record.trace_id,
            "request_recovered_from_result",
            status.value.lower(),
            {"outcome": result.outcome_kind.value},
            attempt=record.attempt_count,
        )

    def _reconcile_terminal_queue_entry(
        self,
        record: ProcessingRecord,
        queue_state: QueueEntryState,
    ) -> None:
        if record.status in {RequestStatus.COMPLETED, RequestStatus.FAILED}:
            expected = (
                QueueEntryState.COMPLETED
                if record.status is RequestStatus.COMPLETED
                else QueueEntryState.DEAD_LETTER
            )
            if queue_state is not expected:
                self._audit_recovery_event(
                    record.trace_id,
                    "recovery_terminal_state_conflict",
                    "preserved",
                    {
                        "ledger_status": record.status.value,
                        "queue_state": queue_state.value,
                    },
                    attempt=record.attempt_count,
                )
            return
        self._audit_recovery_event(
            record.trace_id,
            "request_recovery_terminal_queue_conflict",
            "terminal_failure",
            {
                "ledger_status": record.status.value,
                "queue_state": queue_state.value,
            },
            attempt=record.attempt_count,
        )
        self._fail_request(
            record,
            code="queue_terminal_without_result",
            message="A terminal queue entry has no terminal ledger result.",
            reason="queue_terminal_without_result",
            error_type=queue_state.value,
        )

    def _settle_terminal(self, record: ProcessingRecord) -> None:
        if record.status is RequestStatus.COMPLETED:
            self._queue.complete(record.trace_id)
        elif record.status is RequestStatus.FAILED:
            self._queue.dead_letter(record.trace_id)
        else:
            return
        self._audit_recovery_event(
            record.trace_id,
            "request_terminal_queue_reconciled",
            record.status.value.lower(),
            {"ledger_status": record.status.value},
            attempt=record.attempt_count,
        )

    def _audit_recovery_event(
        self,
        trace_id: UUID,
        event_type: str,
        outcome: str,
        metadata: dict[str, Any],
        attempt: int = 0,
    ) -> None:
        self._audit_writer.write(
            AuditEvent(
                trace_id=trace_id,
                event_type=event_type,
                timestamp=datetime.now(UTC),
                outcome=outcome,
                stage="recovery",
                attempt=attempt,
                metadata=metadata,
            )
        )

    @staticmethod
    def _reset_incomplete_document(
        document: DocumentProcessingRecord,
    ) -> DocumentProcessingRecord:
        if document.status not in {
            DocumentStatus.VERIFYING,
            DocumentStatus.CLASSIFYING,
            DocumentStatus.EXTRACTING,
        }:
            return document
        return replace(
            document,
            status=DocumentStatus.PENDING,
            classification=None,
            extracted_info={},
            validation_findings=(),
            outcome_kind=ProcessingOutcomeKind.SUCCESS,
            errors=(),
        )

    def process_next(self) -> bool:
        trace_id = self._queue.claim_next()
        if trace_id is None:
            return False
        record = self._repository.get(trace_id)
        if record is None:
            self._queue.dead_letter(trace_id)
            self._audit_recovery_event(
                trace_id,
                "recovery_missing_ledger",
                "dead_lettered",
                {"queue_state": QueueEntryState.PROCESSING.value},
            )
            logger.error(
                "Claimed request has no ledger record",
                extra={"event": "request_missing_ledger", "trace_id": str(trace_id)},
            )
            return True
        logger.info(
            "Request claimed",
            extra={
                "event": "request_claimed",
                "trace_id": str(trace_id),
                "stage": "queue",
            },
        )
        if record.status in {RequestStatus.COMPLETED, RequestStatus.FAILED}:
            self._settle_terminal(record)
            return True

        try:
            self._process(record)
        except Exception as exc:
            logger.error(
                "Request processing failed",
                extra={
                    "event": "request_processing_failed",
                    "trace_id": str(trace_id),
                    "stage": "processing",
                    "error_type": type(exc).__name__,
                },
            )
            self._handle_technical_failure(record, exc)
        return True

    def run(
        self,
        stop_event: Event,
        poll_interval: float = 1.0,
        heartbeat_callback: Callable[[], None] | None = None,
    ) -> None:
        if poll_interval <= 0:
            raise ValueError("poll_interval must be positive")
        self.recover()
        if heartbeat_callback is not None:
            heartbeat_callback()
        while not stop_event.is_set():
            if not self.process_next():
                stop_event.wait(poll_interval)
            if heartbeat_callback is not None:
                heartbeat_callback()

    def _process(self, record: ProcessingRecord) -> None:
        trace_id = record.trace_id
        now = datetime.now(UTC)
        processing = replace(
            record,
            status=transition_request(record.status, RequestStatus.PROCESSING),
            attempt_count=record.attempt_count + 1,
            updated_at=now,
        )
        self._repository.update(processing)
        self._audit_writer.write(
            AuditEvent(
                trace_id=trace_id,
                event_type="request_processing_started",
                timestamp=now,
                outcome="success",
                stage="worker",
                attempt=processing.attempt_count,
            )
        )
        logger.info(
            "Request processing started",
            extra={
                "event": "request_processing_started",
                "trace_id": str(trace_id),
                "stage": "worker",
                "attempt": processing.attempt_count,
            },
        )

        for index, reference in enumerate(processing.request.documents):
            document = processing.documents[index]
            if document.status in {
                DocumentStatus.COMPLETED,
                DocumentStatus.FAILED,
                DocumentStatus.NEEDS_REVIEW,
            }:
                continue
            document = replace(
                document,
                status=transition_document(
                    document.status,
                    DocumentStatus.VERIFYING,
                ),
            )
            processing = self._update_document(processing, index, document)
            stage_started = perf_counter()
            try:
                verified = self._verifier.verify(reference)
            except DocumentVerificationFailure as exc:
                issue = ValidationIssue(code=exc.code, message=exc.message)
                outcome = BusinessValidationFailure(
                    code=exc.code,
                    message=exc.message,
                    issues=(issue,),
                )
                document = replace(
                    document,
                    status=DocumentStatus.FAILED,
                    validation_findings=(issue,),
                    outcome_kind=ProcessingOutcomeKind.BUSINESS_VALIDATION_FAILURE,
                    errors=(outcome,),
                )
                processing = self._update_document(processing, index, document)
                self._audit_writer.write(
                    AuditEvent(
                        trace_id=trace_id,
                        event_type="document_verification",
                        timestamp=datetime.now(UTC),
                        outcome="business_failure",
                        document_id=reference.document_id,
                        stage="verification",
                        attempt=processing.attempt_count,
                        metadata={
                            "duration_seconds": perf_counter() - stage_started,
                            "error_code": exc.code,
                        },
                    )
                )
                logger.warning(
                    "Document verification failed",
                    extra={
                        "event": "document_verification_failed",
                        "trace_id": str(trace_id),
                        "document_id": reference.document_id,
                        "stage": "verification",
                        "error_code": exc.code,
                    },
                )
                continue

            verification_duration = perf_counter() - stage_started
            self._audit_writer.write(
                AuditEvent(
                    trace_id=trace_id,
                    event_type="document_verification",
                    timestamp=datetime.now(UTC),
                    outcome="success",
                    document_id=reference.document_id,
                    stage="verification",
                    attempt=processing.attempt_count,
                    metadata={
                        "duration_seconds": verification_duration,
                        "size_bytes": verified.size_bytes,
                        "media_type": verified.media_type,
                    },
                )
            )
            document = replace(
                document,
                status=transition_document(
                    document.status,
                    DocumentStatus.CLASSIFYING,
                ),
            )
            processing = self._update_document(processing, index, document)
            classify_started = perf_counter()
            classification = self._classifier.classify(reference, verified)
            classification_duration = perf_counter() - classify_started
            metadata = classification.metadata
            token_info = metadata.get("token_info", {})
            self._audit_writer.write(
                AuditEvent(
                    trace_id=trace_id,
                    event_type="document_classification",
                    timestamp=datetime.now(UTC),
                    outcome=classification.status.value,
                    document_id=reference.document_id,
                    stage="classification",
                    attempt=processing.attempt_count,
                    llm_request={
                        "mock": True,
                        "prompt_id": metadata.get("prompt_id"),
                        "prompt_version": metadata.get("prompt_version"),
                        "prompt_text": metadata.get("mock_prompt"),
                    },
                    llm_response=metadata.get("mock_response"),
                    model_name=metadata.get("model_name"),
                    model_parameters={
                        "mode": "deterministic_mock",
                        "version": metadata.get("classifier_version"),
                    },
                    token_info=token_info,
                    metadata={
                        "duration_seconds": classification_duration,
                        "category": (
                            classification.category.value
                            if classification.category is not None
                            else None
                        ),
                        "confidence": classification.confidence,
                        "findings": [
                            {
                                "code": finding.code,
                                "message": finding.message,
                            }
                            for finding in classification.findings
                        ],
                    },
                )
            )
            logger.info(
                "Document classified",
                extra={
                    "event": "document_classified",
                    "trace_id": str(trace_id),
                    "document_id": reference.document_id,
                    "stage": "classification",
                    "category": (
                        classification.category.value
                        if classification.category is not None
                        else None
                    ),
                    "status": classification.status.value,
                },
            )

            document = replace(document, classification=classification)
            processing = self._update_document(processing, index, document)
            if (
                classification.status is ClassificationStatus.UNCLASSIFIED
                or classification.category is None
            ):
                finding_set = classification.findings or (
                    ValidationIssue(
                        code="document_unclassified",
                        message="The classifier did not identify a supported category.",
                        location=(reference.document_id,),
                    ),
                )
                classification_review_outcome = ReviewRequiredOutcome(
                    code=finding_set[0].code,
                    message="Document classification requires review.",
                    findings=finding_set,
                )
                document = replace(
                    document,
                    status=transition_document(
                        document.status,
                        DocumentStatus.NEEDS_REVIEW,
                    ),
                    validation_findings=finding_set,
                    outcome_kind=ProcessingOutcomeKind.REVIEW_REQUIRED,
                    errors=(classification_review_outcome,),
                )
                processing = self._update_document(processing, index, document)
                continue

            schema = self._document_type_registry.schema_for(classification.category)
            if schema is None:
                finding = ValidationIssue(
                    code="unsupported_document_category",
                    message=(
                        "The classified document category has no extraction schema."
                    ),
                    location=(reference.document_id,),
                )
                unsupported_review_outcome = ReviewRequiredOutcome(
                    code=finding.code,
                    message="The classified category requires manual review.",
                    findings=(finding,),
                )
                document = replace(
                    document,
                    status=transition_document(
                        document.status,
                        DocumentStatus.NEEDS_REVIEW,
                    ),
                    validation_findings=(finding,),
                    outcome_kind=ProcessingOutcomeKind.REVIEW_REQUIRED,
                    errors=(unsupported_review_outcome,),
                )
                processing = self._update_document(processing, index, document)
                continue

            mismatch_findings: tuple[ValidationIssue, ...] = ()
            if classification.category is not document.declared_type:
                mismatch_findings = (
                    ValidationIssue(
                        code="declared_type_mismatch",
                        message=(
                            "The classified category differs from the declared type."
                        ),
                        location=(reference.document_id,),
                    ),
                )
            selected_fields = self._document_type_registry.selected_fields(
                classification.category
            )
            if not selected_fields:
                raise ValueError("supported extraction schema selected no fields")
            self._audit_writer.write(
                AuditEvent(
                    trace_id=trace_id,
                    event_type="document_fields_selected",
                    timestamp=datetime.now(UTC),
                    outcome="success",
                    document_id=reference.document_id,
                    stage="extraction",
                    attempt=processing.attempt_count,
                    metadata={
                        "category": classification.category.value,
                        "schema_version": schema.version,
                        "selected_fields": list(selected_fields),
                    },
                )
            )
            document = replace(
                document,
                status=transition_document(
                    document.status,
                    DocumentStatus.EXTRACTING,
                ),
            )
            processing = self._update_document(processing, index, document)
            extraction = self._extractor.extract(
                ExtractionRequest(
                    document_reference=reference,
                    classification=classification,
                    schema=schema,
                    selected_fields=selected_fields,
                    verified_document=verified,
                )
            )
            extraction_metadata = extraction.mock_metadata
            self._audit_writer.write(
                AuditEvent(
                    trace_id=trace_id,
                    event_type="document_mock_extraction",
                    timestamp=datetime.now(UTC),
                    outcome="success",
                    document_id=reference.document_id,
                    stage="extraction",
                    attempt=processing.attempt_count,
                    llm_request={
                        "mock": True,
                        "prompt_id": extraction_metadata.get("prompt_id"),
                        "prompt_version": extraction_metadata.get("prompt_version"),
                        "prompt_text": extraction_metadata.get("mock_prompt"),
                        "schema_version": schema.version,
                        "selected_fields": list(selected_fields),
                    },
                    llm_response=extraction_metadata.get("mock_response"),
                    model_name=extraction_metadata.get("model_name"),
                    model_parameters={
                        "mode": extraction_metadata.get("mode"),
                        "version": extraction_metadata.get("extractor_version"),
                    },
                    token_info=extraction_metadata.get("token_info", {}),
                    metadata={
                        "duration_seconds": extraction_metadata.get(
                            "duration_seconds",
                            0.0,
                        ),
                        "category": classification.category.value,
                        "schema_version": schema.version,
                    },
                )
            )
            validation_findings = self._extraction_validator.validate(
                extraction.extracted_info,
                schema,
                reference.document_id,
            )
            self._audit_writer.write(
                AuditEvent(
                    trace_id=trace_id,
                    event_type="document_extraction_validation",
                    timestamp=datetime.now(UTC),
                    outcome="valid" if not validation_findings else "findings",
                    document_id=reference.document_id,
                    stage="validation",
                    attempt=processing.attempt_count,
                    metadata={
                        "schema_version": schema.version,
                        "findings": [
                            {
                                "code": finding.code,
                                "message": finding.message,
                                "location": list(finding.location),
                                "severity": finding.severity.value,
                            }
                            for finding in validation_findings
                        ],
                    },
                )
            )

            all_findings = (
                classification.findings + mismatch_findings + validation_findings
            )
            outcomes: list[DomainOutcome] = []
            if validation_findings:
                outcomes.append(
                    BusinessValidationFailure(
                        code="extraction_validation_failed",
                        message="Extracted values do not match the selected schema.",
                        issues=validation_findings,
                    )
                )
            if classification.findings or mismatch_findings:
                review_findings = classification.findings + mismatch_findings
                outcomes.append(
                    ReviewRequiredOutcome(
                        code=review_findings[0].code,
                        message="Document classification requires review.",
                        findings=review_findings,
                    )
                )
            if classification.findings or mismatch_findings:
                document_outcome = ProcessingOutcomeKind.REVIEW_REQUIRED
            elif validation_findings:
                document_outcome = ProcessingOutcomeKind.BUSINESS_VALIDATION_FAILURE
            else:
                document_outcome = ProcessingOutcomeKind.SUCCESS
            final_document_status = (
                DocumentStatus.NEEDS_REVIEW
                if all_findings
                else DocumentStatus.COMPLETED
            )
            document = replace(
                document,
                status=transition_document(document.status, final_document_status),
                extracted_info=extraction.extracted_info,
                validation_findings=all_findings,
                outcome_kind=document_outcome,
                errors=tuple(outcomes),
            )
            processing = self._update_document(processing, index, document)

        result_errors = tuple(
            error for document in processing.documents for error in document.errors
        )
        if any(
            document.outcome_kind is ProcessingOutcomeKind.REVIEW_REQUIRED
            for document in processing.documents
        ):
            request_outcome = ProcessingOutcomeKind.REVIEW_REQUIRED
        elif any(
            document.outcome_kind is ProcessingOutcomeKind.BUSINESS_VALIDATION_FAILURE
            for document in processing.documents
        ):
            request_outcome = ProcessingOutcomeKind.BUSINESS_VALIDATION_FAILURE
        else:
            request_outcome = ProcessingOutcomeKind.SUCCESS
        result = ProcessingResult(
            trace_id=trace_id,
            requestor_id=processing.requestor_id,
            documents=processing.documents,
            additional_info=processing.request.additional_info,
            outcome_kind=request_outcome,
            errors=result_errors,
            is_final=True,
        )
        self._result_store.save(result)
        self._audit_writer.write(
            AuditEvent(
                trace_id=trace_id,
                event_type="request_processing_completed",
                timestamp=datetime.now(UTC),
                outcome=request_outcome.value,
                stage="worker",
                attempt=processing.attempt_count,
                metadata={"document_count": len(processing.documents)},
            )
        )
        completed = replace(
            processing,
            status=transition_request(processing.status, RequestStatus.COMPLETED),
            outcome_kind=request_outcome,
            errors=result_errors,
            updated_at=datetime.now(UTC),
        )
        self._repository.update(completed)
        self._queue.complete(trace_id)
        logger.info(
            "Request processing completed",
            extra={
                "event": "request_processing_completed",
                "trace_id": str(trace_id),
                "stage": "worker",
                "outcome": request_outcome.value,
            },
        )

    def _handle_technical_failure(
        self,
        original: ProcessingRecord,
        error: Exception,
    ) -> None:
        record = self._repository.get(original.trace_id) or original
        if record.status is RequestStatus.COMPLETED:
            self._queue.complete(record.trace_id)
            return
        if record.status is RequestStatus.FAILED:
            self._queue.dead_letter(record.trace_id)
            return
        result = self._result_store.get(record.trace_id)
        if result is not None and result.is_final:
            self._complete_from_result(
                record,
                result,
                queue_state=QueueEntryState.PROCESSING,
            )
            return
        recoverable = self._is_recoverable_failure(error)
        if recoverable and record.attempt_count < self._max_attempts:
            failure = TechnicalFailure(
                code="recoverable_processing_failure",
                message="A recoverable technical failure interrupted processing.",
                retryable=True,
                details={"error_type": type(error).__name__},
            )
            retrying = replace(
                record,
                status=RequestStatus.QUEUED,
                documents=tuple(
                    self._reset_incomplete_document(document)
                    for document in record.documents
                ),
                errors=(failure,),
                outcome_kind=ProcessingOutcomeKind.TECHNICAL_FAILURE,
                updated_at=datetime.now(UTC),
            )
            self._repository.update(retrying)
            self._queue.retry(record.trace_id)
            self._audit_writer.write(
                AuditEvent(
                    trace_id=record.trace_id,
                    event_type="request_retry_scheduled",
                    timestamp=datetime.now(UTC),
                    outcome="retry",
                    stage="worker",
                    attempt=record.attempt_count,
                    metadata={
                        "error_type": type(error).__name__,
                        "recoverable": True,
                        "remaining_attempts": (
                            self._max_attempts - record.attempt_count
                        ),
                    },
                )
            )
            logger.warning(
                "Scheduling bounded technical retry",
                extra={
                    "event": "request_retry_scheduled",
                    "trace_id": str(record.trace_id),
                    "stage": "worker",
                    "attempt": record.attempt_count,
                    "error_code": failure.code,
                },
            )
            return

        code = (
            "retry_exhausted" if recoverable else "non_recoverable_processing_failure"
        )
        message = (
            "The processing attempt limit was reached."
            if recoverable
            else "A non-recoverable technical failure interrupted processing."
        )
        self._fail_request(
            record,
            code=code,
            message=message,
            reason=code,
            error_type=type(error).__name__,
        )

    @staticmethod
    def _is_recoverable_failure(error: Exception) -> bool:
        if isinstance(error, (TimeoutError, RecoverableProcessingError)):
            return True
        return isinstance(error, OSError) and error.errno in {
            errno.EAGAIN,
            errno.EINTR,
            errno.ETIMEDOUT,
        }

    def _fail_request(
        self,
        record: ProcessingRecord,
        *,
        code: str,
        message: str,
        reason: str,
        error_type: str,
    ) -> None:
        failure = TechnicalFailure(
            code=code,
            message=message,
            retryable=False,
            details={"reason": reason, "error_type": error_type},
        )
        failed_documents = tuple(
            document
            if document.status
            in {
                DocumentStatus.COMPLETED,
                DocumentStatus.FAILED,
                DocumentStatus.NEEDS_REVIEW,
            }
            else replace(
                document,
                status=DocumentStatus.FAILED,
                outcome_kind=ProcessingOutcomeKind.TECHNICAL_FAILURE,
                errors=(failure,),
            )
            for document in record.documents
        )
        failed_errors = tuple(
            error for document in failed_documents for error in document.errors
        ) + (failure,)
        result = ProcessingResult(
            trace_id=record.trace_id,
            requestor_id=record.requestor_id,
            documents=failed_documents,
            additional_info=record.request.additional_info,
            outcome_kind=ProcessingOutcomeKind.TECHNICAL_FAILURE,
            errors=failed_errors,
            is_final=True,
        )
        self._result_store.save(result)
        self._audit_writer.write(
            AuditEvent(
                trace_id=record.trace_id,
                event_type="request_processing_failed",
                timestamp=datetime.now(UTC),
                outcome="technical_failure",
                stage="worker",
                attempt=record.attempt_count,
                metadata={
                    "error_type": error_type,
                    "failure_code": code,
                    "reason": reason,
                },
            )
        )
        failed = replace(
            record,
            status=transition_request(record.status, RequestStatus.FAILED),
            documents=failed_documents,
            outcome_kind=ProcessingOutcomeKind.TECHNICAL_FAILURE,
            errors=failed_errors,
            updated_at=datetime.now(UTC),
        )
        self._repository.update(failed)
        self._queue.dead_letter(record.trace_id)
        logger.error(
            "Request moved to dead letter",
            extra={
                "event": "request_dead_lettered",
                "trace_id": str(record.trace_id),
                "stage": "worker",
                "attempt": record.attempt_count,
                "error_code": code,
                "error_type": error_type,
            },
        )

    def _update_document(
        self,
        record: ProcessingRecord,
        index: int,
        document: DocumentProcessingRecord,
    ) -> ProcessingRecord:
        documents = list(record.documents)
        documents[index] = document
        updated = replace(
            record,
            documents=tuple(documents),
            updated_at=datetime.now(UTC),
        )
        self._repository.update(updated)
        return updated
