#!/usr/bin/env python3
"""UAE legal-document archive: Wayback Machine -> Contabo S3.

Commands:
  load      read manifests/ALL.tsv into state.sqlite (with priorities)
  run       download, validate, dedup (sha256), upload; resumable
  catalog   write catalog/*.csv|jsonl and upload them
  status    counts per priority/status
  spotcheck open N random library objects from S3 and print title vs first-page text

Files are held in memory only (no local staging): the host disk is nearly full.
Config comes from ./.env (S3_ENDPOINT, S3_REGION, S3_BUCKET, S3_ACCESS_KEY_ID,
S3_SECRET_ACCESS_KEY, optional S3_PREFIX).
"""
import argparse
import csv
import datetime as dt
import hashlib
import io
import json
import logging
import os
import random
import re
import shutil
import sqlite3
import sys
import threading
import time
import urllib.parse
from concurrent.futures import ThreadPoolExecutor, as_completed

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "lib"))

import boto3  # noqa: E402
import requests  # noqa: E402
from botocore.config import Config  # noqa: E402

try:
    import pypdf  # noqa: E402
    logging.getLogger("pypdf").setLevel(logging.CRITICAL)
except Exception:  # pragma: no cover
    pypdf = None

csv.field_size_limit(10_000_000)

UA = "uae-law-archive/1.0 (personal legal research)"
DB_PATH = os.path.join(HERE, "state-local.sqlite")  # set per shard in main()
MAX_BYTES = 200 * 1024 * 1024
MIN_FREE_DISK = 2 * 1024**3

PRIORITY = {
    "P1": ["dlp.dubai.gov.ae", "legal.dubai.gov.ae", "slc.dubai.gov.ae",
           "uaelegislation.gov.ae", "moj.gov.ae", "elaws.moj.gov.ae"],
    "P2": ["dubaicourts.gov.ae", "dc.gov.ae", "adjd.gov.ae", "difccourts.ae", "difc.com",
           "difc.ae", "dfsa.ae", "adgm.com", "dubailand.gov.ae", "rera.gov.ae", "vara.ae",
           "mohre.gov.ae", "sca.gov.ae", "centralbank.ae", "mof.gov.ae", "u.ae"],
    "P3": ["dm.gov.ae", "dha.gov.ae", "dubaided.gov.ae", "rta.ae", "dewa.gov.ae",
           "dubaipolice.gov.ae", "shj.ae", "sharjah.ae", "rak.ae", "ajman.ae",
           "abudhabi.gov.ae", "tamm.abudhabi"],
    "skip": ["khda.gov.ae"],
}
SOURCE_PRIORITY = {s: p for p, ss in PRIORITY.items() for s in ss}

JURISDICTION = {}
for j, ss in {
    "dubai": ["dlp.dubai.gov.ae", "legal.dubai.gov.ae", "slc.dubai.gov.ae", "dubaicourts.gov.ae",
              "dc.gov.ae", "dubailand.gov.ae", "rera.gov.ae", "vara.ae", "dm.gov.ae",
              "dha.gov.ae", "dewa.gov.ae", "rta.ae", "dubaided.gov.ae", "dubaipolice.gov.ae",
              "khda.gov.ae"],
    "federal": ["uaelegislation.gov.ae", "moj.gov.ae", "elaws.moj.gov.ae", "mohre.gov.ae",
                "mof.gov.ae", "u.ae", "sca.gov.ae", "centralbank.ae", "tax.gov.ae"],
    "difc": ["difc.ae", "difc.com", "dfsa.ae", "difccourts.ae"],
    "adgm": ["adgm.com"],
    "abu-dhabi": ["adjd.gov.ae", "abudhabi.gov.ae", "tamm.abudhabi"],
    "sharjah": ["shj.ae", "sharjah.ae"],
    "rak": ["rak.ae"],
    "ajman": ["ajman.ae"],
}.items():
    for s in ss:
        JURISDICTION[s] = j

# ---------------------------------------------------------------- metadata parsing

_AR_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹", "01234567890123456789")
_AR_LETTER = "ء-ي"


def _ar(word):
    # Arabic "word": not glued to a preceding letter, optional و / ب / ال prefixes.
    return rf"(?<![{_AR_LETTER}])(?:و)?(?:ب|ل)?(?:ال)?{word}"


