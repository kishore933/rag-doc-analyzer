import io

import docx
import httpx
from fastapi.testclient import TestClient

from app import main, rag

client = TestClient(main.app)

FILLER = " ".join(f"Filler sentence number {i} about unrelated gardening topics." for i in range(200))


def make_pdf(text: str) -> bytes:
    """Smallest valid one-page PDF containing `text`."""
    stream = f"BT /F1 12 Tf 50 700 Td ({text}) Tj ET".encode()
    objs = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>",
        b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    out, offsets = b"%PDF-1.4\n", []
    for i, o in enumerate(objs, 1):
        offsets.append(len(out))
        out += b"%d 0 obj\n" % i + o + b"\nendobj\n"
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objs) + 1)
    out += b"".join(b"%010d 00000 n \n" % o for o in offsets)
    out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF" % (len(objs) + 1, xref)
    return out


def make_docx(text: str) -> bytes:
    d = docx.Document()
    d.add_paragraph(text)
    buf = io.BytesIO()
    d.save(buf)
    return buf.getvalue()


def test_frontend_is_served():
    assert "Document Analyst" in client.get("/").text


def test_upload_formats_and_retrieval_ranking():
    body = FILLER + " The termination clause requires ninety days written notice by either party. " + FILLER
    files = [
        ("files", ("contract.txt", body.encode(), "text/plain")),
        ("files", ("memo.pdf", make_pdf("Quarterly revenue grew twelve percent in Europe"), "application/pdf")),
        ("files", ("notes.docx", make_docx("Onboarding checklist for new engineers"), "application/octet-stream")),
        ("files", ("bad.exe", b"x", "application/octet-stream")),
    ]
    r = client.post("/api/upload", files=files)
    assert r.status_code == 200
    data = r.json()
    names = {d["name"] for d in data["docs"]}
    assert names == {"contract.txt", "memo.pdf", "notes.docx"}
    assert any("Unsupported" in e for e in data["errors"])

    index = rag.SESSIONS[data["session_id"]]
    top = index.context_for("How much notice is needed to terminate?")[0][0]
    assert top["doc"] == "contract.txt" and "ninety days" in top["text"]
    top = index.context_for("revenue growth in Europe")[0][0]
    assert top["doc"] == "memo.pdf" and top["page"] == 1


def test_ask_calls_model_with_context(monkeypatch):
    sid = client.post("/api/upload", files=[("files", ("a.txt", (FILLER + " The warranty lasts two years. " + FILLER).encode(), "text/plain"))]).json()["session_id"]
    monkeypatch.setenv("GROQ_API_KEY", "test-key")
    seen = {}

    def fake_post(url, headers, json, timeout):
        seen.update(headers=headers, json=json)
        return httpx.Response(200, json={"choices": [{"message": {"content": "Two years [1]."}}]})

    monkeypatch.setattr(main.httpx, "post", fake_post)
    r = client.post("/api/ask", json={"session_id": sid, "question": "How long is the warranty?"})
    assert r.status_code == 200 and r.json()["answer"] == "Two years [1]."
    assert "warranty lasts two years" in seen["json"]["messages"][-1]["content"]
    assert seen["headers"]["Authorization"] == "Bearer test-key"
    assert seen["json"]["messages"][0]["role"] == "system"
    assert r.json()["sources"][0]["doc"] == "a.txt"


def test_errors(monkeypatch):
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    assert client.post("/api/ask", json={"session_id": "nope", "question": "hi"}).status_code == 400
    sid = client.post("/api/upload", files=[("files", ("a.txt", b"Some reasonably long sentence about testing the app.", "text/plain"))]).json()["session_id"]
    assert client.post("/api/ask", json={"session_id": sid, "question": "hi"}).status_code == 500


def test_password(monkeypatch):
    monkeypatch.setenv("APP_PASSWORD", "secret")
    f = [("files", ("a.txt", b"Some reasonably long sentence about testing the app.", "text/plain"))]
    assert client.post("/api/upload", files=f).status_code == 401
    assert client.post("/api/upload", files=f, headers={"x-app-password": "secret"}).status_code == 200
