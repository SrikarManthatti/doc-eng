import pytest

from doceng.application.extraction_registry import ExtractionSchemaRegistry
from doceng.application.extraction_validation import ExtractionValidator
from doceng.application.mock_extractor import DeterministicMockExtractor
from doceng.domain.enums import ClassificationStatus, DocumentType, StorageType
from doceng.domain.errors import DomainValidationError
from doceng.domain.models import (
    ClassificationOutcome,
    DocumentReference,
    ExtractionRequest,
    StorageReference,
    VerifiedDocument,
)


def _reference(declared_type: DocumentType) -> DocumentReference:
    return DocumentReference(
        document_id="document-1",
        storage=StorageReference(
            storage_type=StorageType.LOCAL_FILESYSTEM,
            path="document.pdf",
        ),
        declared_type=declared_type,
    )


def test_registry_exposes_versioned_invoice_and_payslip_schemas() -> None:
    registry = ExtractionSchemaRegistry()

    invoice = registry.schema_for(DocumentType.INVOICE)
    payslip = registry.schema_for(DocumentType.PAYSLIPS)

    assert invoice is not None
    assert invoice.version == "1"
    assert "invoice_number" in registry.selected_fields(DocumentType.INVOICE)
    assert payslip is not None
    assert payslip.version == "1"
    assert "employee_name" in registry.selected_fields(DocumentType.PAYSLIPS)
    assert registry.schema_for("unsupported") is None
    assert registry.selected_fields("unsupported") == ()


def test_mock_extractor_routes_from_classifier_not_declared_type() -> None:
    reference = _reference(DocumentType.INVOICE)
    verified = VerifiedDocument(
        reference=reference,
        content=b"%PDF-1.7 payslip employee_name: Ada Lovelace %%EOF",
        media_type="application/pdf",
        size_bytes=64,
    )
    classification = ClassificationOutcome(
        document_type_ai=DocumentType.PAYSLIPS,
        confidence=0.99,
    )
    schema = ExtractionSchemaRegistry().schema_for(DocumentType.PAYSLIPS)
    assert schema is not None

    request = ExtractionRequest(
        document_reference=reference,
        classification=classification,
        schema=schema,
        selected_fields=tuple(field.name for field in schema.fields),
        verified_document=verified,
    )
    extractor = DeterministicMockExtractor()
    result = extractor.extract(request)
    repeated = extractor.extract(request)

    assert result.extracted_info["employee_name"] == "Ada Lovelace"
    assert repeated.extracted_info == result.extracted_info
    assert "invoice_number" not in result.extracted_info
    assert result.mock_metadata["prompt_id"] == "extract-payslips-v1"
    assert result.mock_metadata["prompt_version"] == "1"
    assert result.mock_metadata["mock_response"]["mock"] is True
    assert result.mock_metadata["token_info"]["estimated"] is True
    assert result.mock_metadata["duration_seconds"] >= 0


def test_extraction_request_blocks_unclassified_or_wrong_schema() -> None:
    reference = _reference(DocumentType.INVOICE)
    verified = VerifiedDocument(
        reference=reference,
        content=b"synthetic",
        media_type="application/pdf",
        size_bytes=9,
    )
    schema = ExtractionSchemaRegistry().schema_for(DocumentType.INVOICE)
    assert schema is not None

    with pytest.raises(DomainValidationError, match="successful classification"):
        ExtractionRequest(
            document_reference=reference,
            classification=ClassificationOutcome(
                document_type_ai=None,
                confidence=0.0,
                status=ClassificationStatus.UNCLASSIFIED,
            ),
            schema=schema,
            selected_fields=("invoice_number",),
            verified_document=verified,
        )
    with pytest.raises(DomainValidationError, match="must match"):
        ExtractionRequest(
            document_reference=reference,
            classification=ClassificationOutcome(
                document_type_ai=DocumentType.PAYSLIPS,
                confidence=0.99,
            ),
            schema=schema,
            selected_fields=("invoice_number",),
            verified_document=verified,
        )


def test_validator_reports_required_type_and_format_findings_only() -> None:
    schema = ExtractionSchemaRegistry().schema_for(DocumentType.INVOICE)
    assert schema is not None

    findings = ExtractionValidator().validate(
        {
            "invoice_number": 12,
            "invoice_date": "2025-02-30",
            "total_amount": "12.5",
            "extra": "not in schema",
        },
        schema,
        "document-1",
    )

    codes = {finding.code for finding in findings}
    assert codes == {
        "field_type_invalid",
        "field_format_invalid",
        "required_field_missing",
        "unexpected_field",
    }
    assert all(finding.location[0] == "document-1" for finding in findings)
    assert (
        ExtractionValidator().validate(
            {
                "invoice_number": "INV-1",
                "invoice_date": "2025-02-28",
                "total_amount": "12.50",
                "currency": "AUD",
            },
            schema,
            "document-1",
        )
        == ()
    )
