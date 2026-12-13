
import os
import secrets
from pathlib import Path

import httpx
from dotenv import load_dotenv
from fastapi import Depends, FastAPI, File, Form, Header, HTTPException, UploadFile
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import rag


# Project configuration
ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env")

MAX_FILE_MB = 15
MAX_CHUNKS_PER_SESSION = 4000

GROQ_URL = "https://api.groq.com/openai/v1/chat/completions"
DEFAULT_MODEL = "openai/gpt-oss-20b"

SYSTEM = """You are a document analysis assistant.
Answer ONLY from the numbered context excerpts provided.

- Cite sources inline like [1] or [2][3] after claims.
- If excerpts do not contain the answer, say so plainly.
- Do not guess or use outside knowledge.
- Be concise and structured.
- Quote sparingly.
"""

app = FastAPI(title="Document Analyst")


# Password protection
def check_password(
    x_app_password: str | None = Header(default=None)
):
    expected = os.environ.get("APP_PASSWORD")

    if expected and not secrets.compare_digest(
        x_app_password or "", expected
    ):
        raise HTTPException(
            status_code=401,
            detail="Wrong or missing password."
        )


# Health check
@app.get("/api/health")
def health():
    return {
        "ok": True,
        "api_key_configured": bool(
            os.environ.get("GROQ_API_KEY")
        ),
        "model": os.environ.get(
            "GROQ_MODEL", DEFAULT_MODEL
        )
    }


# Document upload
@app.post("/api/upload", dependencies=[Depends(check_password)])
def upload(
    files: list[UploadFile] = File(...),
    session_id: str | None = Form(default=None)
):
    sid, index = rag.get_or_create(session_id)
    errors = []

    for f in files:
        data = f.file.read()

        if len(data) > MAX_FILE_MB * 1024 * 1024:
            errors.append(
                f"{f.filename}: larger than {MAX_FILE_MB} MB."
            )
            continue

        if len(index.chunks) >= MAX_CHUNKS_PER_SESSION:
            errors.append(
                f"{f.filename}: session is full. "
                "Refresh to start a new one."
            )
            continue

        try:
            n = index.add(
                f.filename,
                rag.extract(f.filename, data)
            )

            if n == 0:
                errors.append(
                    f"{f.filename}: no readable text "
                    "(scanned PDFs need OCR first)."
                )

        except ValueError as e:
            errors.append(str(e))

        except Exception:
            errors.append(
                f"{f.filename}: could not be read. "
                "The file may be corrupted or password-protected."
            )

    return {
        "session_id": sid,
        "docs": [
            {"name": k, "chunks": v}
            for k, v in index.docs.items()
        ],
        "errors": errors
    }


# Restore session
@app.get(
    "/api/session/{sid}",
    dependencies=[Depends(check_password)]
)
def session(sid: str):
    index = rag.SESSIONS.get(sid)

    if not index:
        raise HTTPException(
            status_code=404,
            detail="Session expired."
        )

    return {
        "docs": [
            {"name": k, "chunks": v}
            for k, v in index.docs.items()
        ]
    }


# Question request model
class AskBody(BaseModel):
    session_id: str | None = None
    question: str = Field(min_length=1, max_length=2000)
    history: list[dict] = Field(default_factory=list)


# Ask questions using RAG + Groq
@app.post("/api/ask", dependencies=[Depends(check_password)])
def ask(body: AskBody):

    # Get document session
    index = rag.SESSIONS.get(body.session_id or "")

    if not index or not index.chunks:
        raise HTTPException(
            status_code=400,
            detail="Upload a document first. Your session may have expired."
        )

    # Check API key
    api_key = os.environ.get("GROQ_API_KEY")

    if not api_key:
        raise HTTPException(
            status_code=500,
            detail="GROQ_API_KEY is not set on the server."
        )

    # Retrieve relevant document chunks
    hits = index.context_for(body.question)

    if not hits:
        raise HTTPException(
            status_code=400,
            detail="No relevant document passages found."
        )

    # Prepare context
    context = "\n\n".join(
        f"[{i}] {c['doc']}"
        f"{', p.' + str(c['page']) if c['page'] else ''}\n"
        f"{c['text']}"
        for i, (c, _) in enumerate(hits, 1)
    )

    # Prepare conversation history
    past = [
        {
            "role": m["role"],
            "content": str(m["content"])[:4000]
        }
        for m in body.history[-6:]
        if m.get("role") in ("user", "assistant")
        and m.get("content")
    ]

    while past and past[0]["role"] != "user":
        past.pop(0)

    messages = (
        [{"role": "system", "content": SYSTEM}]
        + past
        + [{
            "role": "user",
            "content": (
                f"Context excerpts:\n\n{context}\n\n"
                f"Question: {body.question}"
            )
        }]
    )

    # Select Groq model
    model = os.environ.get(
        "GROQ_MODEL",
        DEFAULT_MODEL
    )

    # Call Groq API
    try:
        response = httpx.post(
            GROQ_URL,
            headers={
                "Authorization": f"Bearer {api_key}",
                "Content-Type": "application/json"
            },
            json={
                "model": model,
                "messages": messages,
                "max_tokens": 1000,
                "temperature": 0.2
            },
            timeout=60
        )

    except httpx.TimeoutException:
        raise HTTPException(
            status_code=504,
            detail="Groq API timed out. Please try again."
        )

    except httpx.HTTPError as e:
        print("GROQ CONNECTION ERROR:", str(e))

        raise HTTPException(
            status_code=502,
            detail="Could not connect to Groq API."
        )

    # Parse Groq response
    try:
        data = response.json()

    except ValueError:
        print("GROQ STATUS:", response.status_code)
        print("GROQ RESPONSE:", response.text[:1000])

        raise HTTPException(
            status_code=502,
            detail="Groq returned an invalid response."
        )

    # Detailed API error handling
    if response.status_code != 200:

        error = data.get("error", {})

        if isinstance(error, dict):
            error_message = error.get(
                "message",
                "Unknown Groq API error."
            )
        else:
            error_message = str(error)

        print("GROQ STATUS:", response.status_code)
        print("GROQ MODEL:", model)
        print("GROQ ERROR:", error_message)

        raise HTTPException(
            status_code=502,
            detail=error_message
        )

    # Extract AI answer
    try:
        answer = (
            data["choices"][0]["message"]["content"] or ""
        )

    except (KeyError, IndexError, TypeError):
        print("GROQ RESPONSE FORMAT ERROR:", data)

        raise HTTPException(
            status_code=502,
            detail="Unexpected response format from Groq."
        )

    # Prepare source citations
    sources = [
        {
            "n": i,
            "doc": c["doc"],
            "page": c["page"],
            "text": c["text"],
            "score": s
        }
        for i, (c, s) in enumerate(hits, 1)
    ]

    return {
        "answer": answer,
        "sources": sources
    }


# Serve frontend
app.mount(
    "/",
    StaticFiles(
        directory=ROOT / "frontend",
        html=True
    ),
    name="frontend"
)
