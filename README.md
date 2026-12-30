# Sonaris

**Find songs by sound, not just genre labels.** Upload a song you already like, choose which parts of its sound matter to you, and get **up to five** ranked matches from a catalogue you are permitted to analyze. Sonaris compares whole recordings; it does not predict how much you will like a song.

This is a local engineering portfolio prototype, not a playback service or a public upload endpoint. The repository includes **no music files, private rights evidence, trained recommendation weights, or song database**. Bring your own rights-reviewed recordings to get results; do not commit recordings, checkpoints, credentials or private rights evidence.

## How it works

Think of Sonaris as a comparison desk: it makes the same kind of sound notes for every approved catalogue track and for your uploaded reference, then finds the closest notes in the areas you choose.

```text
Approved recordings -> rights check -> background worker -> whole-song features -> catalogue
                                                                    |
Your WAV/FLAC/OGG -> local API -> worker -> features -> approximate neighbour shortlist
                                                -> exact weighted scoring -> up to five matches
```

1. An administrator registers recordings with independently reviewed storage, analysis and recommendation permissions. A worker analyzes each **whole song ahead of searches** and stores its feature vectors; tracks can be reindexed when analysis changes.
2. You upload a reference recording. The worker analyzes it on the spot with the same method; its audio is normally temporary.
3. You select aspects such as rhythm or harmony and can adjust their relative weights. A per-aspect approximate nearest-neighbour index shortlists eligible tracks; Sonaris then computes the existing weighted scores **exactly on that shortlist**, applying permissions, exclusions and duplicate checks. It expands the shortlist if fewer than five distinct results survive. Only aspects available for **both** songs contribute; **Coverage** tells you how much of your selected sound could actually be compared.

The ten selectable aspects are **rhythm, drums, bass, melody, harmony, vocals, lyrics, production, structure and overall**. They are not ten isolated stems. Most use signal measurements from the complete mix: melody and bass can only be *proxies* for those parts; structure is summarized over the whole recording, not matched by section. With the optional pretrained Demucs separator, the worker can estimate drum, bass and vocal stems. Drums and vocals are unavailable without a usable stem; bass otherwise uses a low-frequency mix proxy. Silence, a missing stem or insufficient input can make other aspects unavailable too. Lyrics are **not transcribed from audio**: only separately supplied, authorized text can be analyzed through the API, and the normal dashboard upload does not collect lyrics. No rhyme analysis is implemented.

A match score expresses similarity between comparable audio features, **not** a likelihood you will enjoy a track or a validated improvement over another recommender. Coverage falls when the requested aspects cannot be compared. The index makes retrieval approximate: the returned five are ordered by their exact computed scores, but the shortlist can miss a globally higher-scoring song. Exact matching recordings and confidently detected shared recordings or excerpts are excluded; covers, remixes and every same-artist track are **not** guaranteed to be excluded.

## What this project uses

| Part | Technology | What it does |
| --- | --- | --- |
| Dashboard | React 19, TypeScript, Vite 7, TanStack Query | Step-by-step upload, job polling, catalogue browsing and feedback |
| API and background jobs | Python 3.11+, FastAPI, Uvicorn, SQLAlchemy | Accepts local requests, stores jobs and rights records; a separate worker analyzes audio |
| Audio analysis | SoundFile, NumPy, SciPy | Decodes WAV/FLAC/OGG and calculates deterministic whole-song signal features |
| Nearest-neighbour lookup | SciPy `cKDTree` (already installed) | Keeps an in-memory index for each compatible aspect/vector version; uses approximate queries to shortlist candidates before exact weighted scoring |
| Optional stem separation | Pretrained Demucs (`htdemucs`) and PyTorch | Estimates drums, bass and vocals when explicitly enabled; first use may download its checkpoint |
| Data | SQLite + private local files by default; optional PostgreSQL/pgvector + S3-compatible storage (MinIO locally) | Holds catalogue metadata, features and original recordings |
| Offline research | Evaluation, calibration and optional training CLIs | Tests quality with permitted recordings and human judgments; the optional trainer does **not** change live ranking automatically |

