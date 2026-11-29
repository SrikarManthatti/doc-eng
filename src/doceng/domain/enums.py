from enum import StrEnum


class StorageType(StrEnum):
    LOCAL_FILESYSTEM = "local_filesystem"
    S3 = "s3"
    GCS = "gcs"


class DocumentType(StrEnum):
    PAYSLIPS = "payslips"
    INVOICE = "invoice"


class ClassificationStatus(StrEnum):
    CLASSIFIED = "classified"
    UNCLASSIFIED = "unclassified"


class RequestStatus(StrEnum):
    RECEIVED = "RECEIVED"
    QUEUED = "QUEUED"
    PROCESSING = "PROCESSING"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"


class DocumentStatus(StrEnum):
    PENDING = "PENDING"
    VERIFYING = "VERIFYING"
    CLASSIFYING = "CLASSIFYING"
    EXTRACTING = "EXTRACTING"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"
    NEEDS_REVIEW = "NEEDS_REVIEW"


class ProcessingOutcomeKind(StrEnum):
    SUCCESS = "success"
    BUSINESS_VALIDATION_FAILURE = "business_validation_failure"
    REVIEW_REQUIRED = "review_required"
    TECHNICAL_FAILURE = "technical_failure"


class ValidationSeverity(StrEnum):
    ERROR = "error"
    WARNING = "warning"
