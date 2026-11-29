import logging
from dataclasses import replace
from datetime import UTC, datetime
from threading import Event
from time import perf_counter

from doceng.application.ports import (
    AuditWriter,
    DocumentClassifier,
    DocumentContentVerifier,
    JobQueue,
    JobRepository,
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
    ReviewRequiredOutcome,
    TechnicalFailure,
    ValidationIssue,
)
from doceng.domain.models import (
    AuditEvent,
    DocumentProcessingRecord,
    ProcessingRecord,
    ProcessingResult,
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
    ) -> None:
        if max_attempts < 1:
            raise ValueError("max_attempts must be positive")
        self._repository = repository
        self._queue = queue
        self._result_store = result_store
        self._audit_writer = audit_writer
        self._verifier = verifier
        self._classifier = classifier
        self._max_attempts = max_attempts

    def recover(self) -> None:
        for trace_id in self._queue.recover_claimed():
            logger.info(
                "Recovering claimed request",
                extra={
                    "event": "request_recovery_started",
                    "trace_id": str(trace_id),
                    "stage": "recovery",
                },
            )
            record = self._repository.get(trace_id)
            if record is None:
                self._queue.dead_letter(trace_id)
                logger.error(
                    "Claimed request has no ledger record",
                    extra={
                        "event": "recovery_missing_ledger",
                        "trace_id": str(trace_id),
                    },
                )
                continue
            if record.status is RequestStatus.COMPLETED:
                self._queue.complete(trace_id)
                continue
            if record.status is RequestStatus.FAILED:
                self._queue.dead_letter(trace_id)
                continue
            reset_documents = tuple(
                replace(
                    document,
                    status=DocumentStatus.PENDING,
                    classification=None,
                    extracted_info={},
                    outcome_kind=ProcessingOutcomeKind.SUCCESS,
                    errors=(),
                )
                for document in record.documents
            )
            recovered = replace(
                record,
                status=RequestStatus.QUEUED,
                documents=reset_documents,
                updated_at=datetime.now(UTC),
            )
            self._repository.update(recovered)
            self._audit_writer.write(
                AuditEvent(
                    trace_id=trace_id,
                    event_type="request_recovered",
                    timestamp=datetime.now(UTC),
                    outcome="success",
                    stage="recovery",
                    attempt=record.attempt_count,
                )
            )
            self._queue.retry(trace_id)
            logger.info(
                "Claimed request returned to pending queue",
                extra={
                    "event": "request_recovered",
                    "trace_id": str(trace_id),
                    "stage": "recovery",
                },
            )

    def process_next(self) -> bool:
        trace_id = self._queue.claim_next()
        if trace_id is None:
            return False
        record = self._repository.get(trace_id)
        if record is None:
            self._queue.dead_letter(trace_id)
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
            if record.status is RequestStatus.COMPLETED:
                self._queue.complete(trace_id)
            else:
                self._queue.dead_letter(trace_id)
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

    def run(self, stop_event: Event, poll_interval: float = 1.0) -> None:
        if poll_interval <= 0:
            raise ValueError("poll_interval must be positive")
        self.recover()
        while not stop_event.is_set():
            if not self.process_next():
                stop_event.wait(poll_interval)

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
            logger.info(
                "Document verification completed",
                extra={
                    "event": "document_verification_completed",
                    "trace_id": str(trace_id),
                    "document_id": reference.document_id,
                    "stage": "verification",
                    "outcome": "success",
                    "duration_seconds": verification_duration,
                },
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
            duration_seconds = perf_counter() - classify_started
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
                        "duration_seconds": duration_seconds,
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

            mismatch = (
                classification.category is not None
                and classification.category is not document.declared_type
            )
            if classification.status is ClassificationStatus.UNCLASSIFIED:
                finding_set = classification.findings
                document_status = DocumentStatus.NEEDS_REVIEW
                outcome_kind = ProcessingOutcomeKind.REVIEW_REQUIRED
            elif mismatch:
                finding_set = (
                    ValidationIssue(
                        code="declared_type_mismatch",
                        message=(
                            "The classified category differs from the declared type."
                        ),
                        location=(reference.document_id,),
                    ),
                )
                document_status = DocumentStatus.NEEDS_REVIEW
                outcome_kind = ProcessingOutcomeKind.REVIEW_REQUIRED
            else:
                finding_set = ()
                document_status = DocumentStatus.COMPLETED
                outcome_kind = ProcessingOutcomeKind.SUCCESS

            errors: tuple[DomainOutcome, ...] = ()
            if finding_set:
                errors = (
                    ReviewRequiredOutcome(
                        code=(
                            finding_set[0].code
                            if len(finding_set) == 1
                            else "classification_review_required"
                        ),
                        message="Document classification requires review.",
                        findings=finding_set,
                    ),
                )
            document = replace(
                document,
                status=transition_document(document.status, document_status),
                classification=classification,
                outcome_kind=outcome_kind,
                errors=errors,
            )
            processing = self._update_document(processing, index, document)

        final_status = transition_request(
            processing.status,
            RequestStatus.COMPLETED,
        )
        result_errors = tuple(
            error for document in processing.documents for error in document.errors
        )
        if any(
            document.status is DocumentStatus.NEEDS_REVIEW
            for document in processing.documents
        ):
            request_outcome = ProcessingOutcomeKind.REVIEW_REQUIRED
        elif any(
            document.status is DocumentStatus.FAILED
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
            status=final_status,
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
        failure = TechnicalFailure(
            code="processing_failed",
            message="A technical failure interrupted document processing.",
        )
        now = datetime.now(UTC)
        if record.attempt_count < self._max_attempts:
            reset_documents = tuple(
                replace(
                    document,
                    status=DocumentStatus.PENDING,
                    classification=None,
                    extracted_info={},
                    outcome_kind=ProcessingOutcomeKind.SUCCESS,
                    errors=(),
                )
                for document in record.documents
            )
            retrying = replace(
                record,
                status=RequestStatus.QUEUED,
                documents=reset_documents,
                errors=(failure,),
                outcome_kind=ProcessingOutcomeKind.TECHNICAL_FAILURE,
                updated_at=now,
            )
            self._audit_writer.write(
                AuditEvent(
                    trace_id=record.trace_id,
                    event_type="request_retry_scheduled",
                    timestamp=now,
                    outcome="retry",
                    stage="worker",
                    attempt=record.attempt_count,
                    metadata={"error_type": type(error).__name__},
                )
            )
            self._repository.update(retrying)
            self._queue.retry(record.trace_id)
            logger.warning(
                "Scheduling technical retry",
                extra={
                    "event": "request_retry_scheduled",
                    "trace_id": str(record.trace_id),
                    "stage": "worker",
                    "attempt": record.attempt_count,
                    "error_code": failure.code,
                },
            )
            return

        failed_documents = tuple(
            replace(
                document,
                status=DocumentStatus.FAILED,
                outcome_kind=ProcessingOutcomeKind.TECHNICAL_FAILURE,
                errors=(failure,),
            )
            for document in record.documents
        )
        failed = replace(
            record,
            status=transition_request(record.status, RequestStatus.FAILED),
            documents=failed_documents,
            outcome_kind=ProcessingOutcomeKind.TECHNICAL_FAILURE,
            errors=(failure,),
            updated_at=now,
        )
        self._result_store.save(
            ProcessingResult(
                trace_id=record.trace_id,
                requestor_id=record.requestor_id,
                documents=failed_documents,
                additional_info=record.request.additional_info,
                outcome_kind=ProcessingOutcomeKind.TECHNICAL_FAILURE,
                errors=(failure,),
            )
        )
        self._audit_writer.write(
            AuditEvent(
                trace_id=record.trace_id,
                event_type="request_processing_failed",
                timestamp=now,
                outcome="technical_failure",
                stage="worker",
                attempt=record.attempt_count,
                metadata={"error_type": type(error).__name__},
            )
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
                "error_code": failure.code,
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
