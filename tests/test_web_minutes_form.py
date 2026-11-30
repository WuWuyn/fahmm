from io import BytesIO
from pathlib import Path

from docx import Document

from fahmm.web.api import create_app
from fahmm.web.engine import WebInference


class Model:
    def generate(self, model, prompt, *, form):
        assert form and "project_actions" in prompt
        return {
            "summary": "Nhóm đã thống nhất hoàn thành bản báo cáo trong tuần này.",
            "source_ids": [0],
            "items": [
                {
                    "section": "project_actions",
                    "text": "Tổng hợp dữ liệu",
                    "label": "Báo cáo",
                    "owner": "Lan",
                    "due_date": "Thứ Sáu",
                    "source_ids": [0],
                }
            ],
        }


def test_form_and_word_table(tmp_path):
    engine = WebInference(Path("."), "http://localhost", client=Model())
    transcript = [
        {"id": 0, "start": 0.0, "end": 3.0, "text": "Lan sẽ tổng hợp dữ liệu trước thứ Sáu."}
    ]
    draft = engine.summarize(transcript)
    assert "MEETING MINUTES" in draft
    assert "| Công việc | Người phụ trách | Thời hạn |" in draft
    assert "Lan" in draft and "Thứ Sáu" in draft
    assert "Nguồn: 00:" not in draft
    app = create_app(tmp_path, engine, minimum_free_bytes=0)
    client = app.test_client()
    client.get("/api/session")
    with client.session_transaction() as session:
        owner = session["owner"]
    queue = app.extensions["fahmm_queue"]
    import uuid

    resource = uuid.uuid4().hex
    folder = tmp_path / "sessions" / owner / resource
    folder.mkdir(parents=True)
    job = queue.enqueue_bounded(owner, "minutes", resource)
    claimed = queue.claim()
    queue.finish(job.id, claimed.lease_token, "completed")
    response = client.post(
        f"/api/jobs/{job.id}/export.docx", json={"text": draft}, headers={"X-Fahmm-Request": "1"}
    )
    assert response.status_code == 200
    doc = Document(BytesIO(response.data))
    assert doc.tables and doc.tables[0].cell(1, 1).text == "Lan"
