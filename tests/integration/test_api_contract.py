from pathlib import Path
from uuid import uuid4

import pytest
import yaml
from httpx import ASGITransport, AsyncClient

from doceng.api.main import create_app
from doceng.config import Settings

OPENAPI_PATH = Path(__file__).parents[2] / "docs" / "openapi.yaml"


def _submission_body() -> dict[str, object]:
    return {
        "documents": [
            {
                "document_id": "invoice-1",
                "storage_info": {
                    "storage_type": "local_filesystem",
                    "path": "invoices/invoice-1.pdf",
                    "file_name": "invoice-1.pdf",
                    "content_type": "application/pdf",
                },
                "document_type": "invoice",
            }
        ],
        "additional_info": {"source_system": "test", "custom": {"case": 12}},
    }


def _headers(requestor_id: str = "test-client") -> dict[str, str]:
    return {
        "trace-id": str(uuid4()),
        "requestor-id": requestor_id,
    }


def test_checked_in_openapi_matches_fastapi_contract() -> None:
    checked_in = yaml.safe_load(OPENAPI_PATH.read_text(encoding="utf-8"))
    assert checked_in == create_app().openapi()

    post = checked_in["paths"]["/v1/document-requests"]["post"]
    headers = {parameter["name"] for parameter in post["parameters"]}
    schemas = checked_in["components"]["schemas"]
    result_document_fields = schemas["DocumentResult"]["properties"]

    assert headers == {"trace-id", "requestor-id"}
    assert {"202", "409", "422", "429", "501"} <= post["responses"].keys()
    assert schemas["StorageType"]["enum"] == ["local_filesystem", "s3", "gcs"]
    assert schemas["DocumentType"]["enum"] == ["payslips", "invoice"]
    assert {"extracted_info", "errors"} <= result_document_fields.keys()
    assert "errors" in schemas["RequestResultResponse"]["properties"]


@pytest.mark.anyio
async def test_duplicate_document_ids_have_structured_validation_error() -> None:
    body = _submission_body()
    body["documents"] = [body["documents"][0], body["documents"][0]]

    async with AsyncClient(
        transport=ASGITransport(app=create_app()),
        base_url="http://test",
    ) as client:
        response = await client.post(
            "/v1/document-requests",
            headers=_headers(),
            json=body,
        )

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "REQUEST_VALIDATION_ERROR"
    assert response.json()["issues"]


@pytest.mark.anyio
async def test_rate_limit_is_configurable_per_requestor() -> None:
    app = create_app(
        Settings(
            rate_limit_requests=2,
            rate_limit_window_seconds=60,
        )
    )
    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://test",
    ) as client:
        first = await client.post(
            "/v1/document-requests",
            headers=_headers("requestor-a"),
            json=_submission_body(),
        )
        second = await client.post(
            "/v1/document-requests",
            headers=_headers("requestor-a"),
            json=_submission_body(),
        )
        blocked = await client.post(
            "/v1/document-requests",
            headers=_headers("requestor-a"),
            json=_submission_body(),
        )
        separate_requestor = await client.post(
            "/v1/document-requests",
            headers=_headers("requestor-b"),
            json=_submission_body(),
        )

    assert first.status_code == second.status_code == 501
    assert first.headers["ratelimit-limit"] == "2"
    assert second.headers["ratelimit-remaining"] == "0"
    assert blocked.status_code == 429
    assert blocked.headers["retry-after"]
    assert blocked.json()["error"]["code"] == "RATE_LIMIT_EXCEEDED"
    assert separate_requestor.status_code == 501


@pytest.mark.anyio
async def test_submission_and_polling_routes_are_explicitly_unimplemented() -> None:
    async with AsyncClient(
        transport=ASGITransport(app=create_app()),
        base_url="http://test",
    ) as client:
        trace_id = uuid4()
        submit = await client.post(
            "/v1/document-requests",
            headers={"trace-id": str(trace_id), "requestor-id": "test-client"},
            json=_submission_body(),
        )
        status_response = await client.get(
            f"/v1/document-requests/{trace_id}/status",
        )
        result_response = await client.get(
            f"/v1/document-requests/{trace_id}/result",
        )

    assert submit.status_code == 501
    assert submit.json()["trace_id"] == str(trace_id)
    assert status_response.status_code == result_response.status_code == 501
    assert status_response.json()["trace_id"] == result_response.json()["trace_id"]
    assert status_response.json()["trace_id"] == str(trace_id)
