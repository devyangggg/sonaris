# Sonaris

Local, rights-aware whole-song similarity search. Analyze an approved catalogue once; upload a reference to score its **five highest-scoring distinct matches** across selected musical aspects. Uploads are temporary unless explicitly enrolled with a previously approved, exact-file-bound rights record. This is an engineering portfolio prototype, **not** a playback service or a public upload endpoint.

## What runs

- Python 3.11+, `uv`, PostgreSQL + pgvector and a private S3-compatible bucket (MinIO locally). The React + TypeScript/Vite dashboard is compiled to static files served by FastAPI; in development Vite proxies to the API. TanStack Query manages frontend requests and upload-job polling. A separate Python worker handles durable catalogue analysis and uploaded-reference jobs.
- Ten aspect slots: rhythm, drums, bass, melody, harmony, vocals, lyrics, production, structure and overall. Deterministic DSP features provide a baseline, not a pretrained music model or a calibrated probability of liking a track. Drum/bass representations from the mix are labeled proxies. Vocals require a locally supplied separator; otherwise that aspect is unavailable. Lyrics require separately authorized text.
- For a search, only comparable available aspects contribute; their score is a weighted average and coverage reports the share of usable reference weight. A candidate with no comparable aspect is excluded. Results sort descending, with stable ID ties; fewer than five results are valid.

No recordings, checkpoints, credentials or private rights evidence are included. Do **not** use external music downloads or add media to Git. The application does not provision paid cloud infrastructure.

## Local setup (PostgreSQL + MinIO)

```sh
uv sync --group dev
npm ci --prefix dashboard
npm run build --prefix dashboard
docker compose up -d
uv run python -m sonaris.cli init-db
uv run uvicorn sonaris.api:app --host 127.0.0.1 --port 8000
```

In another terminal, with the same environment:

```sh
uv run python -m sonaris.worker
```

Open <http://127.0.0.1:8000/> to use the built React dashboard. Compose binds PostgreSQL and MinIO to loopback and initializes a private local bucket. For frontend changes, run `npm run dev --prefix dashboard` and open <http://127.0.0.1:5173/> while FastAPI runs on port 8000; Vite proxies `/v1` and `/health` locally. The production-style `/` route serves only the compiled `dashboard/dist/`, so rebuild after UI changes. Both servers bind to loopback; do not expose them without authentication, abuse limits, upload isolation and a privacy review. The Docker-backed services require a running Docker daemon.

### Without Docker: local development mode

Use a single database file and object root for **the CLI, API and worker**:

```sh
mkdir -p .sonaris
export SONARIS_DATABASE_URL="sqlite:///$PWD/.sonaris/local.db"
export SONARIS_LOCAL_OBJECT_ROOT="$PWD/.sonaris/objects"
uv sync --group dev
npm ci --prefix dashboard
npm run build --prefix dashboard
uv run python -m sonaris.cli init-db
uv run uvicorn sonaris.api:app --host 127.0.0.1 --port 8000
# In another terminal with those same exports: uv run python -m sonaris.worker
```

SQLite and the local object adapter are for development/tests; production storage uses PostgreSQL + pgvector and private S3. Uploaded WAV, FLAC or OGG must be decodable, at most 100 MiB and 15 minutes with default settings. Set `SONARIS_MAX_UPLOAD_BYTES`, `SONARIS_MAX_DURATION_SECONDS` and `SONARIS_JOB_TTL_SECONDS` before starting both processes if adjusting limits.

## Approve and register catalogue data

**Review rights outside the web API.** A file being available or uploadable does not establish rights to store, analyze, recommend, train on or publicly show it. Prepare a local JSON rights record, for example:

```json
{
  "rights_id": "approved-001",
  "source_id": "catalogue-001",
  "owner_id": "local-curator",
  "license_identifier": "verified-permission-id",
  "evidence": "private review reference (do not put real evidence in Git)",
  "verified": true,
  "permissions": {
    "catalogue_storage": true,
    "catalogue_analysis": true,
    "recommendation_visibility": true,
    "model_training": false,
    "public_derived_demo": false,
    "audio_redistribution": false,
    "lyrics_analysis": false
  }
}
```

Save the real record and evidence **outside Git**; its source, recording and composition permissions must actually be reviewed. Bind a contributed upload to the **exact approved original** with `--approved-file`:

```sh
uv run python -m sonaris.cli approve-rights /private/rights.json --approved-file /private/approved-recording.wav
```

For catalogue imports, use the same reviewed rights process, then register a JSON array of local files such as:

```json
[{"path":"/private/approved-recording.wav","rights_id":"approved-001","title":"Approved title","artist":"Approved artist","owner_id":"local-curator"}]
```

```sh
uv run python -m sonaris.cli register-manifest /private/catalogue.json
uv run python -m sonaris.cli list-tracks
```

The worker analyzes registered tracks and indexes compatible whole-song features. `POST /v1/analysis/jobs` can enqueue/retry a registered track. During upload search, tick enrollment only when the file matches the exact-file-bound reviewed rights ID and owner ID. The current search is scored **before** the contribution is indexed, so it cannot recommend itself. Training requires a separate verified `model_training` grant. Without verified enrollment, the staging object and derived query data are purged after the job; short-lived orphan cleanup also handles interrupted work. Configure S3 lifecycle expiration for `queries/` before using a remote bucket. Do not place a public CDN or audio playback URL in front of catalogue originals.

## API and evaluation

- `POST /v1/search` searches using an already indexed `track_id`; choose `aspects` and optional `weights`/`filters`. No result-count option exists: up to **five** distinct tracks are returned.
- `POST /v1/search/jobs` accepts multipart `audio` and JSON `options`; `GET /v1/search/jobs/{id}` returns job progress, results and separate enrollment status. `DELETE /v1/search/jobs/{id}` requests cancellation while the job is eligible to cancel.
- `GET /v1/tracks`, `GET /v1/tracks/{id}/analysis`, `POST /v1/feedback`, `GET`/`DELETE /v1/profiles/{id}` support the local dashboard.
- `python -m sonaris.evaluation --help` evaluates a frozen manifest and explicitly supplied judgments/rankings; `python -m sonaris.training --help` trains the optional rhythm/drum projection from separately training-permitted, explicitly labeled triplets and reports when no eligible labels exist. No quality or training benchmark is claimed without real permitted data.

Run focused checks with `uv run pytest tests/test_domain.py tests/test_catalogue.py tests/test_analyzer.py tests/test_retrieval.py tests/test_query.py tests/test_api.py tests/test_evaluation.py tests/test_training.py`, `uv run ruff check src tests`, `npm test --prefix dashboard` and `npm run build --prefix dashboard`. UI component tests use mocked API responses; run a browser-level upload flow against the real API and worker before claiming end-to-end behavior. Tests use numeric, nonmusical local audio signals only. See [plan.md](plan.md) for milestones and [Music_Intelligence_Engine_Specification.md](Music_Intelligence_Engine_Specification.md) for behavior and permission details.
