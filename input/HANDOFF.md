# Brief: build a UAE legal-document archive in S3

You are picking up a task from an earlier Claude session. Read this whole file, then `SOURCES.md`, before doing anything.

## Goal

Download archived copies of UAE legislation and related legal documents (English and Arabic) from the Internet Archive's Wayback Machine, and store them in the user's S3 bucket as a clean, de-duplicated, well-catalogued library that is easy to search and process later.

## Background (what the earlier session found)

- The official Dubai Legislation Portal (`dlp.dubai.gov.ae`) and several other UAE government legal sites drop connections from outside the UAE. Paid UAE proxies were tried and failed:
  - A datacenter IP was dropped by the site.
  - A residential proxy (ProxyEmpire) refuses `.gov.ae` domains with "CONNECT 403".
  - **Do not try proxies.** Use the Wayback Machine.
- The Wayback Machine has saved copies of these sites. Raw archived files download fine from outside the UAE. This was verified: `Law No. (31) of 2015.pdf` came back as a valid 1.1 MB PDF.
- The earlier session queried the Wayback index (the CDX API) for 38 UAE domains and built download manifests: **54,768 unique PDFs**, de-duplicated by URL only. File contents have not been compared yet.

## Files you are given (in this folder)

| File | What it is |
|---|---|
| `SOURCES.md` | Every source with counts and a **priority (P1/P2/P3/skip) set by the user**. Follow it. |
| `manifests/ALL.tsv` | All 54,768 PDFs, one row each |
| `manifests/<source>.tsv` | The same rows, split per source |
| `manifests/SUMMARY.tsv` | Counts per source and language |

Manifest columns (tab-separated, with a header row):

`source  host  tier  lang  year  archived_ts  original_url  wayback_raw_url  s3_key_suffix  title`

- `wayback_raw_url` = `https://web.archive.org/web/<archived_ts>id_/<original_url>`. The `id_` suffix returns the **original file bytes** without the Wayback toolbar. Always download this URL.
- `lang` is a guess from the URL (`en`, `ar` or `unknown`). Confirm it in phase 4.
- `year` is parsed from the URL path where present, otherwise empty.
- `tier` is `core-legal` or `other-gov`. Prefer the priority in `SOURCES.md`.

## Before you start: ask the user for

1. **S3 bucket name and region**, and a key prefix (default `uae-law-archive/`).
2. **The final priorities** in `SOURCES.md`, if they haven't edited it yet. P1 is about 3.6k files, P2 about 22.6k, and P3 about 28.6k, of which KHDA's 12.5k are mostly school inspection reports.
3. **Confirmation of AWS access.** Use their existing AWS CLI profile or SSO login (`aws sts get-caller-identity`).
   - **Never ask them to paste access keys into chat.** If they aren't set up, have them run `aws configure` or `aws sso login` themselves.
   - Before creating a bucket, changing its settings, or doing a large upload, confirm with the user.
4. **Where to run it.**
   - Their PC is fine for P1 and P2.
   - For everything, about 55k files and tens of GB, suggest a small EC2 instance in the same region as the bucket, which avoids home-upload limits. **Ask; don't create cloud resources yourself without a yes.**

## Target S3 layout

```
s3://<bucket>/uae-law-archive/
  library/                                   # one object per UNIQUE document (by content)
    <jurisdiction>/<lang>/<doc_type>/<year>/<slug>__<sha8>.pdf
  catalog/
    catalog.csv                              # one row per unique document (master catalog)
    catalog.jsonl                            # same data, JSON lines (keeps lists intact)
    sources.csv                              # one row per (document, source URL), i.e. provenance
    duplicates.csv                           # exact and near-duplicate groups
    failures.csv                             # downloads that failed or weren't PDFs
    run-log/<timestamp>.json                 # what each run did
  text/                                      # phase 4: extracted text, same path as library/ but .txt
  manifests/                                 # copy of the input manifests and SOURCES.md, for the record
  index.html                                 # optional: searchable browser index
```

### Naming rules
- **jurisdiction**, from the source:
  - `dubai`: dlp, legal.dubai, slc.dubai, dubaicourts, dc.gov.ae, dubailand, rera, vara, dm, dha, dewa, rta, dubaided, dubaipolice, khda
  - `federal`: uaelegislation, moj, elaws.moj, mohre, mof, u.ae, sca, centralbank, tax.gov.ae
  - `difc`: difc.ae, difc.com, dfsa, difccourts
  - `adgm`: adgm.com
  - `abu-dhabi`: adjd, abudhabi.gov.ae, tamm
  - `sharjah`: shj.ae, sharjah.ae
  - `rak`: rak.ae
  - `ajman`: ajman.ae
