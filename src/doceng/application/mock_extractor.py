import hashlib
import re
from time import perf_counter
from typing import Any

from doceng.domain.enums import DocumentType
from doceng.domain.errors import DomainValidationError
from doceng.domain.models import ExtractionRequest, ExtractionResult

_INVOICE_NUMBER = re.compile(
    r"\binvoice[\s_-]*(?:number|no\.?|#)\s*[:=#-]?\s*([A-Z0-9][A-Z0-9/_-]*)",
    re.IGNORECASE,
)
_ISO_DATE = re.compile(r"\b(?:invoice[_ ]date|date)\s*[:=]\s*(\d{4}-\d{2}-\d{2})")
_AMOUNT = re.compile(r"\b(?:total[_ ]amount|total)\s*[:=$ ]+\s*(\d+\.\d{2})")
_CURRENCY = re.compile(r"\bcurrency\s*[:=]\s*([A-Z]{3})\b", re.IGNORECASE)
_SUPPLIER_REFERENCE = re.compile(
    r"\bsupplier[_ ]reference\s*[:=]\s*([A-Z0-9/_-]+)", re.IGNORECASE
)
_EMPLOYEE_NAME = re.compile(
    r"\bemployee[_ ]name\s*[:=]\s*([A-Za-z][A-Za-z '-]{0,80})",
    re.IGNORECASE,
)
_PAY_PERIOD = re.compile(r"\bpay[_ ]period\s*[:=]\s*(\d{4}-\d{2})")
_GROSS_PAY = re.compile(r"\bgross[_ ]pay\s*[:=$ ]+\s*(\d+\.\d{2})")
_NET_PAY = re.compile(r"\bnet[_ ]pay\s*[:=$ ]+\s*(\d+\.\d{2})")
_DEPARTMENT = re.compile(
    r"\bdepartment\s*[:=]\s*([A-Za-z][A-Za-z &'-]{0,80})", re.IGNORECASE
)


class DeterministicMockExtractor:
    def extract(self, request: ExtractionRequest) -> ExtractionResult:
        category = request.classification.category
        if category is None:
            raise DomainValidationError(
                "mock extraction requires a classified category"
            )
        if category is not request.schema.category:
            raise DomainValidationError(
                "mock extraction schema does not match category"
            )

        started = perf_counter()
        text = _decode_mock_pdf_literal_escapes(
            request.verified_document.content.decode("latin-1")
        )
        digest = hashlib.sha256(request.verified_document.content).hexdigest()[:8]
        if category is DocumentType.INVOICE:
            values = self._invoice_values(text, digest)
            prompt_id = "extract-invoice-v1"
            prompt = (
                "[MOCK ONLY] Extract the selected invoice fields from the verified "
                "document. Do not call a model or external service."
            )
        elif category is DocumentType.PAYSLIPS:
            values = self._payslip_values(text)
            prompt_id = "extract-payslips-v1"
            prompt = (
                "[MOCK ONLY] Extract the selected payslip fields from the verified "
                "document. Do not call a model or external service."
            )
        else:
            raise DomainValidationError("mock extraction category is unsupported")

        extracted = {
            field_name: values[field_name]
            for field_name in request.selected_fields
            if field_name in values and values[field_name] is not None
        }
        response: dict[str, Any] = {
            "mock": True,
            "category": category.value,
            "schema_version": request.schema.version,
            "extracted_fields": extracted,
        }
        token_input = max(
            1,
            (len(prompt) + len(request.verified_document.content)) // 4,
        )
        token_output = max(1, len(str(response)) // 4)
        return ExtractionResult(
            extracted_info=extracted,
            mock_metadata={
                "mode": "deterministic_mock",
                "extractor_version": "1",
                "model_name": "doceng-mock-extractor-v1",
                "prompt_id": prompt_id,
                "prompt_version": "1",
                "mock_prompt": prompt,
                "mock_response": response,
                "token_info": {
                    "input": token_input,
                    "output": token_output,
                    "total": token_input + token_output,
                    "estimated": True,
                },
                "duration_seconds": perf_counter() - started,
            },
        )

    @staticmethod
    def _invoice_values(text: str, digest: str) -> dict[str, str | None]:
        return {
            "invoice_number": _capture(_INVOICE_NUMBER, text) or f"MOCK-{digest}",
            "invoice_date": _capture(_ISO_DATE, text) or "2025-01-15",
            "total_amount": _capture(_AMOUNT, text) or "125.00",
            "currency": (_capture(_CURRENCY, text) or "AUD").upper(),
            "supplier_reference": _capture(_SUPPLIER_REFERENCE, text),
        }

    @staticmethod
    def _payslip_values(text: str) -> dict[str, str | None]:
        return {
            "employee_name": _capture(_EMPLOYEE_NAME, text) or "Mock Employee",
            "pay_period": _capture(_PAY_PERIOD, text) or "2025-01",
            "gross_pay": _capture(_GROSS_PAY, text) or "1500.00",
            "net_pay": _capture(_NET_PAY, text) or "1200.00",
            "currency": (_capture(_CURRENCY, text) or "AUD").upper(),
            "department": _capture(_DEPARTMENT, text),
        }


def _capture(pattern: re.Pattern[str], text: str) -> str | None:
    match = pattern.search(text)
    if match is None:
        return None
    return match.group(1).strip()


def _decode_mock_pdf_literal_escapes(text: str) -> str:
    return re.sub(
        r"\\([0-7]{3})",
        lambda match: chr(int(match.group(1), 8)),
        text,
    )
