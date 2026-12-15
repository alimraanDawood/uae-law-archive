# UAE law archive

Downloads archived UAE legislation PDFs from the Internet Archive's Wayback Machine and stores them in the Contabo S3 bucket `uae-law-archive`. Files are de-duplicated by SHA-256 and listed in a catalog. The brief is `input/HANDOFF.md` and the source priorities are in `input/SOURCES.md`.

The Internet Archive blocks every Contabo server, so this can't run on our VPSs. It runs on GitHub Actions or a PC.

## Bucket layout

```
library/<jurisdiction>/<lang>/<doc_type>/<year>/<slug>__<sha8>.pdf   one object per unique file
catalog/catalog.csv|jsonl, sources.csv, duplicates.csv, failures.csv, summary.json, run-log/
state/<shard>.sqlite      progress of each runner (resumable)
manifests/                the input manifests
```

## Runners ("shards")

Each runner takes a **scope** (priorities and/or source names) and a **shard** name, and keeps its progress in `state/<shard>.sqlite` in the bucket. Give two runners scopes that don't overlap. Every run ends by merging all shards into one catalog.

### GitHub Actions

Actions → *archive* → Run workflow. You can also start it from the command line:

```
gh workflow run archive.yml -f shard=actions-p1p2 -f scope=P1,P2
```

A run stops after about 5⅓ hours, saves its progress and starts the next run, until nothing is left (at most 40 runs).

### A PC

```
pip install boto3 requests pypdf
# .env beside archive.py: S3_ENDPOINT, S3_REGION, S3_ACCESS_KEY_ID, S3_SECRET_ACCESS_KEY, S3_BUCKET=uae-law-archive
python archive.py --shard pc run --scope centralbank.ae,mof.gov.ae
```

Stop it with Ctrl+C. To resume, run the same command again; progress is pushed every 300 files.

Other commands: `status`, `catalog` (rebuild the merged catalog), `spotcheck -n 20`.

Archived copies may be outdated or superseded. Never present one as current law.
