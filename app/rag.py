"""Document parsing, chunking and BM25 retrieval. Pure Python, no heavy ML dependencies."""
import io
import math
import re
import time
import uuid
from collections import Counter

STOP = set(
    "a an and are as at be by for from has have he in is it its of on or that the this to was were will with "
    "what which who how when where why do does did i you we they about can could should would not no yes into "
    "than then there their them these those if but so".split()
)


def tokenize(text: str) -> list[str]:
    out = []
    for w in re.findall(r"[a-z0-9]+", text.lower()):
        if w in STOP or len(w) < 2:
            continue
        for suf in ("ing", "ed", "es", "s"):
            if w.endswith(suf) and len(w) - len(suf) >= 3:
                w = w[: -len(suf)]
                break
        out.append(w)
    return out


def extract(filename: str, data: bytes) -> list[tuple[int | None, str]]:
    """Return [(page_number_or_None, text), ...]."""
    ext = filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
    if ext == "pdf":
        from pypdf import PdfReader

        reader = PdfReader(io.BytesIO(data))
        return [(i + 1, p.extract_text() or "") for i, p in enumerate(reader.pages)]
    if ext == "docx":
        import docx

        d = docx.Document(io.BytesIO(data))
        parts = [p.text for p in d.paragraphs]
        for t in d.tables:
            for row in t.rows:
                parts.append(" | ".join(c.text for c in row.cells))
        return [(None, "\n".join(parts))]
    if ext in ("txt", "md", "csv"):
        return [(None, data.decode("utf-8", errors="replace"))]
    raise ValueError(f"Unsupported file type: .{ext or '?'}")


def chunk_text(text: str, size: int = 1000, overlap: int = 150) -> list[str]:
    text = re.sub(r"\s+", " ", text).strip()
    out, i = [], 0
    while i < len(text):
        end = min(i + size, len(text))
        if end < len(text):
            b = text.rfind(". ", i, end)
            if b > i + size * 0.5:
                end = b + 1
        out.append(text[i:end].strip())
        if end >= len(text):
            break
        i = end - overlap
    return [c for c in out if len(c) > 30]


class Index:
    def __init__(self):
        self.chunks: list[dict] = []
        self.tf: list[Counter] = []
        self.lengths: list[int] = []
        self.df: Counter = Counter()
        self.docs: dict[str, int] = {}
        self.touched = time.time()

    def add(self, doc: str, pages: list[tuple[int | None, str]]) -> int:
        n = 0
        for page, text in pages:
            for c in chunk_text(text):
                toks = tokenize(c)
                tf = Counter(toks)
                self.chunks.append({"doc": doc, "page": page, "text": c})
                self.tf.append(tf)
                self.lengths.append(len(toks))
                self.df.update(tf.keys())
                n += 1
        if n:
            self.docs[doc] = self.docs.get(doc, 0) + n
        return n

    def _bm25(self, query: str, k: int):
        n = len(self.chunks)
        avg = (sum(self.lengths) / n) or 1
        terms = tokenize(query)
        scored = []
        for i, tf in enumerate(self.tf):
            s = 0.0
            for t in terms:
                f = tf.get(t)
                if not f:
                    continue
                idf = math.log(1 + (n - self.df[t] + 0.5) / (self.df[t] + 0.5))
                s += idf * f * 2.2 / (f + 1.2 * (0.25 + 0.75 * self.lengths[i] / avg))
            if s > 0:
                scored.append((s, i))
        scored.sort(reverse=True)
        return [(self.chunks[i], s) for s, i in scored[:k]]

    def context_for(self, question: str, k: int = 8):
        """Pick passages to send to the model. Returns [(chunk, score_or_None)]."""
        self.touched = time.time()
        n = len(self.chunks)
        if n <= k + 2:  # small corpus: send everything, in order
            return [(c, None) for c in self.chunks]
        broad = re.search(r"summar|overview|main points|key points|tl;?dr|what is this|about this", question, re.I)
        hits = [] if broad else self._bm25(question, k)
        if not hits:  # broad or no keyword overlap: sample evenly across all documents
            step = n / k
            return [(self.chunks[int(i * step)], None) for i in range(k)]
        return hits


SESSIONS: dict[str, Index] = {}
MAX_SESSIONS = 50
TTL_SECONDS = 2 * 60 * 60


def _purge():
    now = time.time()
    for sid in [s for s, ix in SESSIONS.items() if now - ix.touched > TTL_SECONDS]:
        del SESSIONS[sid]
    while len(SESSIONS) > MAX_SESSIONS:
        del SESSIONS[min(SESSIONS, key=lambda s: SESSIONS[s].touched)]


def get_or_create(sid: str | None) -> tuple[str, Index]:
    _purge()
    if sid and sid in SESSIONS:
        SESSIONS[sid].touched = time.time()
        return sid, SESSIONS[sid]
    sid = uuid.uuid4().hex
    SESSIONS[sid] = Index()
    return sid, SESSIONS[sid]
