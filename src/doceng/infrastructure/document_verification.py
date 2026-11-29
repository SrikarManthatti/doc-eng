from io import BytesIO
from pathlib import Path

from pypdf import PdfReader
from pypdf.errors import PdfReadError, PdfStreamError

from doceng.domain.enums import StorageType
from doceng.domain.errors import DocumentVerificationFailure
from doceng.domain.models import DocumentReference, VerifiedDocument


class LocalPdfDocumentVerifier:
    def __init__(self, input_root: Path, max_document_size_bytes: int) -> None:
        if max_document_size_bytes < 1:
            raise ValueError("max_document_size_bytes must be positive")
        self._input_root = input_root.resolve()
        self._max_document_size_bytes = max_document_size_bytes

    def verify(self, reference: DocumentReference) -> VerifiedDocument:
        if reference.storage.storage_type is not StorageType.LOCAL_FILESYSTEM:
            raise DocumentVerificationFailure(
                "unsupported_document_source",
                "Only local_filesystem documents are supported.",
            )

        candidate = self._input_root / reference.storage.path
        try:
            resolved = candidate.resolve(strict=True)
        except FileNotFoundError as exc:
            raise DocumentVerificationFailure(
                "document_not_found",
                f"Document {reference.document_id} was not found.",
            ) from exc

        if not resolved.is_relative_to(self._input_root):
            raise DocumentVerificationFailure(
                "document_path_outside_input_root",
                "The document path must resolve under the configured input root.",
            )
        if not resolved.is_file():
            raise DocumentVerificationFailure(
                "document_not_regular_file",
                f"Document {reference.document_id} is not a regular file.",
            )
        if resolved.suffix.lower() != ".pdf":
            raise DocumentVerificationFailure(
                "unsupported_document_format",
                "Only PDF documents are supported.",
            )

        size_bytes = resolved.stat().st_size
        if size_bytes > self._max_document_size_bytes:
            raise DocumentVerificationFailure(
                "document_size_exceeded",
                f"Document {reference.document_id} exceeds the per-document "
                "size limit.",
            )
        content = resolved.read_bytes()
        if len(content) > self._max_document_size_bytes:
            raise DocumentVerificationFailure(
                "document_size_exceeded",
                f"Document {reference.document_id} exceeds the per-document "
                "size limit.",
            )
        if not content.startswith(b"%PDF-") or b"%%EOF" not in content[-1024:]:
            raise DocumentVerificationFailure(
                "invalid_pdf",
                f"Document {reference.document_id} is not a complete PDF file.",
            )
        try:
            reader = PdfReader(BytesIO(content), strict=True)
            if reader.is_encrypted:
                raise DocumentVerificationFailure(
                    "encrypted_pdf",
                    f"Document {reference.document_id} is encrypted.",
                )
            if not reader.pages:
                raise DocumentVerificationFailure(
                    "invalid_pdf",
                    f"Document {reference.document_id} has no pages.",
                )
        except (PdfReadError, PdfStreamError, ValueError) as exc:
            raise DocumentVerificationFailure(
                "invalid_pdf",
                f"Document {reference.document_id} could not be parsed.",
            ) from exc
        if (
            reference.storage.content_type
            and reference.storage.content_type.split(";", 1)[0].strip().lower()
            != "application/pdf"
        ):
            raise DocumentVerificationFailure(
                "document_content_type_mismatch",
                f"Document {reference.document_id} content type does not match PDF.",
            )

        return VerifiedDocument(
            reference=reference,
            content=content,
            media_type="application/pdf",
            size_bytes=len(content),
        )
