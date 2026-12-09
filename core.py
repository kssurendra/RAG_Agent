"""Ingest, structured extraction (SQLite), identity verification, audit and RAG."""
import difflib, hashlib, io, logging, os, re, sqlite3, time
from datetime import date, datetime, timedelta
from dateutil import parser as dparser
from dotenv import load_dotenv
import drive_connection as dc

load_dotenv()
SQLITE_PATH = os.getenv("SQLITE_PATH", "./policies.db")
CHROMA_DIR = os.getenv("CHROMA_DIR", "./chroma_db")
EMBED_MODEL = os.getenv("EMBED_MODEL", "BAAI/bge-small-en-v1.5")
LLM_BASE_URL = os.getenv("LLM_BASE_URL", "https://api.openai.com/v1")
LLM_API_KEY = os.getenv("LLM_API_KEY", "")
LLM_MODEL = os.getenv("LLM_MODEL", "gpt-4o-mini")
MAX_ATTEMPTS = int(os.getenv("MAX_ATTEMPTS", "3"))
LOCK_MINUTES = int(os.getenv("LOCK_MINUTES", "15"))
OCR_ENABLED = os.getenv("OCR_ENABLED", "false").lower() == "true"

# ---------------------------------------------------------------- privacy-safe logging
_DOB = re.compile(r"\b\d{1,4}[-/]\d{1,2}[-/]\d{1,4}\b")
_POL = re.compile(r"\b([A-Z]{2,4})-(\d{4})-(\d{6})\b")


def mask_policy(p):
    p = p or ""
    return p[:3] + "****" + p[-3:] if len(p) > 6 else "***"


class MaskFilter(logging.Filter):
    def filter(self, record):
        msg = record.getMessage()
        msg = _DOB.sub("**-**-****", msg)
        msg = _POL.sub(lambda m: mask_policy(m.group(0)), msg)
        record.msg, record.args = msg, ()
        return True


log = logging.getLogger("policy_app")
if not log.handlers:
    h = logging.StreamHandler()
    h.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
    h.addFilter(MaskFilter())
    log.addHandler(h)
    log.setLevel(logging.INFO)

# ---------------------------------------------------------------- database
def db():
    c = sqlite3.connect(SQLITE_PATH)
    c.row_factory = sqlite3.Row
    c.executescript("""
    CREATE TABLE IF NOT EXISTS policies(
        file_id TEXT PRIMARY KEY, file_name TEXT, mime TEXT, modified TEXT,
        policy_no TEXT, policy_no_norm TEXT, holder TEXT, holder_norm TEXT,
        dob TEXT, mobile_last4 TEXT, policy_type TEXT, plan TEXT,
        start_date TEXT, end_date TEXT, sum_assured REAL, premium REAL,
        frequency TEXT, next_due TEXT, grace_days INTEGER, doc_status TEXT);
    CREATE INDEX IF NOT EXISTS ix_dob ON policies(dob);
    CREATE TABLE IF NOT EXISTS attempts(key TEXT, ts REAL);
    CREATE TABLE IF NOT EXISTS audit(ts TEXT, session TEXT, action TEXT, policy TEXT, detail TEXT);
    """)
    return c


def audit(session, action, policy_no="", detail=""):
    with db() as c:
        c.execute("INSERT INTO audit VALUES(?,?,?,?,?)",
                  (datetime.now().isoformat(timespec="seconds"), session, action,
                   mask_policy(policy_no) if policy_no else "", detail))
    log.info("AUDIT %s %s %s", action, policy_no, detail)

# ---------------------------------------------------------------- parsing and OCR
def parse_pages(data, kind):
    """Return [(page_no, text)]. Falls back to OCR for scanned PDF pages when enabled."""
    if kind == "pdf":
        from pypdf import PdfReader
        pages = [(i + 1, p.extract_text() or "") for i, p in enumerate(PdfReader(io.BytesIO(data)).pages)]
        if OCR_ENABLED and any(len(t.strip()) < 20 for _, t in pages):
            try:
                import pytesseract
                from pdf2image import convert_from_bytes
                imgs = convert_from_bytes(data, dpi=200)
                pages = [(i + 1, t if len(t.strip()) >= 20 else pytesseract.image_to_string(imgs[i]))
                         for i, (_, t) in enumerate(pages)]
            except Exception as e:
                log.warning("OCR failed: %s", e)
        return pages
    from docx import Document
    d, parts = Document(io.BytesIO(data)), []
    for p in d.paragraphs:
        if p.text.strip():
            parts.append(p.text)
    for t in d.tables:
        for row in t.rows:
            cells = [c.text.strip() for c in row.cells]
            parts.append(" | ".join(cells))
    return [(1, "\n".join(parts))]