- **lang**: `en`, `ar` or `unknown`. Update it after text extraction.
- **doc_type**: parsed from the title, English and Arabic. Order matters (first match wins):
  - `federal-decree-law`: "Federal Decree-Law", "مرسوم بقانون اتحادي"
  - `federal-law`: "Federal Law", "قانون اتحادي"
  - `law`: "Law No.", "قانون رقم"
  - `decree`: "Decree", "مرسوم"
  - `executive-council-resolution`: "Executive Council Resolution", "قرار المجلس التنفيذي"
  - `cabinet-resolution`: "Cabinet Resolution", "قرار مجلس الوزراء"
  - `resolution`: "Resolution", "قرار"
  - `administrative-order`: "Administrative Order", "أمر إداري"
  - `local-order`: "Local Order", "أمر محلي"
  - `regulation`: "Regulation" or "Rules", "لائحة" or "نظام"
  - `circular`: "Circular", "تعميم"
  - `judgment`: "Judgment" or "Case No.", "حكم"
  - `explanatory-note`: "Explanatory Note", "مذكرة"
  - `guide`: "Guide" or "Guidelines", "دليل"
  - `other`: anything else
- **year**: the year the law was issued, parsed from the title (e.g. "of 2015" or "لسنة 2015"), otherwise the manifest `year`, otherwise `undated`.
- **slug**: a short, filesystem-safe version of the title, max 80 characters.
  - Keep Arabic letters: S3 keys may be UTF-8.
  - Replace `/ \ : * ? " < > |` and whitespace runs with `-`.
- **sha8**: the first 8 hex characters of the file's SHA-256. This makes keys unique and stable across reruns.

### catalog.csv columns
`doc_id (full sha256), s3_key, title, title_normalized, jurisdiction, lang, doc_type, number, year, issuer_source, size_bytes, pages, has_text_layer, first_archived, last_archived, source_count, source_urls (pipe-joined), near_dup_group, preferred_in_group (bool), notes`

## Duplicates: how to handle them

Duplicates will exist: the same law appears on dlp, legal.dubai, slc and uaelegislation; the same file is archived under several URLs; and there are scanned and digital versions.

1. **Exact duplicates (same bytes).** Compute the SHA-256 of every download, and store each unique hash **once** in `library/`. Every other URL with that hash becomes an extra row in `sources.csv`, with `source_count` and `source_urls` updated in the catalog. Before uploading, check whether `library/` already has that hash: list the bucket once into a local hash set, and keep the set updated. Reruns then never re-upload.
2. **Same document, different file** (re-scans, a different source, or an amended consolidation). Build a key from `jurisdiction + lang + doc_type + number + year`, with the number and year parsed from the title (e.g. Law No. (26) of 2007 → `law-26-2007`).
   - Rows that share the key go in one `near_dup_group`. **Keep all of them** (they may be different versions).
   - Mark one `preferred_in_group = true`: prefer the one with a text layer, then the latest `last_archived`, then the larger file.
   - In phase 4, confirm the groups with text similarity, such as MinHash or simhash on the extracted text. Pairs over about 0.9 similarity are near-duplicates. Pairs below that are probably different versions or different documents, so record which in `notes`.
3. **English and Arabic versions of the same law** are **not** duplicates. Link them with a shared `number + year + doc_type` key, and add a `translation_of` column if useful.
4. Write all of this to `duplicates.csv` (`group_id, type (exact|near), doc_ids, preferred_doc_id, reason`).

## Phases

**Phase 0: setup.**
- Python 3.11+, `requests` or `httpx`, `boto3`, `pypdf` (for page count and text-layer check). Use a virtual environment.
- Copy the manifests and `SOURCES.md` to `s3://.../manifests/`.

**Phase 1: download, in priority order (P1 → P2 → P3).**
- Download each `wayback_raw_url` to a local staging folder, or stream it.
- Be polite to the Internet Archive. It is a free non-profit service and it rate-limits.
  - Run **at most 4–6 downloads at a time**.
  - Send a descriptive User-Agent, e.g. `uae-law-archive/1.0 (personal legal research)`. **Don't put the user's name or email in it.**
  - On HTTP 429, 503 or a timeout, retry with exponential backoff and jitter (start at 10 s, max 5 tries). If 429s keep coming, lower concurrency.
- Validate each file:
  - It must start with `%PDF`.
  - If it doesn't, try the redirect target. If it's still not a PDF, log it to `failures.csv`. Common cases are HTML error pages and archive "redirect" captures.
  - For failures, ask the CDX API for **other captures of the same URL** (`&filter=statuscode:200` without `collapse`) and try an older or newer timestamp.
- Make it resumable. Keep a local `state.sqlite` (or a JSON lines file) of done, failed and skipped URLs, so a rerun picks up where it stopped. **Write progress every N files.**

