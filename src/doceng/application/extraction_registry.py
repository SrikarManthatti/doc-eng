from doceng.domain.enums import DocumentType
from doceng.domain.models import ExtractionField, ExtractionSchema

_SCHEMAS = {
    DocumentType.INVOICE: ExtractionSchema(
        category=DocumentType.INVOICE,
        version="1",
        fields=(
            ExtractionField("invoice_number", "string", format="non_empty"),
            ExtractionField("invoice_date", "string", format="iso_date"),
            ExtractionField("total_amount", "string", format="decimal"),
            ExtractionField("currency", "string", format="currency_code"),
            ExtractionField(
                "supplier_reference",
                "string",
                required=False,
                format="non_empty",
            ),
        ),
    ),
    DocumentType.PAYSLIPS: ExtractionSchema(
        category=DocumentType.PAYSLIPS,
        version="1",
        fields=(
            ExtractionField("employee_name", "string", format="non_empty"),
            ExtractionField("pay_period", "string", format="year_month"),
            ExtractionField("gross_pay", "string", format="decimal"),
            ExtractionField("net_pay", "string", format="decimal"),
            ExtractionField("currency", "string", format="currency_code"),
            ExtractionField(
                "department",
                "string",
                required=False,
                format="non_empty",
            ),
        ),
    ),
}


class ExtractionSchemaRegistry:
    def schema_for(self, document_type: object) -> ExtractionSchema | None:
        if not isinstance(document_type, DocumentType):
            return None
        return _SCHEMAS.get(document_type)

    def selected_fields(self, document_type: object) -> tuple[str, ...]:
        schema = self.schema_for(document_type)
        if schema is None:
            return ()
        return tuple(field.name for field in schema.fields)
