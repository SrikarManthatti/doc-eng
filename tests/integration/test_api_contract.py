import json
import logging
from pathlib import Path
from uuid import uuid4

import pytest
import yaml
from httpx import ASGITransport, AsyncClient
from pypdf import PdfWriter

from doceng.api.logging import JsonLogFormatter
from doceng.bootstrap import create_app
from doceng.config import Settings

OPENAPI_PATH = Path(__file__).parents[2] / "openapi" / "openapi.yaml"


@pytest.fixture(autouse=True)
def isolate_filesystem_state(monkeypatch, tmp_path) -> None:
    monkeypatch.setenv("DOCENG_DATA_ROOT", str(tmp_path))
    input_root = tmp_path / "input"
    invoice = input_root / "invoices" / "invoice-1.pdf"
    invoice.parent.mkdir(parents=True)
    writer = PdfWriter()
    writer.add_blank_page(width=72, height=72)
    writer.add_metadata({"/Title": "invoice"})
    with invoice.open("wb") as output:
        writer.write(output)
    monkeypatch.setenv("DOCENG_INPUT_ROOT", str(input_root))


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
    assert "/v1/document-requests/{trace_id}" in checked_in["paths"]
    headers = {parameter["name"] for parameter in post["parameters"]}
    schemas = checked_in["components"]["schemas"]
    result_document_fields = schemas["DocumentResult"]["properties"]

    assert headers == {"trace-id", "requestor-id"}
    assert {"202", "409", "422", "429", "503"} <= post["responses"].keys()
    assert "501" not in post["responses"]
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
async def test_valid_submission_is_accepted_and_polling_uses_services() -> None:
    trace_id = uuid4()
    async with AsyncClient(
        transport=ASGITransport(app=create_app()),
        base_url="http://test",
    ) as client:
        accepted = await client.post(
            "/v1/document-requests",
            headers={"trace-id": str(trace_id), "requestor-id": "test-client"},
            json=_submission_body(),
        )
        status_response = await client.get(f"/v1/document-requests/{trace_id}/status")
        status_alias = await client.get(f"/v1/document-requests/{trace_id}")
        result_response = await client.get(f"/v1/document-requests/{trace_id}/result")

    assert accepted.status_code == 202
    assert accepted.json() == {
        "trace_id": str(trace_id),
        "status": "QUEUED",
        "status_url": f"/v1/document-requests/{trace_id}/status",
        "result_url": f"/v1/document-requests/{trace_id}/result",
    }
    assert status_response.status_code == 200
    assert status_alias.status_code == 200
    assert status_response.json()["status"] == "QUEUED"
    assert status_response.json()["documents"] == [
        {"document_id": "invoice-1", "status": "PENDING", "errors": []}
    ]
    assert result_response.status_code == 200
    assert result_response.json()["documents"][0]["extracted_info"] == {}
    assert result_response.json()["errors"] == []


@pytest.mark.anyio
async def test_filesystem_state_survives_app_restart() -> None:
    trace_id = uuid4()
    headers = {"trace-id": str(trace_id), "requestor-id": "test-client"}
    async with AsyncClient(
        transport=ASGITransport(app=create_app()),
        base_url="http://test",
    ) as client:
        accepted = await client.post(
            "/v1/document-requests",
            headers=headers,
            json=_submission_body(),
        )

    async with AsyncClient(
        transport=ASGITransport(app=create_app()),
        base_url="http://test",
    ) as client:
        status = await client.get(f"/v1/document-requests/{trace_id}/status")
        result = await client.get(f"/v1/document-requests/{trace_id}/result")
        duplicate = await client.post(
            "/v1/document-requests",
            headers=headers,
            json=_submission_body(),
        )

    assert accepted.status_code == 202
    assert status.status_code == 200
    assert status.json()["status"] == "QUEUED"
    assert result.status_code == 200
    assert result.json()["documents"][0]["document_id"] == "invoice-1"
    assert duplicate.status_code == 409


@pytest.mark.anyio
async def test_duplicate_trace_id_returns_structured_conflict() -> None:
    app = create_app()
    trace_id = uuid4()
    original_body = _submission_body()
    duplicate_body = _submission_body()
    duplicate_body["additional_info"] = {"overwritten": True}
    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://test",
    ) as client:
        first = await client.post(
            "/v1/document-requests",
            headers={"trace-id": str(trace_id), "requestor-id": "test-client"},
            json=original_body,
        )
        duplicate = await client.post(
            "/v1/document-requests",
            headers={"trace-id": str(trace_id), "requestor-id": "test-client"},
            json=duplicate_body,
        )
        result = await client.get(f"/v1/document-requests/{trace_id}/result")

    assert first.status_code == 202
    assert duplicate.status_code == 409
    assert duplicate.json()["trace_id"] == str(trace_id)
    assert duplicate.json()["error"]["code"] == "trace_id_already_exists"
    assert result.json()["additional_info"] == original_body["additional_info"]