The main code path is [the React app](dashboard/src/App.tsx) and [search form](dashboard/src/components/SearchForm.tsx) → [FastAPI](src/sonaris/api.py) → [worker](src/sonaris/worker.py) → [analyzer](src/sonaris/analyzer.py) and [features](src/sonaris/features.py) → [ANN shortlist](src/sonaris/ann.py) and [ranking](src/sonaris/retrieval.py). [CLI commands](src/sonaris/cli.py) and [catalogue storage](src/sonaris/catalogue.py) prepare the searchable tracks.

**Did we train a recommendation model?** No custom trained model or weights are shipped or used in live searches. Default ranking uses deterministic audio features and cosine similarity. Demucs, if enabled, is **pretrained by its upstream authors**; its checkpoint is downloaded to your local cache, not committed here. An optional rhythm/drum training experiment exists but requires separately training-permitted, labeled data and is not the deployed ranker. A `model_training` rights flag grants permission; it does not mean training has happened.

**Index lifecycle:** The API and worker each build their own in-memory `cKDTree` indexes on the first search. Catalogue analysis, track deletion or rights changes increment a database revision, so each process rebuilds on its next search. No separate vector server, model training or index file is required. Searches with restrictive metadata filters use exhaustive ranking to avoid losing filtered tracks in the shortlist. Approximation helps only when the catalogue is large enough; measure shortlist recall against exhaustive ranking before claiming speed or recommendation-quality gains.

## Local setup (recommended: SQLite + private local objects)

