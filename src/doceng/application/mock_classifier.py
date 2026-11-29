import re
from typing import Any

from doceng.domain.enums import ClassificationStatus, DocumentType
from doceng.domain.errors import ValidationIssue
from doceng.domain.models import (
    ClassificationOutcome,
    DocumentReference,
    VerifiedDocument,
)

_INVOICE_PATTERN = re.compile(r"\binvoices?\b", re.IGNORECASE)
_PAYSLIP_PATTERN = re.compile(
    r"\b(?:payslips?|pay\s+slips?|salary\s+slips?)\b",
    re.IGNORECASE,
)
_MODEL_NAME = "doceng-deterministic-mock-v1"


class DeterministicMockClassifier:
    def classify(
        self,
        reference: DocumentReference,
        verified_document: VerifiedDocument,
    ) -> ClassificationOutcome:
        text = verified_document.content.decode("latin-1")
        is_invoice = bool(_INVOICE_PATTERN.search(text))
        is_payslip = bool(_PAYSLIP_PATTERN.search(text))

        if is_invoice != is_payslip:
            category = DocumentType.INVOICE if is_invoice else DocumentType.PAYSLIPS
            prompt_id = (
                "classify-invoice-v1"
                if category is DocumentType.INVOICE
                else "classify-payslip-v1"
            )
            status = ClassificationStatus.CLASSIFIED
            confidence = 0.99
            findings: tuple[ValidationIssue, ...] = ()
        else:
            category = None
            prompt_id = "classify-document-v1"
            status = ClassificationStatus.UNCLASSIFIED
            confidence = 0.0
            findings = (
                ValidationIssue(
                    code="document_unclassified",
                    message=(
                        "The deterministic classifier could not identify an invoice "
                        "or payslip."
                    ),
                    location=(reference.document_id,),
                ),
            )

        prompt = {
            DocumentType.INVOICE: (
                "Classify the verified document as an invoice. "
                "Return only the invoice category."
            ),
            DocumentType.PAYSLIPS: (
                "Classify the verified document as a payslip. "
                "Return only the payslips category."
            ),
            None: (
                "Classify the verified document as an invoice or payslip. "
                "Return only the matching category."
            ),
        }[category]
        response: dict[str, Any] = {
            "mock": True,
            "category": category.value if category is not None else None,
            "status": status.value,
            "confidence": confidence,
        }
        input_tokens = max(1, (len(prompt) + verified_document.size_bytes) // 4)
        output_tokens = max(1, len(str(response)) // 4)
        return ClassificationOutcome(
            document_type_ai=category,
            confidence=confidence,
            status=status,
            findings=findings,
            metadata={
                "classifier_version": "1",
                "prompt_id": prompt_id,
                "prompt_version": "1",
                "model_name": _MODEL_NAME,
                "mock_prompt": prompt,
                "mock_response": response,
                "token_info": {
                    "input": input_tokens,
                    "output": output_tokens,
                    "total": input_tokens + output_tokens,
                    "estimated": True,
                },
            },
        )