DOC_TYPES = [
    ("official-gazette", [r"^og[d]?\s*\d", r"^o g\b", r"\buae og\b", r"\bofficial\s+gazette\b",
                          _ar("الجريدة الرسمية"), _ar("الملحق التشريعي")]),
    # court appeals are titled "القرار في الطعن رقم ..." and must not fall to "resolution"
    ("judgment", [_ar("طعن رقم"), r"\bcase\s+no\b"]),
    ("federal-decree-law", [r"\bfederal\s+decree[\s-]*law\b", _ar("مرسوم بقانون اتحادي")]),
    ("federal-law", [r"\bfederal\s+law\b", _ar("قانون اتحادي")]),
    ("law", [r"\blaw\s+no\b", _ar("قانون رقم")]),
    ("decree", [r"\bdecree\b", _ar("مرسوم")]),
    ("executive-council-resolution", [r"\bexecutive\s+council\s+resolution\b", _ar("قرار المجلس التنفيذي")]),
    ("cabinet-resolution", [r"\bcabinet\s+resolution\b", _ar("قرار مجلس الوزراء")]),
    ("resolution", [r"\bresolutions?\b", _ar("قرار")]),
    ("administrative-order", [r"\badministrative\s+order\b", _ar("أمر إداري")]),
    ("local-order", [r"\blocal\s+order\b", _ar("أمر محلي")]),
    ("regulation", [r"\bregulations?\b", r"\brules\b", _ar("لائحة"), _ar("نظام")]),
    ("circular", [r"\bcirculars?\b", _ar("تعميم")]),
    ("judgment", [r"\bjudge?ments?\b", r"\bcase\s+no\b", _ar("حكم"), _ar("طعن")]),
    ("explanatory-note", [r"\bexplanatory\s+note\b", _ar("مذكرة")]),
    ("guide", [r"\bguide(?:lines?)?\b", _ar("دليل")]),
]
DOC_TYPES = [(t, [re.compile(p, re.I) for p in ps]) for t, ps in DOC_TYPES]

YEAR_RES = [re.compile(r"\b(?:of|for)\s*(?:the\s+year\s*)?\(?\s*((?:19|20)\d{2})\b", re.I),
            re.compile(r"(?:لسنة|لعام|سنة|عام)\s*\(?\s*((?:19|20)\d{2})")]
NUMBER_RES = [re.compile(r"\b(?:no|number|nr)\.?\s*[\(\[]?\s*(\d{1,5})\s*[\)\]]?", re.I),
              re.compile(r"رقم\s*[\(\[]?\s*(\d{1,5})"),
              re.compile(r"\(\s*(\d{1,5})\s*\)\s*(?:of|for|لسنة|لعام)", re.I)]


def clean_title(title):
    t = (title or "").replace("ـ", "")  # Arabic tatweel
    t = re.sub(r"(\.(pdf|ashx|aspx|docx?))+$", "", t.strip(), flags=re.I)
    t = re.sub(r"[-_ ]\d{15,}$", "", t)  # ASP.NET tick suffixes
    return t.strip()


def normalize_title(title):
    t = clean_title(title).translate(_AR_DIGITS)
    t = re.sub(r"[-_+]+", " ", t)
    t = re.sub(r"\s+", " ", t).strip()
    return t


_GENERIC = re.compile(r"^(download|view|file|document|index|default|[0-9a-f]{20,}|"
                      r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}|\d+)$", re.I)


def effective_title(row):
    """Manifest title, or one built from the URL path when the title is generic."""
    t = clean_title(row["title"])
    if t and not _GENERIC.match(t):
        return t
    path = urllib.parse.unquote(urllib.parse.urlsplit(row["original_url"]).path)
    segs = [s for s in path.split("/") if s and not _GENERIC.match(clean_title(s))
            and s.lower() not in ("en", "ar", "assets", "media", "-", "pages", "documents")]
    ids = re.findall(r"/(\d+)(?:/|$)", path)
    base = "-".join(segs[-2:]) if segs else row["host"]
    if ids:
        base = f"{base}-{ids[-1]}"
    query = urllib.parse.parse_qsl(urllib.parse.urlsplit(row["original_url"]).query)
    qv = [v for k, v in query if not k.lower().startswith("utm_") and v][:2]
    if qv:
        base = f"{base}-{'-'.join(qv)}"
    return f"{row['source'].split('.')[0]}-{base}"


def parse_meta(title, manifest_year):
    nt = normalize_title(title)
    doc_type = "other"
    for t, pats in DOC_TYPES:
        if any(p.search(nt) for p in pats):
            doc_type = t
            break
    year = ""
    for r in YEAR_RES:
        m = r.search(nt)
        if m and 1950 <= int(m.group(1)) <= 2030:
            year = m.group(1)
            break
    if not year:  # e.g. "OGD-2019-447", "UAE OG 1972 11 18"
        m = re.search(r"(?<!\d)(19[5-9]\d|20[0-3]\d)(?!\d)", nt)
        if m:
            year = m.group(1)
    if not year and manifest_year and re.fullmatch(r"(19[5-9]|20[0-3])\d", manifest_year):
        year = manifest_year
    number = ""
    for r in NUMBER_RES:
        m = r.search(nt)
        if m:
            number = str(int(m.group(1)))
            break
    return nt, doc_type, number, (year or "undated")


def slugify(title):
    s = normalize_title(title)
    s = re.sub(r'[/\\:*?"<>|#%&{}^~`\[\]\x00-\x1f]+', "-", s)
    s = re.sub(r"\s+", "-", s)
    s = re.sub(r"-{2,}", "-", s).strip(".-")
    s = s[:80].strip(".-")
    return s or "document"


# ---------------------------------------------------------------- config / clients


def load_env():
    env = {}
    p = os.path.join(HERE, ".env")
    if os.path.exists(p):
        for line in open(p, encoding="utf-8"):
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                env[k.strip()] = v.strip().strip('"').strip("'")
    for k, v in os.environ.items():  # real environment wins (GitHub Actions secrets)
        if k.startswith("S3_") and v:
            env[k] = v
    return env


ENV = load_env()
BUCKET = ENV.get("S3_BUCKET", "uae-law-archive")
PREFIX = ENV.get("S3_PREFIX", "")


