import asyncio
import json
from pathlib import Path
from uuid import uuid4

from httpx import ASGITransport, AsyncClient

from doceng.bootstrap import create_app
from doceng.config import Settings
from doceng.worker.runner import create_worker, write_worker_heartbeat


async def main() -> None:
    repository_root = Path(__file__).resolve().parents[1]
    data_root = repository_root / "var" / "doceng"
    settings = Settings(
        data_root=data_root,
        input_root=repository_root / "sample-data",
        max_queue_capacity=20,
    )
    trace_id = uuid4()
    write_worker_heartbeat(settings)

    async with AsyncClient(
        transport=ASGITransport(app=create_app(settings)),
        base_url="http://test",
    ) as client:
        accepted = await client.post(
            "/v1/document-requests",
            headers={
                "trace-id": str(trace_id),
                "requestor-id": "e2e-demo",
            },
            json={
                "documents": [
                    {
                        "document_id": "invoice-1",
                        "storage_info": {
                            "storage_type": "local_filesystem",
                            "path": "invoices/invoice-1.pdf",
                            "content_type": "application/pdf",
                        },
                        "document_type": "invoice",
                    },
                    {
                        "document_id": "pay-1",
                        "storage_info": {
                            "storage_type": "local_filesystem",
                            "path": "payslips/pay-1.pdf",
                            "content_type": "application/pdf",
                        },
                        "document_type": "invoice",
                    },
                    {
                        "document_id": "unknown-1",
                        "storage_info": {
                            "storage_type": "local_filesystem",
                            "path": "fixtures/unknown.pdf",
                            "content_type": "application/pdf",
                        },
                        "document_type": "invoice",
                    },
                ],
                "additional_info": {"source": "synthetic-e2e"},
            },
        )
        assert accepted.status_code == 202
        queued = await client.get(f"/v1/document-requests/{trace_id}/status")
        assert queued.status_code == 200
        assert queued.json()["status"] == "QUEUED"

        health = await client.get("/health")
        readiness = await client.get("/ready")
        diagnostics = await client.get("/v1/diagnostics")

        worker = create_worker(settings)
        assert worker.process_next()
        status_response = None
        for _ in range(20):
            status_response = await client.get(
                f"/v1/document-requests/{trace_id}/status"
            )
            if status_response.json()["status"] in {"COMPLETED", "FAILED"}:
                break
            await asyncio.sleep(0.01)
        result = await client.get(f"/v1/document-requests/{trace_id}/result")

        assert status_response is not None
        assert status_response.status_code == 200
        assert status_response.json()["status"] == "COMPLETED"
        assert result.status_code == 200

        status_by_document = {
            document["document_id"]: document["status"]
            for document in status_response.json()["documents"]
        }
        assert status_by_document == {
            "invoice-1": "COMPLETED",
            "pay-1": "NEEDS_REVIEW",
            "unknown-1": "NEEDS_REVIEW",
        }
        results_by_document = {
            document["document_id"]: document for document in result.json()["documents"]
        }
        assert results_by_document["invoice-1"]["extracted_info"]["invoice_number"] == (
            "INV-22"
        )
        payslip_extraction = results_by_document["pay-1"]["extracted_info"]
        assert payslip_extraction["employee_name"] == "Ada Lovelace"
        assert "invoice_number" not in payslip_extraction
        assert results_by_document["pay-1"]["errors"][0]["code"] == (
            "declared_type_mismatch"
        )
        assert results_by_document["unknown-1"]["errors"][0]["code"] == (
            "document_unclassified"
        )

    audit_path = data_root / "audit" / f"{trace_id}.jsonl"
    audit_events = [
        json.loads(line) for line in audit_path.read_text(encoding="utf-8").splitlines()
    ]
    relevant_events = [
        event
        for event in audit_events
        if event["event_type"]
        in {
            "document_classification",
            "document_mock_extraction",
        }
    ]
    assert any(
        event["event_type"] == "document_classification"
        and event["document_id"] == "unknown-1"
        for event in audit_events
    )
    assert any(
        event["event_type"] == "document_mock_extraction"
        and event["document_id"] == "pay-1"
        for event in audit_events
    )
    audit_evidence = [
        {
            "event_type": event["event_type"],
            "document_id": event.get("document_id"),
            "mock": event.get("llm_request", {}).get("mock"),
            "token_estimate": event.get("token_info", {}).get("estimated"),
        }
        for event in relevant_events
    ]

    print(
        json.dumps(
            {
                "trace_id": str(trace_id),
                "accepted": accepted.json(),
                "initial_status": queued.json(),
                "health": health.json(),
                "readiness": readiness.json(),
                "diagnostics": diagnostics.json(),
                "final_status": status_response.json(),
                "result": result.json(),
                "audit_evidence": audit_evidence,
                "runtime_files": {
                    "audit": str(audit_path),
                    "ledger": str(data_root / "ledger" / f"{trace_id}.json"),
                    "result": str(data_root / "results" / f"{trace_id}.json"),
                    "completed_queue": str(
                        data_root / "queue" / "completed" / f"{trace_id}.json"
                    ),
                },
            },
            indent=2,
        )
    )


if __name__ == "__main__":
    asyncio.run(main())
