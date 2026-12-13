# Document Analyst (Python RAG)

Upload PDF / DOCX / TXT / MD / CSV files and ask questions. Answers are grounded in your documents, with cited passages.

**Pipeline:** parse (pypdf, python-docx) → chunk (~1000 chars, overlap) → BM25 keyword index → retrieve top passages → Groq (Llama 3.3 70B) answers from them only.
Small document sets are sent whole; "summarize" style questions sample across the documents.

## Why two parts?
Netlify only runs JavaScript/TypeScript/Go functions, not Python. So the Python backend (`app/`) is hosted on a free Python host (Render), and Netlify serves the static page (`frontend/`) and forwards `/api/*` to the backend. You only need **one secret: `GROQ_API_KEY`**.

## 1. Run locally
```bash
python -m venv .venv && source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -r requirements-dev.txt
cp .env.example .env        # then put your key in .env (git-ignored)
uvicorn app.main:app --reload
```
Open http://localhost:8000. Run tests with `pytest`.

## 2. Deploy the backend (Render)
1. Push this repo to GitHub (`.env` is ignored, so your key is not uploaded).
2. Render -> **New -> Blueprint** -> pick the repo (it reads `render.yaml`).
3. When asked, paste your `GROQ_API_KEY`. (Optionally add `APP_PASSWORD` later under Environment.)
4. After deploy, note your URL, e.g. `https://doc-analyst-api.onrender.com`. Check that `/api/health` shows `"api_key_configured": true`.

## 3. Deploy the frontend (Netlify, manual)
1. Edit `frontend/_redirects` and replace `YOUR-BACKEND.onrender.com` with your Render host.
2. Go to https://app.netlify.com/drop and drag the **`frontend`** folder in. (CLI alternative: `netlify deploy --prod --dir=frontend`.)

Redeploy the folder any time you change the URL.

## Notes
- Render's free tier sleeps after inactivity, so the first request can take 30-60 s.
- Indexes are held in server memory (2 h, max 50 sessions). A restart clears them and you re-upload.
- Scanned (image-only) PDFs have no text layer and need OCR first.
- Documents are uploaded to your backend, and only the retrieved passages are sent to Groq.
- Without `APP_PASSWORD`, anyone with your Netlify URL can spend your API credits.