def s3_client():
    return boto3.client(
        "s3",
        endpoint_url=ENV["S3_ENDPOINT"],
        region_name=ENV.get("S3_REGION", "EU"),
        aws_access_key_id=ENV["S3_ACCESS_KEY_ID"],
        aws_secret_access_key=ENV["S3_SECRET_ACCESS_KEY"],
        config=Config(signature_version="s3v4", s3={"addressing_style": "path"},
                      retries={"max_attempts": 6, "mode": "standard"},
                      max_pool_connections=32, connect_timeout=20, read_timeout=120),
    )


_tls = threading.local()


def http():
    s = getattr(_tls, "s", None)
    if s is None:
        s = requests.Session()
        s.headers["User-Agent"] = UA
        _tls.s = s
    return s


def log(msg):
    print(f"{dt.datetime.now():%Y-%m-%d %H:%M:%S} {msg}", flush=True)


# ---------------------------------------------------------------- state db


def db(path=None):
    c = sqlite3.connect(path or DB_PATH, check_same_thread=False, timeout=60)
    c.execute("PRAGMA journal_mode=WAL")
    c.executescript("""
    CREATE TABLE IF NOT EXISTS rows(
      original_url TEXT PRIMARY KEY, source TEXT, host TEXT, tier TEXT, priority TEXT,
      lang TEXT, year TEXT, archived_ts TEXT, wayback_raw_url TEXT, title TEXT,
      status TEXT DEFAULT 'pending', sha256 TEXT, used_ts TEXT, attempts INT DEFAULT 0,
      error TEXT, updated TEXT);
    CREATE INDEX IF NOT EXISTS rows_status ON rows(priority, status);
    CREATE INDEX IF NOT EXISTS rows_sha ON rows(sha256);
    CREATE TABLE IF NOT EXISTS docs(
      sha256 TEXT PRIMARY KEY, s3_key TEXT, size INT, pages INT, has_text INT, title TEXT,
      title_normalized TEXT, jurisdiction TEXT, lang TEXT, doc_type TEXT, number TEXT,
      year TEXT, source TEXT, created TEXT, complete INT);
    """)
    if "complete" not in [r[1] for r in c.execute("PRAGMA table_info(docs)")]:
        c.execute("ALTER TABLE docs ADD COLUMN complete INT")
    return c


def in_scope(source, scope):
    """scope: comma list of priorities (P1,P2,...) and/or source names; 'all' = everything but skip."""
    items = [x.strip() for x in scope.split(",") if x.strip()]
    if "all" in items:
        return SOURCE_PRIORITY.get(source, "P3") != "skip"
    return source in items or SOURCE_PRIORITY.get(source, "P3") in items


def load_manifest(conn, scope, manifest=None):
    manifest = manifest or os.path.join(HERE, "input/manifests/ALL.tsv")
    n = new = 0
    with open(manifest, encoding="utf-8", newline="") as f:
        for r in csv.DictReader(f, delimiter="\t"):
            if not in_scope(r["source"], scope):
                continue
            n += 1
            pr = SOURCE_PRIORITY.get(r["source"], "P3")
            cur = conn.execute(
                "INSERT OR IGNORE INTO rows(original_url,source,host,tier,priority,lang,year,"
                "archived_ts,wayback_raw_url,title) VALUES(?,?,?,?,?,?,?,?,?,?)",
                (r["original_url"], r["source"], r["host"], r["tier"], pr, r["lang"] or "unknown",
                 r["year"], r["archived_ts"], r["wayback_raw_url"], r["title"]))
            new += cur.rowcount
    conn.commit()
    log(f"scope '{scope}': {n} manifest rows, {new} newly queued")


def cmd_load(args):
    load_manifest(db(), args.scope, args.manifest)
    cmd_status(args)


def cmd_status(args):
    c = db()
    for pr, st, k in c.execute(
            "SELECT priority,status,count(*) FROM rows GROUP BY 1,2 ORDER BY 1,2"):
        print(f"  {pr:5} {st:8} {k}")
    d = c.execute("SELECT count(*), coalesce(sum(size),0) FROM docs").fetchone()
    print(f"  unique docs in library: {d[0]}  ({d[1] / 1e9:.2f} GB)")


# ---------------------------------------------------------------- download


class Pacer:
    """One request rate shared by all workers, adapted to the archive's answers.

    Starts at one request every 2 s. Every 429/503 widens the gap by half and pauses
    everyone; every 25 clean answers narrow it by 10%, never below MIN_GAP.
    """

    MIN_GAP = 0.6
    MAX_GAP = 30.0

    def __init__(self):
        self.lock = threading.Lock()
        self.gap = 2.0
        self.next_slot = 0.0
        self.hits = 0
        self.ok = 0

    def wait(self):
        with self.lock:
            slot = max(time.time(), self.next_slot)
            self.next_slot = slot + self.gap
        d = slot - time.time()
        if d > 0:
            time.sleep(d)

    def success(self):
        with self.lock:
            self.ok += 1
            if self.ok % 25 == 0:
                self.gap = max(self.MIN_GAP, self.gap * 0.9)

    def penalize(self, secs):
        with self.lock:
            self.hits += 1
            self.gap = min(self.MAX_GAP, self.gap * 1.5)
            self.next_slot = max(self.next_slot, time.time() + secs)


