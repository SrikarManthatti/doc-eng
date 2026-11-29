from dataclasses import dataclass
from typing import Any

from doceng.domain.enums import ProcessingOutcomeKind, ValidationSeverity


class DomainValidationError(ValueError):
    pass


class DocumentResolutionError(DomainValidationError):
    pass


class DocumentVerificationFailure(ValueError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


class RecoverableProcessingError(Exception):
    """Raised by an adapter when a processing failure is safe to retry."""


@dataclass(frozen=True)
class ValidationIssue:
    code: str
    message: str
    location: tuple[str | int, ...] = ()
    severity: ValidationSeverity = ValidationSeverity.ERROR


@dataclass(frozen=True)
class DomainFailure:
    kind: ProcessingOutcomeKind
    code: str
    message: str
    retryable: bool = False
    details: dict[str, Any] | None = None


@dataclass(frozen=True)
class TechnicalFailure:
    code: str
    message: str
    retryable: bool = True
    details: dict[str, Any] | None = None
    kind: ProcessingOutcomeKind = ProcessingOutcomeKind.TECHNICAL_FAILURE


@dataclass(frozen=True)
class BusinessValidationFailure:
    code: str
    message: str
    issues: tuple[ValidationIssue, ...] = ()
    retryable: bool = False
    details: dict[str, Any] | None = None
    kind: ProcessingOutcomeKind = ProcessingOutcomeKind.BUSINESS_VALIDATION_FAILURE


@dataclass(frozen=True)
class ReviewRequiredOutcome:
    code: str
    message: str
    findings: tuple[ValidationIssue, ...] = ()
    retryable: bool = False
    details: dict[str, Any] | None = None
    kind: ProcessingOutcomeKind = ProcessingOutcomeKind.REVIEW_REQUIRED


DomainOutcome = (
    DomainFailure | TechnicalFailure | BusinessValidationFailure | ReviewRequiredOutcome
)