# ---------------------------------------------------------------- structured extraction
SEP = r"\s*[:|]\s*"
PATTERNS = {
    "policy_no": r"^\s*Policy\s*(?:No\.?|Number)" + SEP + r"(.+)$",
    "holder": r"^\s*(?:Policy\s*Holder(?:\s*Name)?|Insured\s*Name|Name\s*of\s*(?:the\s*)?Insured)" + SEP + r"(.+)$",
    "dob": r"^\s*Date\s*of\s*Birth(?:\s*\(DOB\))?" + SEP + r"(.+)$",
    "mobile": r"^\s*Registered\s*Mobile(?:\s*Number)?" + SEP + r"(.+)$",
    "policy_type": r"^\s*Policy\s*Type" + SEP + r"(.+)$",
    "plan": r"^\s*Plan\s*Name" + SEP + r"(.+)$",
    "start": r"^\s*(?:Policy\s*)?(?:Start|Commencement|Issue)\s*Date" + SEP + r"(.+)$",
    "end": r"^\s*(?:Policy\s*)?(?:End|Expiry|Maturity)\s*Date" + SEP + r"(.+)$",
    "sum": r"^\s*(?:Sum\s*(?:Assured|Insured)|IDV)" + SEP + r"(.+)$",
    "premium": r"^\s*Premium\s*Amount" + SEP + r"(.+)$",
    "frequency": r"^\s*Premium\s*(?:Payment\s*)?Frequency" + SEP + r"(.+)$",
    "next_due": r"^\s*Next\s*Premium\s*Due\s*Date" + SEP + r"(.+)$",
    "grace": r"^\s*Grace\s*Period" + SEP + r"(.+)$",
    "status": r"^\s*Policy\s*Status" + SEP + r"(.+)$",
}


def _date(s):
    try:
        return dparser.parse(s.strip(), dayfirst=True).date().isoformat()
    except Exception:
        return None


def _amount(s):
    m = re.search(r"[\d,]+(?:\.\d+)?", s or "")
    return float(m.group(0).replace(",", "")) if m else None


def norm_name(s):
    return " ".join(re.sub(r"[^a-z ]", " ", (s or "").lower()).split())


def norm_pol(s):
    return re.sub(r"[^A-Z0-9]", "", (s or "").upper())


def extract_fields(text):
    raw = {}
    for k, pat in PATTERNS.items():
        m = re.search(pat, text, re.I | re.M)
        raw[k] = m.group(1).strip() if m else None
    if not raw["policy_no"] or not raw["holder"] or not raw["dob"]:
        return None
    mob = re.sub(r"\D", "", raw["mobile"] or "")
    g = re.search(r"\d+", raw["grace"] or "")
    return dict(
        policy_no=raw["policy_no"], policy_no_norm=norm_pol(raw["policy_no"]),
        holder=raw["holder"], holder_norm=norm_name(raw["holder"]),
        dob=_date(raw["dob"]), mobile_last4=mob[-4:] if mob else None,
        policy_type=raw["policy_type"], plan=raw["plan"],
        start_date=_date(raw["start"] or ""), end_date=_date(raw["end"] or ""),
        sum_assured=_amount(raw["sum"]), premium=_amount(raw["premium"]),
        frequency=raw["frequency"], next_due=_date(raw["next_due"] or ""),
        grace_days=int(g.group(0)) if g else 0, doc_status=raw["status"])


def redact(text, rec):
    """Remove DOB and mobile from text before it is indexed or sent to the LLM."""
    d = rec.get("dob")
    if d:
        y, m, dd = d.split("-")
        for fmt in (f"{dd}-{m}-{y}", f"{dd}/{m}/{y}", d, f"{int(dd)}-{int(m)}-{y}"):
            text = text.replace(fmt, "[DOB REDACTED]")
    text = re.sub(r"(?<!\d)(?:\+?91[-\s]?)?[6-9]\d{9}(?!\d)", "[MOBILE REDACTED]", text)
    return text

# ---------------------------------------------------------------- vector store
_vs = None


def get_vs():
    global _vs
    if _vs is None:
        from langchain_chroma import Chroma
        from langchain_huggingface import HuggingFaceEmbeddings
        emb = HuggingFaceEmbeddings(model_name=EMBED_MODEL, encode_kwargs={"normalize_embeddings": True})
        _vs = Chroma(collection_name="policies", embedding_function=emb, persist_directory=CHROMA_DIR)
    return _vs