PACER = Pacer()
STOP = threading.Event()


class Transient(Exception):
    pass


def get(url, stream=True):
    last = None
    for attempt in range(5):
        if STOP.is_set():
            raise Transient("stopped")
        PACER.wait()
        try:
            r = http().get(url, timeout=(20, 180), allow_redirects=True, stream=stream)
        except requests.RequestException as e:
            last = f"{type(e).__name__}"
            time.sleep(min(160, 10 * 2 ** attempt) + random.uniform(0, 5))
            continue
        if r.status_code in (429, 502, 503, 504):
            last = f"HTTP {r.status_code}"
            r.close()
            back = min(160, 10 * 2 ** attempt) + random.uniform(0, 5)
            if r.status_code in (429, 503):
                PACER.penalize(back)
            else:
                time.sleep(back)
            continue
        PACER.success()
        return r
    raise Transient(last or "retries exhausted")


def read_body(r):
    buf = io.BytesIO()
    for chunk in r.iter_content(256 * 1024):
        buf.write(chunk)
        if buf.tell() > MAX_BYTES:
            r.close()
            raise ValueError("file larger than 200 MB")
    return buf.getvalue()


def is_pdf(data):
    return b"%PDF" in data[:1024]


def other_captures(original, tried):
    q = ("https://web.archive.org/cdx/search/cdx?output=json&fl=timestamp,statuscode,mimetype"
         "&filter=statuscode:200&limit=200&url=" + urllib.parse.quote(original, safe=""))
    try:
        r = get(q, stream=False)
        rows = r.json()[1:] if r.status_code == 200 and r.text.strip() else []
    except Exception:
        return []
    cands = [x[0] for x in rows if x[0] not in tried]
    pdf_first = [x[0] for x in rows if x[0] not in tried and "pdf" in (x[2] or "")]
    out = []
    for ts in pdf_first[::-1] + cands[::-1]:  # newest first
        if ts not in out:
            out.append(ts)
    return out[:4]


def is_complete(data):
    # a whole PDF ends with %%EOF; old captures were often cut off (many at exactly 1 MiB)
    return b"%%EOF" in data[-4096:]


def fetch_pdf(row):
    """Return (bytes, used_ts, complete) or raise.

    Prefers a complete capture; if every capture is cut off, returns the largest one.
    """
    tried = []
    reasons = []
    partial = None  # (data, ts)
    urls = [(row["archived_ts"], row["wayback_raw_url"])]
    alt_done = False
    while urls:
        ts, url = urls.pop(0)
        tried.append(ts)
        try:
            r = get(url)
            if r.status_code == 200:
                data = read_body(r)
                if is_pdf(data) and is_complete(data):
                    return data, ts, True
                if is_pdf(data):
                    reasons.append(f"{ts}: cut-off capture ({len(data)} bytes)")
                    if partial is None or len(data) > len(partial[0]):
                        partial = (data, ts)
                else:
                    reasons.append(f"{ts}: not a PDF ({r.headers.get('content-type', '?')})")
            else:
                reasons.append(f"{ts}: HTTP {r.status_code}")
                r.close()
        except ValueError as e:
            raise RuntimeError(f"permanent: {e}")
        if not urls and not alt_done:
            alt_done = True
            for alt in other_captures(row["original_url"], tried):
                urls.append((alt, f"https://web.archive.org/web/{alt}id_/{row['original_url']}"))
    if partial:
        return partial[0], partial[1], False
    raise RuntimeError("permanent: " + "; ".join(reasons)[:900])


def analyse_pdf(data):
    if pypdf is None or len(data) > 80 * 1024 * 1024:
        return None, None
    try:
        rd = pypdf.PdfReader(io.BytesIO(data), strict=False)
        pages = len(rd.pages)
        txt = ""
        for i in range(min(3, pages)):
            try:
                txt += rd.pages[i].extract_text() or ""
            except Exception:
                pass
            if len(txt.strip()) > 80:
                break
        return pages, int(len(re.sub(r"\s+", "", txt)) > 50)
    except Exception:
        return None, None


def ascii_meta(v, limit=600):
    return urllib.parse.quote(str(v or ""), safe=":/.-_ ")[:limit]


# ---------------------------------------------------------------- run


class Library:
    def __init__(self, conn, s3):
        self.conn = conn
        self.s3 = s3
        self.lock = threading.Lock()
        self.known = {sha: key for sha, key in conn.execute("SELECT sha256,s3_key FROM docs")}
        self.by_sha8 = {}
        log(f"listing bucket {BUCKET}/{PREFIX}library/ ...")
        pag = s3.get_paginator("list_objects_v2")
        n = 0
        for page in pag.paginate(Bucket=BUCKET, Prefix=f"{PREFIX}library/"):
            for o in page.get("Contents", []):
                m = re.search(r"__([0-9a-f]{8})\.pdf$", o["Key"])
                if m:
                    self.by_sha8.setdefault(m.group(1), []).append(o["Key"])
                n += 1
        log(f"bucket has {n} library objects; state db knows {len(self.known)} docs")

    def existing_key(self, sha):
        for k in self.by_sha8.get(sha[:8], []):
            try:
                h = self.s3.head_object(Bucket=BUCKET, Key=k)
                if h["Metadata"].get("sha256") == sha:
                    return k
            except Exception:
                pass
        return None