@pytest.mark.anyio
async def test_invalid_document_reference_returns_validation_error() -> None:
    body = _submission_body()
    body["documents"][0]["storage_info"]["path"] = "../outside.pdf"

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
async def test_unimplemented_storage_type_returns_validation_error() -> None:
    body = _submission_body()
    body["documents"][0]["storage_info"]["storage_type"] = "s3"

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
async def test_queue_capacity_rejection_is_structured_and_configurable(
    tmp_path,
) -> None:
    app = create_app(Settings(max_queue_capacity=1))
    accepted_trace_id = uuid4()
    rejected_trace_id = uuid4()
    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://test",
    ) as client:
        accepted = await client.post(
            "/v1/document-requests",
            headers={
                "trace-id": str(accepted_trace_id),
                "requestor-id": "test",
            },
            json=_submission_body(),
        )
        rejected = await client.post(
            "/v1/document-requests",
            headers={
                "trace-id": str(rejected_trace_id),
                "requestor-id": "test",
            },
            json=_submission_body(),
        )

    assert accepted.status_code == 202
    assert rejected.status_code == 503
    assert rejected.json()["error"]["code"] == "queue_capacity_exceeded"
    assert rejected.json()["error"]["retryable"] is True
    assert not (tmp_path / "ledger" / f"{rejected_trace_id}.json").exists()
    assert not (tmp_path / "results" / f"{rejected_trace_id}.json").exists()


@pytest.mark.anyio
async def test_configured_document_count_limit_is_enforced() -> None:
    app = create_app(Settings(max_documents=1))
    body = _submission_body()
    second_document = dict(body["documents"][0])
    second_document["document_id"] = "invoice-2"
    body["documents"].append(second_document)

    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://test",
    ) as client:
        response = await client.post(
            "/v1/document-requests",
            headers=_headers(),
            json=body,
        )

    assert response.status_code == 422
    assert response.json()["error"]["message"] == (
        "The request exceeds the 1-document limit."
    )


@pytest.mark.anyio
async def test_rate_limit_is_configurable_per_requestor() -> None:
    app = create_app(
        Settings(
            rate_limit_requests=1,
            rate_limit_window_seconds=60,
            max_queue_capacity=10,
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

    assert first.status_code == 202
    assert first.headers["ratelimit-limit"] == "1"
    assert blocked.status_code == 429
    assert blocked.headers["retry-after"]
    assert blocked.json()["error"]["code"] == "RATE_LIMIT_EXCEEDED"
    assert separate_requestor.status_code == 202


@pytest.mark.anyio
async def test_unknown_trace_id_returns_not_found() -> None:
    async with AsyncClient(
        transport=ASGITransport(app=create_app()),
        base_url="http://test",
    ) as client:
        response = await client.get(f"/v1/document-requests/{uuid4()}/status")

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "request_not_found"


@pytest.mark.anyio
async def test_health_readiness_and_safe_diagnostics(tmp_path) -> None:
    settings = Settings(
        data_root=tmp_path,
        input_root=tmp_path / "input",
        max_queue_capacity=7,
        rate_limit_requests=2,
    )
    app = create_app(settings)
    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://test",
    ) as client:
        health = await client.get("/health")
        readiness_before_worker = await client.get("/ready")
        diagnostics = await client.get("/v1/diagnostics")

    assert health.status_code == 200
    assert health.json() == {"status": "ok", "service": "doceng"}
    assert readiness_before_worker.status_code == 503
    assert readiness_before_worker.json()["worker_status"] == "missing"
    assert diagnostics.status_code == 200
    assert diagnostics.json()["queue"]["capacity"] == 7
    assert diagnostics.json()["rate_limit"] == {
        "requests": 2,
        "window_seconds": 60,
    }
    assert "data_root" not in diagnostics.json()["runtime"]


def test_application_logs_are_structured_and_correlate_by_trace_and_document() -> None:
    record = logging.LogRecord(
        "doceng.application",
        logging.INFO,
        __file__,
        1,
        "document stage completed",
        (),
        None,
    )
    record.trace_id = "11111111-1111-1111-1111-111111111111"
    record.document_id = "invoice-1"
    record.event = "document_completed"
    record.stage = "validation"
    record.outcome = "success"

    payload = json.loads(JsonLogFormatter().format(record))

    assert payload["logger"] == "doceng.application"
    assert payload["trace_id"].endswith("111111111111")
    assert payload["document_id"] == "invoice-1"
    assert payload["event"] == "document_completed"
    assert payload["stage"] == "validation"
    assert payload["outcome"] == "success"