You need Python 3.11+, [uv](https://docs.astral.sh/uv/), Node.js 22.12+ (or 20.19+) and npm. Use Python 3.11 or 3.12 on Intel macOS if you plan to enable Demucs. You also need your own rights-reviewed WAV, FLAC or OGG files: a fresh clone has **no tracks to recommend**. See [Approve and register catalogue data](#approve-and-register-catalogue-data) before expecting search results.

From the repository root, use the **same** database file and object root for the CLI, API and worker. For a machine with about 5 GB free, keep catalogue originals under 2 GiB and at least 2 GiB available for scratch, model downloads and in-flight transfers. The download CLI enforces configurable limits; manual registration does not enforce a total catalogue quota. Keep the database, objects and rights evidence private.

```sh
umask 077
mkdir -p .sonaris
export SONARIS_DATABASE_URL="sqlite:///$PWD/.sonaris/local.db"
export SONARIS_LOCAL_OBJECT_ROOT="$PWD/.sonaris/objects"
uv sync --group dev
npm ci --prefix dashboard
npm run build --prefix dashboard
uv run python -m sonaris.cli init-db
```

Start the API in this terminal:

```sh
uv run uvicorn sonaris.api:app --host 127.0.0.1 --port 8000
```

In **another terminal**, repeat the two `export SONARIS_...` lines above and start the worker:

```sh
uv run python -m sonaris.worker
```

Open <http://127.0.0.1:8000/>. The API serves the compiled React dashboard from `dashboard/dist/`; rebuild after UI changes. For frontend development, keep the API running, run `npm run dev --prefix dashboard` in a third terminal and open <http://127.0.0.1:5173/>. Vite proxies `/v1` and `/health` to port 8000. Both servers bind to loopback; this is **not** an authenticated public service.

### Use the dashboard

1. **Add catalogue tracks first.** Follow [Approve and register catalogue data](#approve-and-register-catalogue-data); leave the worker running until it analyzes the registered tracks. Check `uv run python -m sonaris.cli list-tracks` or the **Catalogue** view for their readiness.
2. Select **Start** → **Reference**. Upload a decodable WAV, FLAC or OGG (up to 100 MiB and 15 minutes by default). MP3 and MP4 are not accepted.
3. In **Sound**, select one or more aspects; all ten are initially selected with equal weights. Open **Adjust aspect weights** if, for example, drums should matter more. If you request *only* drums or vocals, enable Demucs and index the catalogue with it first; otherwise the app reports the unavailable reference aspect instead of guessing.
4. In **Review**, leave **Optional catalogue enrollment** off for an ordinary search. To retain your uploaded recording, you must first approve its **exact file** with matching rights and owner IDs; the checkbox alone does not grant permission. Select **Analyze reference** and wait for the separate worker to finish.
5. Read the ranked results: **Match score** is audio similarity, **Coverage** is how much of your chosen sound was compared, and **Compared aspects** shows what contributed. You may get fewer than five matches if the catalogue has fewer eligible, comparable tracks. Use **Like/Dislike** for explicit local-profile feedback; it does not retrain live ranking. **Catalogue** lets you inspect track analysis; **Profile** shows or resets feedback for a profile ID.

Without approved enrollment, upload objects are cleaned after the job; interrupted jobs may need expiry cleanup. Search happens **before** an approved contribution is added to the catalogue, so that upload cannot recommend itself in the same request. The local catalogue, database and downloaded model cache live on your machine by default—not in this Git repository.

If you see **No approved tracks yet**, register reviewed recordings and let the worker analyze them. If a search has **no eligible matches**, check catalogue readiness and try other aspects or a different recording. For a **drum-only or vocal-only** search, enable the separator and refresh existing analyses as described below. If a job stays pending, confirm that the API and worker are running with the same database and object-root exports.

### Optional Demucs separation

The default worker does not install or run Demucs. To enable estimated drum and vocal stems (and a better-separated bass input), start the worker with the optional dependency and explicit configuration:

```sh
export SONARIS_SEPARATOR=demucs
export SONARIS_DEMUCS_DEVICE=cpu
export HF_HOME="$PWD/.sonaris/model-cache"
uv run --extra separator python -m sonaris.worker
```

Use the same database and object root as the API and CLI. When enabled, Demucs downloads its official pretrained `adefossez/htdemucs` safetensors checkpoint on first use; allow network access and disk space for the model cache, optional PyTorch dependencies, audio and scratch data. CPU separation can take substantial time. The cache location above is inside the ignored local `.sonaris/` directory. If the package or model cannot be loaded, the configured worker fails at startup rather than silently disabling separation. Without `SONARIS_SEPARATOR=demucs`, the baseline continues to run without a model. The locked environment excludes Python 3.13+ on Intel macOS because Demucs requires a Torch version without wheels for that combination; use Python 3.11 or 3.12 there.

### Optional PostgreSQL + MinIO integration setup

Instead of the two local exports above, run `docker compose up -d` before `uv run python -m sonaris.cli init-db`, then start the API and worker with the default service settings. Compose binds PostgreSQL and MinIO to loopback and initializes a private local bucket; it requires a running Docker daemon. No paid cloud S3 bucket is required.

SQLite and the local object adapter are for this local pilot and tests; PostgreSQL + pgvector and private S3 remain available for a future scale/deployment decision. Uploaded WAV, FLAC or OGG must be decodable, at most 100 MiB and 15 minutes with default settings; MP3 and MP4 are unsupported. Set `SONARIS_MAX_UPLOAD_BYTES`, `SONARIS_MAX_DURATION_SECONDS` and `SONARIS_JOB_TTL_SECONDS` before starting both processes if adjusting limits.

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

When extractor behavior changes, previously stored analysis remains historical and must not be searched as the active version. Queue eligible tracks without the current analysis version, then run the same worker until the returned pending count has completed:

```sh
uv run python -m sonaris.cli reindex-catalogue
uv run python -m sonaris.worker --once  # repeat for each pending track, or run the worker continuously
```

The command is safe to repeat; it does not duplicate queued analysis jobs. A newly uploaded reference analyzed with the current version cannot compare with stale catalogue vectors. Tracks already analyzed at the current version without a separator need an explicit refresh after enabling Demucs:

```sh
uv run --extra separator python -m sonaris.cli reindex-catalogue --refresh-stems
uv run --extra separator python -m sonaris.worker --once  # repeat for each queued track
```

This also queues eligible current-version tracks whose drums are `missing_input`. Run the Demucs-enabled worker to process those jobs; otherwise they will remain unavailable. Revoked tracks are not queued.

Search excludes the reference recording itself, including strongly matching excerpts when fingerprints are available. Similar-sounding unrelated tracks can still appear; short or silent audio may not have a fingerprint. To add fingerprints to existing eligible analyses without rerunning Demucs, use the same database and object-store settings as the worker:

```sh
uv run python -m sonaris.cli backfill-fingerprints
```

The command skips revoked tracks and analyses that already have fingerprints, reports how many were updated, and can be repeated. Originals are decoded temporarily; no extra audio is retained.

### Curator-approved local downloads

The optional **local administrator CLI** downloads only direct HTTPS URLs listed in a private, reviewed JSON array. It does not search websites, scrape a catalogue, decide whether a license applies or fetch anything when tests run. Approve a corresponding rights record with `sonaris.cli approve-rights` **before** listing an item. For each entry, the rights ID, owner, source ID, license identifier and evidence reference must exactly match the reviewed record; catalogue storage, analysis and recommendation visibility must be permitted. Training remains a separate flag. Example shape (replace every illustrative value with verified evidence and an authorized source; keep the manifest outside Git):

```json
[{
  "url": "https://approved.example/recordings/example.ogg",
  "rights_id": "approved-001",
  "owner_id": "local-curator",
  "source_id": "catalogue-001",
  "license_identifier": "verified-permission-id",
  "evidence_ref": "private review reference (do not put real evidence in Git)",
  "attribution": "Artist and recording attribution",
  "title": "Approved title",
  "artist": "Approved artist"
}]
```

Run with the local SQLite setup above; the host must be explicitly allowlisted. Include an optional lowercase 64-character `sha256` when independently known:

```sh
uv run python -m sonaris.acquisition /private/approved-downloads.json \
  --database-url "$SONARIS_DATABASE_URL" \
  --object-root "$SONARIS_LOCAL_OBJECT_ROOT" \
  --allow-host approved.example
```

This command streams a bounded file into ignored local staging, checks the decoded WAV/FLAC/OGG and reviewed rights, hashes it and calls the same catalogue registration path as `register-manifest`. It reports track IDs, source counts and actual catalogue/staging/free bytes. Default limits are 2 GiB of catalogue originals and 2 GiB minimum free; adjust with `--max-catalogue-bytes` and `--min-free-bytes` only after measuring available space. Failed or interrupted items clean staging; a subsequent run reaps staging left by a dead acquisition process. The CLI is fail-fast per batch: earlier successfully registered items stay in the catalogue and can be safely retried. No actual music source or quality benchmark is bundled.

## API and evaluation

- `POST /v1/search` searches using an already indexed `track_id`; choose `aspects` and optional `weights`/`filters`. No result-count option exists: up to **five** distinct tracks are returned.
- `POST /v1/search/jobs` accepts multipart `audio` and JSON `options`; `GET /v1/search/jobs/{id}` returns job progress, results and separate enrollment status. `DELETE /v1/search/jobs/{id}` requests cancellation while the job is eligible to cancel.
- `GET /v1/tracks`, `GET /v1/tracks/{id}/analysis`, `POST /v1/feedback`, `GET`/`DELETE /v1/profiles/{id}` support the local dashboard.
- `python -m sonaris.evaluation --help` evaluates a frozen manifest and explicitly supplied judgments/rankings; `python -m sonaris.training --help` trains the optional rhythm/drum projection from separately training-permitted, explicitly labeled triplets and reports when no eligible labels exist. No quality or training benchmark is claimed without real permitted data.

## Offline evidence and calibration

A quality report needs **real permitted recordings and independently judged matches**; generated numeric test signals only prove that the software runs. The current catalogue cannot infer stable recording-family or artist identities. Supply reviewed IDs for each approved, analyzed track in a local JSON file such as `{"track-id": {"recording_id": "recording-family-id", "artist_id": "artist-id"}}`. Keep private identity evidence and judgments outside Git. Freeze a manifest once; the CLI never overwrites an existing file:

```sh
uv run python -m sonaris.manifest_export --database-url "$SONARIS_DATABASE_URL" \
  --identities /private/identities.json --seed 42 --output /private/manifest.json
```

The manifest groups related recordings/artists into train, validation and held-out test sets. Tracks assigned to training need the separate verified `model_training` permission; search eligibility alone is insufficient. Review the resulting split counts before judging quality. Label query/candidate pairs **within one split** in JSON arrays, for example `{"query_id": "track-id", "candidate_id": "other-id", "aspect": "drums", "relevance": 1}`. Use separately collected train/validation labels for optional calibration; keep test labels untouched until the final report.

```sh
uv run python -m sonaris.calibration /private/manifest.json \
  /private/train-validation-judgments.json /private/calibration.json \
  --database-url "$SONARIS_DATABASE_URL"
uv run python -m sonaris.benchmark --database-url "$SONARIS_DATABASE_URL" \
  --manifest /private/manifest.json --judgments /private/test-judgments.json \
  --calibration /private/calibration.json --output /private/report.json
```

`benchmark` compares B0 (pooled DSP), B2 (selected whole-song aspects), and optionally B1 only if `--mix-vectors` supplies a licensed frozen encoder's vectors, model ID, version and license for **every** selected track. Without B1 inputs it reports B1 unavailable; without a validation-improving calibration artifact it keeps B2 unchanged. Calibrated scoring is an offline, opt-in comparison on the held-out test split, not an automatically deployed ranker. `--measured-latencies` may supply **observed** `queue` and `upload_analysis` second arrays; otherwise those stages are reported as not measured. Retrieval timing is measured by the benchmark itself. The benchmark's exhaustive baselines do not measure ANN shortlist recall; compare indexed and exhaustive results separately before claiming equivalent ranking quality. The optional B3 rhythm/drum trainer in `sonaris.training` remains separate and is not activated without legitimate training labels and validation evidence. No result here claims recommendation quality before a real held-out study.

## Operational inventory and release limits

After connecting to an **existing** catalogue database and its private object store, generate a report without downloading media:

```sh
uv run python -m sonaris.operations --database-url "$SONARIS_DATABASE_URL" \
  --output /private/operations-report.json
```

In SQLite mode, use the same `SONARIS_LOCAL_OBJECT_ROOT` as the API and worker. The report counts currently eligible tracks by analysis readiness and separate training permission, and lists actual object counts and stored bytes under `catalog/` and `queries/`. To split source counts, add `--source-categories /private/source-categories.json` with curator-reviewed source IDs mapped to `open_licensed` or `contributed`; otherwise the source is `unknown`. To summarize **observed** queue, upload-analysis, upload-to-result, cached or retrieval durations, add `--latencies /private/observed-latencies.json`, an object mapping stage names to arrays of measured seconds. Without it, latency is `not_measured`. This inventory is not an atomic database/S3 snapshot, a transfer-cost estimate or a quality benchmark. Output files are created exclusively; store private source labels and reports outside Git.

Before using a remote bucket: enforce private access and least-privilege credentials for only the needed object prefixes, enable server-side encryption, set a lifecycle expiry for `queries/`, review retention and transfer pricing in the chosen region, and keep credentials and rights evidence out of Git. These are operator responsibilities, **not** settings the local Compose file proves for cloud S3. Public deployment still needs authentication, abuse limits and privacy review. Measure p50/p95 and scratch/transfer usage with a separately permitted fixture before claiming release readiness.

## Check your setup

```sh
uv run pytest -q tests/test_manifest_export.py tests/test_benchmark.py tests/test_calibration.py \
  tests/test_evaluation.py tests/test_training.py tests/test_retrieval.py tests/test_api.py
uv run ruff check src tests
npm test --prefix dashboard
npm run build --prefix dashboard
```

Dashboard component tests mock API responses. To validate a real recommendation, you need permitted catalogue audio, a running API and worker, and a browser-level upload; numeric test signals only show that the code runs, not that the matches are good. See [plan.md](plan.md) for milestones and [Music_Intelligence_Engine_Specification.md](Music_Intelligence_Engine_Specification.md) for permission and behavior details.