**Phase 2: dedup and upload.**
- Hash each file, apply the duplicate rules above, and upload only new hashes to `library/` with the right key.
- Set `Content-Type: application/pdf`.
- Put metadata on each object: `x-amz-meta-source`, `-lang`, `-year`, `-original-url`, `-archived-ts`. S3 metadata must be ASCII, so URL-encode any Arabic.
- Add the S3 storage class only if the user asks, e.g. `INTELLIGENT_TIERING` for a large P3.

**Phase 3: catalog.**
- Write `catalog.csv`, `catalog.jsonl`, `sources.csv`, `duplicates.csv` and `failures.csv`, then upload them.
- Print a summary: unique documents per jurisdiction, language and type, plus exact duplicates removed, near-dup groups and failures.

**Phase 4 (optional, ask first): text and language.**
- Extract text with `pypdf` or `pdfminer`.
  - Mark `has_text_layer = false` for scans. OCR them only if the user wants it: `ocrmypdf` with `ara+eng`, which is slow.
  - Detect language from the text and fix `lang`. Moving an object means copying it to the new key, then deleting the old one; **confirm with the user before any deletes**.
- Upload the text to `text/`.
- Run the near-duplicate similarity check.

**Phase 5: extra discovery (after P1/P2 are done, ask first).**
- The manifests only include files the archive labelled `application/pdf`. Re-query the CDX API per domain for `.doc`, `.docx` and `.pdf` URLs **regardless of mimetype**:
  - Fetch with `&fl=timestamp,original,mimetype,statuscode&filter=statuscode:200&collapse=urlkey`.
  - Filter locally on `original` matching `\.(pdf|docx?)(\?|$)`.
- Re-try `tax.gov.ae`, whose index query timed out.
- Query by **path prefix** for big domains if `matchType=domain` returns 504. Example: `url=dlp.dubai.gov.ae/Legislation%20Reference/&matchType=prefix`.
- Live sites listed in `SOURCES.md` (ADGM and DFSA Thomson Reuters rulebooks, Central Bank rulebook, WIPO Lex and others) are HTML databases. They need a small polite crawler that respects robots.txt and the site's terms, so **ask the user before crawling any live site**.

## Useful facts

- CDX API: `https://web.archive.org/cdx/search/cdx?url=<domain>&matchType=domain&fl=timestamp,original,mimetype&filter=statuscode:200&filter=mimetype:application/pdf&collapse=urlkey`
  - Big domains time out (504). Retry after a pause, or split by `matchType=prefix` paths.
  - Use `&showNumPages=true` and `&page=N` to page through very large results.
- Dubai portal URL patterns:
  - English: `https://dlp.dubai.gov.ae/Legislation%20Reference/<YEAR>/<title>.pdf`
  - Arabic: `https://dlp.dubai.gov.ae/Legislation%20Ar%20Reference/<YEAR>/<arabic title>.pdf`
- Size estimate: see the note at the end of this file. Budget disk and upload accordingly.
- Archived copies may be **outdated or superseded**. The catalog keeps `first_archived` and `last_archived` so the user can judge. Never present a document as current law.

## Done means

- Every P1 and P2 manifest row is either in the library (or mapped to an existing document as a duplicate) or listed in `failures.csv` with a reason.
- `catalog.csv`, `sources.csv` and `duplicates.csv` are in S3 and agree with the bucket contents. Spot-check 20 random rows: open the PDF from S3 and confirm the title matches.
- A short report to the user: counts, failures, storage used, and what's left (P3, phase 4, phase 5).

## Safety and privacy

- Don't put AWS keys, the user's name or email in code, logs, User-Agents or chat.
- Don't make the bucket or objects public, and don't change bucket policies, unless the user asks.
- Don't delete anything in S3 without the user confirming what will be deleted.
- The documents are public government publications. Still, tell the user to check the Internet Archive's terms before any redistribution.

## Size estimate (sampled 2026-12-15)

The earlier session downloaded 30 random manifest rows:
- 29 were valid PDFs.
- 1 was not: an archive capture that wasn't the file, so expect a few percent failures that need the "try another capture" step.
- Sizes averaged about 1.6 MB, with a median of about 280 KB. A few large scans of 5–19 MB pull the average up.

Rough totals before de-duplication:
- **P1 (about 3.6k files):** about 2–6 GB
- **P1 + P2 (about 26k files):** about 15–40 GB
- **Everything (about 55k files):** about 40–90 GB

At 4–6 parallel downloads, the Internet Archive typically serves roughly 1–3 files a second. P1 should take under an hour, P1 + P2 several hours, and everything most of a day. Run it in the background (e.g. `nohup`, `tmux`, or a scheduled task) with the resumable state file.