def ingest(progress=print, index_vectors=True):
    """Incremental sync: new/changed files are re-extracted and re-indexed, deleted files removed."""
    if index_vectors:
        from langchain_core.documents import Document
        from langchain_text_splitters import RecursiveCharacterTextSplitter
        splitter = RecursiveCharacterTextSplitter(chunk_size=900, chunk_overlap=150)
    files = dc.list_files()
    live = {f["id"] for f in files}
    with db() as c:
        known = {r["file_id"]: r["modified"] for r in c.execute("SELECT file_id, modified FROM policies")}
    for fid in set(known) - live:
        with db() as c:
            c.execute("DELETE FROM policies WHERE file_id=?", (fid,))
        if index_vectors:
            get_vs()._collection.delete(where={"file_id": fid})
        progress(f"Removed deleted file {fid}")
    done = skipped = 0
    for f in files:
        if known.get(f["id"]) == f["modified"]:
            continue
        data, kind, _ = dc.download(f)
        pages = parse_pages(data, kind)
        full = "\n".join(t for _, t in pages)
        rec = extract_fields(full)
        if not rec:
            progress(f"Skipped (could not extract policy no / name / DOB): {f['name']}")
            skipped += 1
            continue
        with db() as c:
            c.execute("DELETE FROM policies WHERE file_id=?", (f["id"],))
            c.execute("""INSERT INTO policies VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                      (f["id"], f["name"], f["mime"], f["modified"], rec["policy_no"], rec["policy_no_norm"],
                       rec["holder"], rec["holder_norm"], rec["dob"], rec["mobile_last4"], rec["policy_type"],
                       rec["plan"], rec["start_date"], rec["end_date"], rec["sum_assured"], rec["premium"],
                       rec["frequency"], rec["next_due"], rec["grace_days"], rec["doc_status"]))
        if index_vectors:
            docs = []
            for pg, text in pages:
                for chunk in splitter.split_text(redact(text, rec)):
                    docs.append(Document(page_content=chunk, metadata={
                        "file_id": f["id"], "file": f["name"], "page": pg}))
            vs = get_vs()
            vs._collection.delete(where={"file_id": f["id"]})
            if docs:
                vs.add_documents(docs)
        done += 1
        progress(f"Indexed {f['name']} ({mask_policy(rec['policy_no'])})")
    progress(f"Sync finished: {done} indexed, {skipped} skipped, {len(live)} files in source.")
    return done

# ---------------------------------------------------------------- verification
def name_similarity(a, b):
    a, b = norm_name(a), norm_name(b)
    if not a or not b:
        return 0.0
    r1 = difflib.SequenceMatcher(None, a, b).ratio()
    r2 = difflib.SequenceMatcher(None, " ".join(sorted(a.split())), " ".join(sorted(b.split()))).ratio()
    r3 = difflib.SequenceMatcher(None, a.replace(" ", ""), b.replace(" ", "")).ratio()
    return max(r1, r2, r3)


def _key(name, dob):
    return hashlib.sha256(f"{norm_name(name)}|{dob}".encode()).hexdigest()


def lock_remaining(name, dob):
    """Seconds of lockout left for this identity (0 if not locked)."""
    k, since = _key(name, str(dob)), time.time() - LOCK_MINUTES * 60
    with db() as c:
        rows = [r["ts"] for r in c.execute("SELECT ts FROM attempts WHERE key=? AND ts>? ORDER BY ts", (k, since))]
    if len(rows) >= MAX_ATTEMPTS:
        return int(rows[-1] + LOCK_MINUTES * 60 - time.time())
    return 0


def verify(name, dob, factor, value, threshold=0.85):
    """factor: 'policy_no' or 'mobile4'. Returns list of matching policy rows (dicts)."""
    k = _key(name, str(dob))
    with db() as c:
        rows = c.execute("SELECT * FROM policies WHERE dob=?", (str(dob),)).fetchall()
    out = []
    for r in rows:
        if name_similarity(name, r["holder"]) < threshold:
            continue
        if factor == "policy_no" and norm_pol(value) == r["policy_no_norm"]:
            out.append(dict(r))
        elif factor == "mobile4" and (value or "").strip() == (r["mobile_last4"] or ""):
            out.append(dict(r))
    with db() as c:
        if out:
            c.execute("DELETE FROM attempts WHERE key=?", (k,))
        else:
            c.execute("INSERT INTO attempts VALUES(?,?)", (k, time.time()))
    return out

# ---------------------------------------------------------------- deterministic answers
def fmt_date(iso):
    return datetime.strptime(iso, "%Y-%m-%d").strftime("%d %b %Y") if iso else "Not available"


def fmt_inr(x):
    if x is None:
        return "Not available"
    s, neg = f"{int(round(x))}", ""
    if len(s) > 3:
        head, tail = s[:-3], s[-3:]
        parts = []
        while len(head) > 2:
            parts.insert(0, head[-2:]); head = head[:-2]
        if head:
            parts.insert(0, head)
        s = ",".join(parts + [tail])
    return "INR " + s


def status_of(r, today=None):
    today = today or date.today()
    end = date.fromisoformat(r["end_date"]) if r["end_date"] else None
    due = date.fromisoformat(r["next_due"]) if r["next_due"] else None
    doc = (r["doc_status"] or "").lower()
    if end and end < today:
        return "Expired"
    if "lapse" in doc:
        return "Lapsed"
    if due and due < today <= due + timedelta(days=r["grace_days"] or 0):
        return "Active (premium in grace period)"
    return "Active"


def term_text(r):
    today = date.today()
    end = date.fromisoformat(r["end_date"]) if r["end_date"] else None
    st = status_of(r)
    lines = [f"**Policy:** {r['plan']} ({r['policy_type']})",
             f"**Status:** {st}",
             f"**Start date:** {fmt_date(r['start_date'])}",
             f"**Expiry / maturity date:** {fmt_date(r['end_date'])}"]
    if end:
        d = (end - today).days
        lines.append(f"**Time left:** {d} day(s)" if d >= 0 else f"**Expired:** {-d} day(s) ago")
    lines.append(f"**Sum assured / IDV:** {fmt_inr(r['sum_assured'])}")
    return "\n\n".join(lines)


def premium_text(r):
    lines = [f"**Premium:** {fmt_inr(r['premium'])} ({r['frequency']})",
             f"**Next premium due:** {fmt_date(r['next_due'])}",
             f"**Grace period:** {r['grace_days']} day(s)"]
    if r["next_due"]:
        due = date.fromisoformat(r["next_due"])
        d = (due - date.today()).days
        if d >= 0:
            lines.append(f"**Due in:** {d} day(s)")
        else:
            gl = (due + timedelta(days=r["grace_days"] or 0) - date.today()).days
            lines.append(f"**Overdue by:** {-d} day(s); grace period " +
                         (f"ends in {gl} day(s)" if gl >= 0 else "has ended"))
    return "\n\n".join(lines)


def policy_file(r):
    f = {"id": r["file_id"], "name": r["file_name"], "mime": r["mime"], "modified": r["modified"]}
    return dc.download(f)

# ---------------------------------------------------------------- RAG (isolated to one file)
SYSTEM = """You are a policy enquiry assistant for an insurance company.
- Answer ONLY from VERIFIED FACTS and POLICY EXCERPTS. If the answer is not there, say so and suggest contacting the insurer.
- Never calculate or restate dates or amounts yourself; use the VERIFIED FACTS exactly as given.
- Cite excerpts as [file, p.X]. Mention relevant exclusions, waiting periods and conditions.
- This is information only, not a claim decision or legal advice. Do not ask for personal data."""


def answer_question(rec, question, history):
    from langchain_core.output_parsers import StrOutputParser
    from langchain_core.prompts import ChatPromptTemplate, MessagesPlaceholder
    from langchain_openai import ChatOpenAI
    docs = get_vs().similarity_search(question, k=5, filter={"file_id": rec["file_id"]})
    ctx = "\n\n".join(f"[{d.metadata['file']}, p.{d.metadata['page']}]\n{redact(d.page_content, rec)}" for d in docs)
    facts = (f"Policy: {rec['plan']} ({rec['policy_type']}); status: {status_of(rec)}; "
             f"start: {fmt_date(rec['start_date'])}; expiry: {fmt_date(rec['end_date'])}; "
             f"premium: {fmt_inr(rec['premium'])} {rec['frequency']}; next due: {fmt_date(rec['next_due'])}; "
             f"sum assured: {fmt_inr(rec['sum_assured'])}")
    prompt = ChatPromptTemplate.from_messages([
        ("system", SYSTEM), MessagesPlaceholder("history"),
        ("human", "VERIFIED FACTS:\n{facts}\n\nPOLICY EXCERPTS:\n{ctx}\n\nQUESTION: {q}")])
    chain = prompt | ChatOpenAI(model=LLM_MODEL, base_url=LLM_BASE_URL, api_key=LLM_API_KEY or "none",
                                temperature=0.1) | StrOutputParser()
    return chain.invoke({"history": history[-6:], "facts": facts, "ctx": ctx, "q": question})
