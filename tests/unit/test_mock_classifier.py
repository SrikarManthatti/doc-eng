from doceng.application.mock_classifier import DeterministicMockClassifier
from doceng.domain.enums import (
    ClassificationStatus,
    DocumentType,
    StorageType,
)
from doceng.domain.models import DocumentReference, StorageReference, VerifiedDocument


def _verified(content: bytes) -> tuple[DocumentReference, VerifiedDocument]:
    reference = DocumentReference(
        document_id="document-1",
        storage=StorageReference(
            storage_type=StorageType.LOCAL_FILESYSTEM,
            path="document.pdf",
        ),
        declared_type=DocumentType.INVOICE,
    )
    return reference, VerifiedDocument(
        reference=reference,
        content=content,
        media_type="application/pdf",
        size_bytes=len(content),
    )


def test_classifier_deterministically_classifies_supported_categories() -> None:
    classifier = DeterministicMockClassifier()
    invoice = _verified(b"%PDF-1.4 invoice %%EOF")
    payslip = _verified(b"%PDF-1.4 salary slip %%EOF")

    invoice_result = classifier.classify(*invoice)
    payslip_result = classifier.classify(*payslip)

    assert invoice_result.category is DocumentType.INVOICE
    assert invoice_result.confidence == 0.99
    assert invoice_result.metadata["prompt_id"] == "classify-invoice-v1"
    assert payslip_result.category is DocumentType.PAYSLIPS
    assert payslip_result.metadata["prompt_id"] == "classify-payslip-v1"
    assert invoice_result == classifier.classify(*invoice)


def test_classifier_returns_typed_unclassified_outcome_and_estimates() -> None:
    reference, verified = _verified(b"%PDF-1.4 unrelated document %%EOF")

    result = DeterministicMockClassifier().classify(reference, verified)

    assert result.status is ClassificationStatus.UNCLASSIFIED
    assert result.category is None
    assert result.findings[0].code == "document_unclassified"
    assert result.metadata["token_info"]["estimated"] is True