def process(row, lib):
    data, used_ts, complete = fetch_pdf(row)
    sha = hashlib.sha256(data).hexdigest()
    with lib.lock:
        if sha in lib.known:
            return {"sha": sha, "used_ts": used_ts, "dup": True}
        title = effective_title(row)
        nt, doc_type, number, year = parse_meta(title, row["year"])
        jur = JURISDICTION.get(row["source"], "other")
        lang = row["lang"] or "unknown"
        key = f"{PREFIX}library/{jur}/{lang}/{doc_type}/{year}/{slugify(title)}__{sha[:8]}.pdf"
        lib.known[sha] = key  # reserve
    try:
        existing = lib.existing_key(sha)
        if existing:
            key = existing
        else:
            lib.s3.put_object(
                Bucket=BUCKET, Key=key, Body=data, ContentType="application/pdf",
                Metadata={"source": row["source"], "lang": lang, "year": year,
                          "original-url": ascii_meta(row["original_url"], 1200),
                          "archived-ts": used_ts, "sha256": sha})
    except Exception:
        with lib.lock:
            lib.known.pop(sha, None)
        raise Transient("s3 upload failed")
    pages, has_text = analyse_pdf(data)
    return {"sha": sha, "used_ts": used_ts, "dup": False,
            "doc": (sha, key, len(data), pages, has_text, title, nt, jur, lang,
                    doc_type, number, year, row["source"], now(), int(complete))}


def now():
    return dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def upload_manifests(s3):
    base = os.path.join(HERE, "input")
    if not os.path.isdir(base):
        return
    for root, _, files in os.walk(base):
        for fn in files:
            p = os.path.join(root, fn)
            rel = os.path.relpath(p, base).replace(os.sep, "/")
            key = f"{PREFIX}manifests/{rel}"
            try:
                s3.head_object(Bucket=BUCKET, Key=key)
                continue
            except Exception:
                pass
            ct = {"md": "text/markdown; charset=utf-8", "tsv": "text/tab-separated-values; charset=utf-8",
                  "html": "text/html; charset=utf-8"}.get(fn.rsplit(".", 1)[-1], "application/octet-stream")
            s3.upload_file(p, BUCKET, key, ExtraArgs={"ContentType": ct})
    log("manifests copied to bucket")


def state_key(shard):
    return f"{PREFIX}state/{shard}.sqlite"


def pull_state(s3, shard):
    """Fetch this shard's progress from the bucket when there is no local copy."""
    if os.path.exists(DB_PATH):
        return
    try:
        s3.download_file(BUCKET, state_key(shard), DB_PATH)
        log(f"pulled state for shard '{shard}' from bucket")
    except Exception:
        log(f"no saved state for shard '{shard}': starting fresh")


def push_state(conn, s3, shard, lock=None):
    snap = DB_PATH + ".snap"
    if os.path.exists(snap):
        os.remove(snap)
    dst = sqlite3.connect(snap)
    if lock:
        with lock:
            conn.commit()
            conn.backup(dst)
    else:
        conn.commit()
        conn.backup(dst)
    dst.close()
    s3.upload_file(snap, BUCKET, state_key(shard))
    os.remove(snap)


