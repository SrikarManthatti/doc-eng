import asyncio
import json
import tempfile
from pathlib import Path
from uuid import uuid4

from httpx import ASGITransport, AsyncClient
from pypdf import PdfWriter

from doceng.bootstrap import create_app
from doceng.config import Settings
from doceng.worker.runner import create_worker, write_worker_heartbeat


def write_pdf(path: Path, title: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    writer = PdfWriter()
    writer.add_blank_page(width=72, height=72)
    writer.add_metadata({"/Title": title})
    with path.open("wb") as output:
        writer.write(output)


async def main() -> None:
    with tempfile.TemporaryDirectory(prefix="doceng-e2e-") as directory:
        root = Path(directory)
        settings = Settings(
            data_root=root,
            input_root=root / "input",
            max_queue_capacity=20,
        )
        write_pdf(
            settings.input_root / "invoices" / "invoice-1.pdf",
            "invoice number 22",
        )
        write_pdf(
            settings.input_root / "payslips" / "pay-1.pdf",
            "salary slip employee_name: Ada Lovelace",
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
                            "document_type": "payslips",
                        },
                    ],
                    "additional_info": {"source": "synthetic-e2e"},
                },
            )
            assert accepted.status_code == 202

            health = await client.get("/health")
            readiness = await client.get("/ready")
            diagnostics = await client.get("/v1/diagnostics")

            worker = create_worker(settings)
            assert worker.process_next()
            status = await client.get(f"/v1/document-requests/{trace_id}/status")
            result = await client.get(f"/v1/document-requests/{trace_id}/result")

        assert status.status_code == 200
        assert result.status_code == 200
        assert result.json()["trace_id"] == str(trace_id)
        assert all(
            document["extracted_info"] for document in result.json()["documents"]
        )
        print(
            json.dumps(
                {
                    "trace_id": str(trace_id),
                    "accepted": accepted.json(),
                    "health": health.json(),
                    "readiness": readiness.json(),
                    "diagnostics": diagnostics.json(),
                    "status": status.json(),
                    "result": result.json(),
                },
                indent=2,
            )
        )


if __name__ == "__main__":
    asyncio.run(main())
