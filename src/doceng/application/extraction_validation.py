import re
from datetime import date
from typing import Any

from doceng.domain.errors import ValidationIssue
from doceng.domain.models import ExtractionSchema

_DECIMAL = re.compile(r"^-?\d+\.\d{2}$")
_CURRENCY_CODE = re.compile(r"^[A-Z]{3}$")
_YEAR_MONTH = re.compile(r"^\d{4}-(0[1-9]|1[0-2])$")


class ExtractionValidator:
    def validate(
        self,
        extracted_info: dict[str, Any],
        schema: ExtractionSchema,
        document_id: str,
    ) -> tuple[ValidationIssue, ...]:
        issues: list[ValidationIssue] = []
        fields_by_name = {field.name: field for field in schema.fields}

        for field in schema.fields:
            if field.name not in extracted_info:
                if field.required:
                    issues.append(
                        ValidationIssue(
                            code="required_field_missing",
                            message=f"Required field '{field.name}' is missing.",
                            location=(document_id, field.name),
                        )
                    )
                continue

            value = extracted_info[field.name]
            if not self._has_type(value, field.value_type):
                issues.append(
                    ValidationIssue(
                        code="field_type_invalid",
                        message=f"Field '{field.name}' must be {field.value_type}.",
                        location=(document_id, field.name),
                    )
                )
                continue

            if not self._matches_format(value, field.format):
                issues.append(
                    ValidationIssue(
                        code="field_format_invalid",
                        message=f"Field '{field.name}' has an invalid format.",
                        location=(document_id, field.name),
                    )
                )

        for field_name in extracted_info.keys() - fields_by_name.keys():
            issues.append(
                ValidationIssue(
                    code="unexpected_field",
                    message=f"Field '{field_name}' is not in the selected schema.",
                    location=(document_id, field_name),
                )
            )
        return tuple(issues)

    @staticmethod
    def _has_type(value: Any, value_type: str) -> bool:
        return {
            "string": lambda item: isinstance(item, str),
            "integer": lambda item: (
                isinstance(item, int) and not isinstance(item, bool)
            ),
            "number": lambda item: (
                isinstance(item, int | float) and not isinstance(item, bool)
            ),
            "boolean": lambda item: isinstance(item, bool),
        }.get(value_type, lambda _: False)(value)

    @staticmethod
    def _matches_format(value: Any, value_format: str | None) -> bool:
        if value_format is None:
            return True
        if not isinstance(value, str):
            return False
        if value_format == "non_empty":
            return bool(value.strip())
        if value_format == "decimal":
            return bool(_DECIMAL.fullmatch(value))
        if value_format == "currency_code":
            return bool(_CURRENCY_CODE.fullmatch(value))
        if value_format == "year_month":
            return bool(_YEAR_MONTH.fullmatch(value))
        if value_format == "iso_date":
            try:
                return date.fromisoformat(value).isoformat() == value
            except ValueError:
                return False
        return False