def cmd_run(args):
    s3 = s3_client()
    pull_state(s3, args.shard)
    conn = db()
    load_manifest(conn, args.scope)
    upload_manifests(s3)
    # rows marked done against a doc whose upload later failed: redo them
    fixed = conn.execute("UPDATE rows SET status='pending' WHERE status='done' AND "
                         "sha256 NOT IN (SELECT sha256 FROM docs)").rowcount
    conn.commit()
    if fixed:
        log(f"reset {fixed} rows whose document never reached the bucket")
    lib = Library(conn, s3)
    deadline = time.time() + args.max_minutes * 60 if args.max_minutes else None
    run_stats = {"shard": args.shard, "scope": args.scope, "started": now(), "workers": args.workers,
                 "done": 0, "dups": 0, "uploaded": 0, "failed": 0, "bytes_uploaded": 0}
    wlock = threading.Lock()

    def write(sql, params):
        with wlock:
            conn.execute(sql, params)

    passes = [("pending", "status='pending'")]
    if args.retry_failed:
        passes.append(("failed", "status='failed'"))
    else:  # one automatic retry of failures that were network/throttle problems
        passes.append(("transient", "status='failed' AND error LIKE 'transient:%' AND attempts < 3"))
    for name, where in passes:
        if STOP.is_set():
            break
        conn.row_factory = sqlite3.Row
        todo = [dict(r) for r in conn.execute(f"SELECT * FROM rows WHERE {where} ORDER BY priority, source, rowid")
                if in_scope(r["source"], args.scope)]  # the scope may have been narrowed since loading
        conn.row_factory = None
        if args.limit:
            todo = todo[:args.limit]
        log(f"== pass '{name}': {len(todo)} rows")
        if not todo:
            continue
        t0 = time.time()
        done = 0
        with ThreadPoolExecutor(args.workers) as ex:
            futs = {}
            it = iter(todo)

            def submit_next():
                if STOP.is_set():
                    return
                r = next(it, None)
                if r is not None:
                    futs[ex.submit(process, r, lib)] = r

            for _ in range(args.workers * 2):
                submit_next()
            while futs:
                fut = next(as_completed(list(futs)))
                row = futs.pop(fut)
                try:
                    res = fut.result()
                    if res.get("doc"):
                        write("INSERT OR IGNORE INTO docs VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", res["doc"])
                        run_stats["uploaded"] += 1
                        run_stats["bytes_uploaded"] += res["doc"][2]
                    else:
                        run_stats["dups"] += 1
                    write("UPDATE rows SET status='done', sha256=?, used_ts=?, error=NULL,"
                          " attempts=attempts+1, updated=? WHERE original_url=?",
                          (res["sha"], res["used_ts"], now(), row["original_url"]))
                    run_stats["done"] += 1
                except Exception as e:
                    if STOP.is_set() and isinstance(e, Transient):
                        submit_next()
                        continue  # interrupted by the deadline: leave the row as it was
                    err = str(e) if str(e).startswith("permanent") else f"transient: {e}"
                    write("UPDATE rows SET status='failed', error=?, attempts=attempts+1, updated=?"
                          " WHERE original_url=?", (err[:1000], now(), row["original_url"]))
                    run_stats["failed"] += 1
                done += 1
                if done % 25 == 0:
                    with wlock:
                        conn.commit()
                if done % 300 == 0:
                    push_state(conn, s3, args.shard, wlock)
                if done % 20 == 0 or done == len(todo):
                    rate = done / max(1, time.time() - t0)
                    eta = (len(todo) - done) / max(rate, 1e-6) / 60
                    log(f"{name} {done}/{len(todo)}  {rate:.2f}/s  eta {eta:.0f} min  "
                        f"uploaded {run_stats['uploaded']} dup {run_stats['dups']} "
                        f"failed {run_stats['failed']}  429/503 pauses {PACER.hits} gap {PACER.gap:.1f}s  "
                        f"{run_stats['bytes_uploaded'] / 1e9:.2f} GB")
                    if shutil.disk_usage(HERE).free < MIN_FREE_DISK:
                        log("!! disk below 2 GB free: stopping")
                        STOP.set()
                if deadline and time.time() > deadline and not STOP.is_set():
                    log("time budget reached: finishing in-flight files and stopping")
                    STOP.set()
                submit_next()
    run_stats["finished"] = now()
    push_state(conn, s3, args.shard, wlock)
    remaining = sum(1 for (src,) in conn.execute(
        "SELECT source FROM rows WHERE status='pending' OR "
        "(status='failed' AND error LIKE 'transient:%' AND attempts < 3)") if in_scope(src, args.scope))
    run_stats["remaining"] = remaining
    with open(os.path.join(HERE, "remaining.txt"), "w") as f:
        f.write(str(remaining))
    log(f"run finished: {json.dumps(run_stats)}")
    if not args.no_catalog:
        merged_catalog(s3, run_stats)


def merged_catalog(s3, run_stats=None):
    """Combine every shard's state from the bucket and write the catalog."""
    tmpdir = os.path.join(HERE, "merge-tmp")
    shutil.rmtree(tmpdir, ignore_errors=True)
    os.makedirs(tmpdir)
    shards = []
    for page in s3.get_paginator("list_objects_v2").paginate(Bucket=BUCKET, Prefix=f"{PREFIX}state/"):
        for o in page.get("Contents", []):
            if o["Key"].endswith(".sqlite") and "test" not in os.path.basename(o["Key"]):
                p = os.path.join(tmpdir, os.path.basename(o["Key"]))
                s3.download_file(BUCKET, o["Key"], p)
                shards.append(p)
    merged_path = os.path.join(tmpdir, "_merged.sqlite")
    m = db(merged_path)
    rank = "CASE {t}.status WHEN 'done' THEN 3 WHEN 'failed' THEN 2 ELSE 1 END"
    for p in shards:
        db(p).close()  # bring older state files up to the current schema
        m.execute("ATTACH DATABASE ? AS s", (p,))
        m.execute("INSERT OR IGNORE INTO docs SELECT * FROM s.docs")
        m.execute("INSERT OR IGNORE INTO rows SELECT * FROM s.rows")
        m.execute(f"""UPDATE rows SET (status, sha256, used_ts, attempts, error, updated) =
            (SELECT status, sha256, used_ts, attempts, error, updated FROM s.rows x
             WHERE x.original_url = rows.original_url)
            WHERE original_url IN (SELECT x.original_url FROM s.rows x WHERE
              {rank.format(t='x')} > (SELECT {rank.format(t='r')} FROM rows r
                                      WHERE r.original_url = x.original_url))""")
        m.commit()
        m.execute("DETACH DATABASE s")
    log(f"merged {len(shards)} shard state file(s)")
    summary = write_catalog(m, s3, run_stats)
    m.close()
    shutil.rmtree(tmpdir, ignore_errors=True)
    return summary


# ---------------------------------------------------------------- catalog


