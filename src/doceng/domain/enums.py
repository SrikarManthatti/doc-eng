from enum import StrEnum


class StorageType(StrEnum):
    LOCAL_FILESYSTEM = "local_filesystem"
    S3 = "s3"
    GCS = "gcs"


class DocumentType(StrEnum):
    PAYSLIPS = "payslips"
    INVOICE = "invoice"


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
