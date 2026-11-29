from pathlib import Path

import pytest
from pypdf import PdfWriter

from doceng.domain.enums import DocumentType, StorageType
from doceng.domain.errors import DocumentVerificationFailure
from doceng.domain.models import DocumentReference, StorageReference
from doceng.infrastructure.document_verification import LocalPdfDocumentVerifier


def _reference(path: str = "invoice.pdf") -> DocumentReference:
    return DocumentReference(
        document_id="document-1",
        storage=StorageReference(
            storage_type=StorageType.LOCAL_FILESYSTEM,
            path=path,
            content_type="application/pdf",
        ),
        declared_type=DocumentType.INVOICE,
    )


def _write_pdf(path: Path, title: str = "invoice") -> None:
    writer = PdfWriter()
    writer.add_blank_page(width=72, height=72)
    writer.add_metadata({"/Title": title})
    with path.open("wb") as output:
        writer.write(output)


def test_local_verifier_checks_pdf_and_per_document_size(tmp_path: Path) -> None:
    source = tmp_path / "invoice.pdf"
    _write_pdf(source)
    verifier = LocalPdfDocumentVerifier(
        tmp_path,
        max_document_size_bytes=source.stat().st_size,
    )

    verified = verifier.verify(_reference())

    assert verified.size_bytes == source.stat().st_size
    assert verified.media_type == "application/pdf"
    assert verified.content == source.read_bytes()

    with pytest.raises(DocumentVerificationFailure, match="size limit"):
        LocalPdfDocumentVerifier(
            tmp_path,
            max_document_size_bytes=source.stat().st_size - 1,
        ).verify(_reference())


def test_local_verifier_rejects_missing_corrupt_and_escaping_files(tmp_path) -> None:
    verifier = LocalPdfDocumentVerifier(tmp_path, max_document_size_bytes=100)

    with pytest.raises(DocumentVerificationFailure, match="not found"):
        verifier.verify(_reference())

    (tmp_path / "invoice.pdf").write_bytes(b"not a pdf")
    with pytest.raises(DocumentVerificationFailure, match="complete PDF"):
        verifier.verify(_reference())

    outside = tmp_path.parent / "outside.pdf"
    _write_pdf(outside)
    try:
        (tmp_path / "escape.pdf").symlink_to(outside)
    except OSError:
        pytest.skip("Symlinks are unavailable on this filesystem")
    with pytest.raises(DocumentVerificationFailure, match="input root"):
        verifier.verify(_reference("escape.pdf"))