def write_catalog(conn, s3, run_stats=None):
    out = os.path.join(HERE, "catalog")
    os.makedirs(out, exist_ok=True)
    conn.row_factory = sqlite3.Row
    docs = [dict(r) for r in conn.execute("SELECT * FROM docs")]
    rows = [dict(r) for r in conn.execute("SELECT * FROM rows")]
    conn.row_factory = None
    by_sha = {}
    for r in rows:
        if r["status"] == "done" and r["sha256"]:
            by_sha.setdefault(r["sha256"], []).append(r)

    groups = {}
    for d in docs:
        srcs = by_sha.get(d["sha256"], [])
        tss = sorted(r["used_ts"] for r in srcs if r["used_ts"])
        d["first_archived"] = tss[0] if tss else ""
        d["last_archived"] = tss[-1] if tss else ""
        d["source_urls"] = sorted({r["original_url"] for r in srcs})
        d["source_count"] = len(d["source_urls"])
        d["sources"] = sorted({r["source"] for r in srcs})
        d["near_dup_group"] = ""
        d["preferred_in_group"] = ""
        d["translation_key"] = ""
        d["notes"] = ("cut-off capture: no complete copy found in the archive" if d.get("complete") == 0 else "")
        if d["number"] and d["year"] != "undated" and d["doc_type"] != "other":
            k = f"{d['jurisdiction']}|{d['lang']}|{d['doc_type']}|{d['number']}|{d['year']}"
            groups.setdefault(k, []).append(d)
            d["translation_key"] = f"{d['jurisdiction']}-{d['doc_type']}-{d['number']}-{d['year']}"
        else:
            for u in d["source_urls"]:
                m = re.search(r"uaelegislation\.gov\.ae/(?:en|ar)/legislations/(\d+)", u)
                if m:  # the portal uses one id for the EN and AR text of a law
                    d["translation_key"] = f"uaelegislation-{m.group(1)}"
                    break

    dup_rows = []
    gi = 0
    for k, ds in sorted(groups.items()):
        if len(ds) < 2:
            continue
        gi += 1
        gid = "nd-" + k.replace("|", "-")
        ds.sort(key=lambda d: (d["has_text"] or 0, d["last_archived"], d["size"] or 0), reverse=True)
        for i, d in enumerate(ds):
            d["near_dup_group"] = gid
            d["preferred_in_group"] = "true" if i == 0 else "false"
        dup_rows.append([gid, "near", "|".join(d["sha256"] for d in ds), ds[0]["sha256"],
                         f"same jurisdiction/lang/type/number/year ({k}); different bytes, kept all"])
    for sha, srcs in sorted(by_sha.items()):
        if len(srcs) > 1:
            dup_rows.append([f"ex-{sha[:12]}", "exact", sha, sha,
                             f"{len(srcs)} source URLs, identical bytes: "
                             + " | ".join(r["original_url"] for r in srcs)[:3000]])

    cat_cols = ["doc_id", "s3_key", "title", "title_normalized", "jurisdiction", "lang", "doc_type",
                "number", "year", "issuer_source", "size_bytes", "pages", "has_text_layer",
                "first_archived", "last_archived", "source_count", "source_urls", "near_dup_group",
                "preferred_in_group", "notes", "translation_key"]
    docs.sort(key=lambda d: d["s3_key"])
    with open(os.path.join(out, "catalog.csv"), "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(cat_cols)
        for d in docs:
            ht = "" if d["has_text"] is None else ("true" if d["has_text"] else "false")
            w.writerow([d["sha256"], d["s3_key"], d["title"], d["title_normalized"], d["jurisdiction"],
                        d["lang"], d["doc_type"], d["number"], d["year"], "|".join(d["sources"]) or d["source"],
                        d["size"], d["pages"] if d["pages"] is not None else "", ht, d["first_archived"],
                        d["last_archived"], d["source_count"], "|".join(d["source_urls"]),
                        d["near_dup_group"], d["preferred_in_group"], d["notes"], d["translation_key"]])
    with open(os.path.join(out, "catalog.jsonl"), "w", encoding="utf-8") as f:
        for d in docs:
            f.write(json.dumps({
                "doc_id": d["sha256"], "s3_key": d["s3_key"], "title": d["title"],
                "title_normalized": d["title_normalized"], "jurisdiction": d["jurisdiction"],
                "lang": d["lang"], "doc_type": d["doc_type"], "number": d["number"], "year": d["year"],
                "issuer_sources": d["sources"], "size_bytes": d["size"], "pages": d["pages"],
                "has_text_layer": None if d["has_text"] is None else bool(d["has_text"]),
                "first_archived": d["first_archived"], "last_archived": d["last_archived"],
                "source_count": d["source_count"], "source_urls": d["source_urls"],
                "near_dup_group": d["near_dup_group"] or None,
                "preferred_in_group": d["preferred_in_group"] == "true" if d["near_dup_group"] else None,
                "translation_key": d["translation_key"] or None, "notes": d["notes"]},
                ensure_ascii=False) + "\n")
    keymap = {d["sha256"]: d["s3_key"] for d in docs}
    with open(os.path.join(out, "sources.csv"), "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(["doc_id", "s3_key", "source", "host", "priority", "lang_guess", "original_url",
                    "archived_ts_used", "wayback_url_used", "title"])
        for r in rows:
            if r["status"] == "done" and r["sha256"]:
                w.writerow([r["sha256"], keymap.get(r["sha256"], ""), r["source"], r["host"],
                            r["priority"], r["lang"], r["original_url"], r["used_ts"],
                            f"https://web.archive.org/web/{r['used_ts']}id_/{r['original_url']}", r["title"]])
    with open(os.path.join(out, "duplicates.csv"), "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(["group_id", "type", "doc_ids", "preferred_doc_id", "reason"])
        w.writerows(dup_rows)
    with open(os.path.join(out, "failures.csv"), "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(["original_url", "source", "priority", "wayback_raw_url", "attempts", "error", "title"])
        for r in rows:
            if r["status"] == "failed":
                w.writerow([r["original_url"], r["source"], r["priority"], r["wayback_raw_url"],
                            r["attempts"], r["error"], r["title"]])

    summary = {"generated": now(), "unique_documents": len(docs),
               "bytes": sum(d["size"] or 0 for d in docs),
               "rows_by_status": {}, "by_jurisdiction": {}, "by_lang": {}, "by_doc_type": {},
               "exact_duplicate_urls_merged": sum(len(s) - 1 for s in by_sha.values() if len(s) > 1),
               "near_dup_groups": gi,
               "failures": sum(1 for r in rows if r["status"] == "failed"),
               "no_text_layer": sum(1 for d in docs if d["has_text"] == 0),
               "cut_off_captures": sum(1 for d in docs if d.get("complete") == 0)}
    for r in rows:
        k = f"{r['priority']}:{r['status']}"
        summary["rows_by_status"][k] = summary["rows_by_status"].get(k, 0) + 1
    for d in docs:
        for fld, key in (("by_jurisdiction", "jurisdiction"), ("by_lang", "lang"), ("by_doc_type", "doc_type")):
            summary[fld][d[key]] = summary[fld].get(d[key], 0) + 1
    if run_stats:
        summary["run"] = run_stats
    stamp = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    with open(os.path.join(out, "summary.json"), "w", encoding="utf-8") as f:
        json.dump(summary, f, indent=2, ensure_ascii=False)

    ct = {"csv": "text/csv; charset=utf-8", "jsonl": "application/x-ndjson; charset=utf-8",
          "json": "application/json; charset=utf-8"}
    for fn in ["catalog.csv", "catalog.jsonl", "sources.csv", "duplicates.csv", "failures.csv", "summary.json"]:
        s3.upload_file(os.path.join(out, fn), BUCKET, f"{PREFIX}catalog/{fn}",
                       ExtraArgs={"ContentType": ct[fn.rsplit('.', 1)[-1]]})
    s3.upload_file(os.path.join(out, "summary.json"), BUCKET, f"{PREFIX}catalog/run-log/{stamp}.json",
                   ExtraArgs={"ContentType": ct["json"]})
    log(f"catalog written: {len(docs)} docs, {gi} near-dup groups, "
        f"{summary['exact_duplicate_urls_merged']} exact-dup URLs merged, {summary['failures']} failures")
    return summary


def cmd_catalog(args):
    s = merged_catalog(s3_client())
    print(json.dumps({k: v for k, v in s.items() if k != "run"}, indent=2, ensure_ascii=False))


def cmd_spotcheck(args):
    conn = db()
    s3 = s3_client()
    docs = conn.execute("SELECT sha256,s3_key,title FROM docs").fetchall()
    for sha, key, title in random.sample(docs, min(args.n, len(docs))):
        body = s3.get_object(Bucket=BUCKET, Key=key)["Body"].read()
        ok = hashlib.sha256(body).hexdigest() == sha and is_pdf(body)
        snippet = ""
        if pypdf:
            try:
                rd = pypdf.PdfReader(io.BytesIO(body), strict=False)
                snippet = re.sub(r"\s+", " ", rd.pages[0].extract_text() or "")[:160]
            except Exception as e:
                snippet = f"(no text: {type(e).__name__})"
        print(f"{'OK ' if ok else 'BAD'} {key}\n    title: {title}\n    page1: {snippet}\n")


def main():
    global DB_PATH
    ap = argparse.ArgumentParser()
    ap.add_argument("--shard", default="local",
                    help="name of this runner's slice; its progress is kept at state/<shard>.sqlite in the bucket")
    sp = ap.add_subparsers(dest="cmd", required=True)
    p = sp.add_parser("load")
    p.add_argument("--scope", default="P1,P2")
    p.add_argument("--manifest", default=None)
    p = sp.add_parser("run")
    p.add_argument("--scope", default="P1,P2",
                   help="comma list of priorities and/or sources, e.g. P1 or centralbank.ae,adgm.com or all")
    p.add_argument("--workers", type=int, default=5)
    p.add_argument("--limit", type=int, default=0)
    p.add_argument("--max-minutes", type=float, default=0)
    p.add_argument("--retry-failed", action="store_true")
    p.add_argument("--no-catalog", action="store_true")
    sp.add_parser("catalog")
    sp.add_parser("status")
    p = sp.add_parser("spotcheck"); p.add_argument("-n", type=int, default=20)
    a = ap.parse_args()
    DB_PATH = os.path.join(HERE, f"state-{a.shard}.sqlite")
    {"load": cmd_load, "run": cmd_run, "catalog": cmd_catalog, "status": cmd_status,
     "spotcheck": cmd_spotcheck}[a.cmd](a)


if __name__ == "__main__":
    main()
