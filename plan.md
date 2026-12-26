# Music Intelligence Engine — implementation plan

This is the execution plan for [Music_Intelligence_Engine_Specification.md](Music_Intelligence_Engine_Specification.md). The specification defines product behavior; this file defines build order, ownership boundaries and acceptance gates. There is **no calendar deadline**. Complete a phase's gate before expanding the next one. Do not mark an unmeasured feature or model as working.

## Product contract to preserve

- **Catalogue:** verified open-licensed recordings plus eligible user-contributed recordings, with separate provenance and permissions for private storage/indexing, recommendation visibility, training, lyrics and public demo. Approved originals live in private S3; PostgreSQL + pgvector stores identity, analysis state, descriptors and whole-song vectors. No audio or stems in Git or the database.
- **Reference and enrollment:** a listener uploads one song for on-demand inference or selects an indexed catalogue track. Uploads are transient by default. An upload joins the catalogue only if the user explicitly requests it and a separately approved rights record covers storage, analysis and recommendation visibility. Possession of a recording is not proof of those rights; training needs its own verified grant. Do not fetch protected recordings from external services to fill the catalogue.
- **Result:** the listener selects one or more of the ten aspects (default all) and optional weights (default equal). Score comparable whole-song aspects and return **up to five distinct eligible catalogue tracks in descending final score order**, breaking ties by stable track ID. Fewer results are valid if fewer tracks qualify. No section selection, section-level matching or timestamps in V1.
- **Missing aspects:** distinguish a genuinely absent vocal/instrument from failed extraction. Ignore an unavailable aspect in that comparison, show used aspects and weight coverage, and exclude a candidate with no comparable aspect. If the reference has none of the selected aspects, return a clear error. Never invent a value or present similarity as a probability of enjoyment.
- **Upload lifecycle:** private short-lived staging and bounds on upload size/duration. Score against the existing catalogue before any enrollment. If eligibility is verified and enrollment requested, promote the original into `catalog/` and reuse compatible features; otherwise delete uploaded audio/text and query vectors. Always delete temporary stems/scratch, including failure/cancellation/expiry. A non-enrolled upload is never a training example.
- **Scope:** a complete, measured engine and React + TypeScript local dashboard first. Multi-reference search, natural-language search, section matching, swipe app, public deployment and streaming playback are not V1 dependencies.

## Shared engineering rules for implementation agents

1. Assign **one integration owner per phase**. It owns shared interfaces, migrations, API contracts and final integration. Delegate independent file groups only after those contracts are fixed. Never have two agents edit the same file at once.
2. Give every agent a target file set, exact input/output contract, non-goals and observable acceptance gate. Agents run only targeted checks; the integration owner runs the phase's combined checks after merging. Keep each phase runnable, not a collection of disconnected stubs.
3. Use a single registry for the ten aspects and one shared `Analyzer` pipeline for catalogue and uploaded queries. Keep upload analysis transient until a separate eligibility gate explicitly promotes it into the catalogue; do not duplicate extraction logic. Keep domain scoring independent of FastAPI, S3 and PostgreSQL.
4. Prefer small typed modules, explicit version/config objects and pure scoring functions. Name availability and errors precisely. Keep configuration in files/environment, no hidden model defaults, no catch-all success fallbacks and no framework-specific objects in domain interfaces.
5. Pin dependencies/checkpoint revisions after compatibility smoke tests. Separate extraction/embedding versions from score-calibration/ranker versions. A new extractor version must not silently overwrite old vectors or benchmark results.
6. Do not use actual protected audio in committed tests. Unit tests use nonmusical numeric inputs; integration tests can use a separately supplied, permitted fixture outside Git. Curate licensing links/records first; ingest only files available through an authorized local or connected source. Dataset download is not an implicit task for an agent.
7. Start with exact search and one canonical vector store. Introduce ANN, GPU hosting, more services or public access only when measurements justify them. Do not provision paid cloud resources without approving the actual bucket region, costs and credentials with the project owner.

### Proposed package boundaries

- `domain/`: aspect registry, track/asset identity, rights/availability states, immutable query and result types.
- `ingestion/`, `storage/`: catalogue manifest validation, approved-object registration, S3 access, database repositories, migrations and job claims.
- `audio/`, `separation/`, `features/`, `encoders/`: the reusable whole-song analyzer and model adapters.
- `retrieval/`: compatible candidate selection, aspect scores, coverage, sorting, explanations.
- `query/`: short-lived upload staging, on-demand analysis and purge; an explicit rights-gated handoff to catalogue ingestion when eligible.
- `personalization/`, `training/`, `evaluation/`: feedback, optional learned adapter and offline judgments.
- `api/`, `dashboard/`: FastAPI transport and React + TypeScript presentation only; TanStack Query manages frontend requests, cache and job polling, with no duplicate ML/scoring logic.

These are package responsibilities, not a mandate to create empty directories in advance. Add modules when code lands.

## Phase 1 — Reproducible foundation and contracts

**Build:** establish `pyproject.toml`, `uv.lock`, Python/version compatibility, Ruff, pytest and a documented local command set. Add PostgreSQL + pgvector and a local S3-compatible test service in Compose; production S3 uses the same storage interface, not a second data model. Establish Node/Vite tooling with `dashboard/package.json` and `package-lock.json`; keep generated `dashboard/dist/` and `node_modules/` out of Git. Define typed `AudioAsset`, `Track`, `RightsRecord`, `AspectState`, `AnalysisVersion`, `SearchQuery` and `SearchResult`, plus the aspect registry and error envelope. Decide active extractor configuration and version hashing. Record the S3 region/permissions/cost decision before provisioning a real bucket.

**Parallel work after contracts:** one agent owns tooling/Compose/config; another owns pure domain types and registry. Integration owner resolves shared dependencies and publishes their interfaces before either writes callers.

**Gate:** clean setup boots the database and local object-store test service; static checks and a small domain test pass; all ten aspect names/states and version contracts have one definition. No live S3 charge is required for this gate.

## Phase 2 — Rights-aware catalogue and durable jobs

**Build:** define versioned SQL migrations for `assets` (content hash and S3 key), `tracks`, separate `sources`/license registrations, `analysis_jobs`, `features`, `embeddings` and version metadata in PostgreSQL + pgvector via psycopg 3; migrate away from unversioned startup-only schema creation as schema evolves. Implement a manifest validator that defaults unknown permissions to denied and records per-item evidence/attribution, including separate flags for catalogue storage/indexing, recommendation visibility, training, lyrics and public demo. Register approved files in the private S3 `catalog/` prefix and offer a local rights-review CLI to approve contributor permissions separately before uploads; bind an approved record to the uploaded asset and uploader during Phase 6 enrollment. Implement exact-byte deduplication without merging distinct source permissions. Add CLI registration, idempotent job enqueue/claim/retry, and safe deletion of an asset only when no other registration depends on it.

**Parallel work:** one agent owns schema/repositories/migrations; another owns manifest/rights and S3 adapter/CLI. The integration owner owns the transaction joining registration, object storage and job creation. No external music download in these tasks.

**Gate:** a permitted test asset registers twice without duplicate analysis rows; two distinct source records can refer to the same bytes; unknown catalogue/training permissions remain denied independently; invalid rights/corrupt files do not enter the index; restart recovers queued work; removal cleans indexes and does not delete a shared original.

## Phase 3 — One whole-song analysis pipeline

**Build:** implement bounded S3-to-scratch transfer, file probing, hashing, decode, silence/clipping/too-short flags, model-specific sample rates/channels and deterministic preprocessing. Define `Analyzer.analyze(asset, version)` to return per-aspect results without assuming it is a catalogue track. Implement baseline mix features for rhythm, production, harmony proxies and overall representation; internal encoder windows may be pooled but are never exposed as matched sections. Persist catalogue features/vectors and remove temporary decoded media in `finally`/job cleanup paths.

**Parallel work:** one agent owns decode/scratch/quality and analyzer orchestration; another owns pure mix-DSP extractors and the first encoder wrapper after the shared analyzer input/output contract is published.

**Gate:** a verified catalogue fixture yields finite versioned whole-song vectors, deterministic repeat extraction and useful quality states. Silence, short/corrupt inputs and worker interruption produce structured failures or unavailable states; no decoded audio remains in persistent storage.

## Phase 4 — Stem and remaining aspect coverage

**Build:** add a replaceable separator with temporary stems, artifact/absence checks and CPU fallback; implement drums, bass and vocals without claiming exact isolated instruments. Add melody, structure and authorized-lyrics representations, plus the remaining aspect-specific baselines and normalized comparable vectors. Keep instrumental/lyric-less tracks eligible on other aspects. Make extractor/version changes create new feature records; training scalers fit only on training data.

**Parallel work:** one agent owns separation and drums/bass/vocals; one owns melody/structure/tonality; one owns authorized lyric handling. Integration owner owns the aspect registry and shared vector persistence, and checks that all three slices use the same analyzer contract.

**Gate:** every aspect is either computable or explicitly unavailable with a reason; no nonfinite or incompatible vector is indexed. Estimated silent stems and missing lyrics do not fabricate scores. A small batch completes without retaining stems, and each model/checkpoint license and version is recorded.

## Phase 5 — Exact retrieval, scoring and top-five ranking

**Build:** use indexed catalogue whole-song vectors and an indexed reference track for exhaustive eligible-track scoring via `POST /v1/search`. Implement aspect weights, comparable-set weighted mean, displayed coverage, metadata filters, duplicate/self exclusion, deterministic ties and fixed top-five truncation. Normalize/align component score scales with documented baselines; cosine is not a probability. Default ranking is pure similarity in descending order. Keep optional diversity/personalization disabled unless requested and disclose any final-score adjustment. Produce explanations only from measured descriptors or label them embedding-level.

**Parallel work:** one agent owns pure score/coverage/filter/sort functions; another owns repository-backed candidate retrieval and version checks. Integration owner owns the indexed-reference request-to-result contract and publishes a reusable scorer interface for Phase 6 uploads.

**Gate:** drum-only and vocal-only controls change ranking on a controlled fixture; equal-weight all-aspect scoring uses only comparable aspects and reports coverage; no comparable aspect excludes a result. Zero/fewer-than-five eligible songs, missing reference aspects, exact duplicates, incompatible versions and score ties have deterministic outcomes. An approximate index is not needed for this gate.

## Phase 6 — Uploaded-reference inference and eligible enrollment

**Build:** implement local-only `POST /v1/search/jobs` with a bounded multipart audio upload, JSON options and optional separately authorized lyric text. Include an optional, off-by-default enrollment request referencing a pre-approved rights record; a declaration alone cannot approve storage or training rights. The Phase 2 local rights-review CLI can approve contributor permissions separately before an upload; bind that record to the submitted asset and uploader on enrollment. Stage media under private short-lived `queries/` S3 if API and worker do not share scratch. Add `query_jobs`, durable claims, progress/error and enrollment states, and `GET /v1/search/jobs/{id}`. Run the exact Phase 3–4 analyzer, pass compatible vectors to the Phase 5 scorer and return up to five ranked results. Only then may an eligible opted-in upload be promoted to `catalog/`, registered under its distinct source record and indexed with the already computed compatible features; never include it in its own result. Model-training eligibility is a separate flag. Without approved enrollment, purge audio/text/vectors; always remove stems/scratch. A sweeper and S3 lifecycle rule cover crashes and abandoned jobs. Make S3 promotion and database registration recoverable so a failed half-step cannot leave an orphan or searchable unapproved asset.

**Parallel work:** one agent owns upload validation/API DTOs and rights-record references; another owns staging/job lifecycle/cleanup; a third owns promotion using the Phase 2 catalogue registration interface. Integration owner connects Phase 5 ranking before promotion and owns privacy/idempotence assertions.

**Gate:** a song absent from the catalogue yields compatible whole-song vectors and up to five ranked results. Without approved rights it is a one-off query and is purged; with verified opt-in it is indexed after ranking, with no second stem run and no automatic training permission. Bad/oversized/short uploads fail clearly. Success, worker exception, interruption, expiry and retry leave no unstored user audio/stems, orphan catalogue objects or unapproved index rows. Job status never exposes private S3 keys or paths.

## Phase 7 — API, dashboard and local feedback

**Build:** finish catalogue/job/search/feedback endpoints with Pydantic schemas, OpenAPI and structured errors. Replace the plain-JS dashboard with React + TypeScript + Vite; reuse its accessible layout/CSS and consume typed FastAPI responses through TanStack Query for catalogue caching, upload-job polling and feedback invalidation. Use a Vite dev proxy to loopback FastAPI and serve only the compiled `dashboard/dist/` under `/` from FastAPI after API routes. Implement reference upload/progress, aspect controls, optional approved enrollment/status, fixed top-five result cards, catalogue explorer and local feedback/profile. Expose evaluation reports only when measured results and an endpoint exist. Query IDs may retain bounded non-audio diagnostics, not unenrolled raw uploads or reusable query vectors. Do not imply playback rights where none exist.

**Parallel work:** one agent owns remaining API routes/schemas; one owns the React dashboard package/components/tests; one owns feedback/profile store. Integration owner publishes API models first, manages the shared lockfiles, and drives the built UI workflow in a browser after integration.

**Gate:** `npm ci --prefix dashboard`, `npm run build --prefix dashboard`, Vitest/React Testing Library and Python checks pass. The built React UI loads from FastAPI at `/`; a browser can register an approved fixture, upload a reference, poll analysis and display up to five ranked results with correct empty/fewer-than-five status. Controls affect real requests; progress, enrollment denied/failure, expired job and missing-aspect states are visible. Feedback persists after restart and reset removes it without changing another profile. No generated UI bundle is committed.

## Phase 8 — Evidence, calibration and optional training

**Build:** freeze a permission-aware catalogue/split manifest and held-out whole-song relevance judgments. Evaluate B0 (explicit DSP), B1 (frozen mix encoder) and B2 (aspect-specific weighted retrieval) on the same eligible candidate set. Include contributed tracks only when the corresponding training permission is verified; merely being searchable does not enroll them in training. Report counts, missing-aspect coverage, top-five quality/failures and separate upload-analysis, queue and retrieval latency. Calibrate cross-aspect scores only on training/validation judgments, never the held-out report set. If there are enough legitimate labels, train B3, a small rhythm/drum adapter using training-eligible catalogue examples; compare it with B0–B2 and ship the best supported ranker. Otherwise record why training is deferred.

**Parallel work:** one agent owns evaluation manifests/metrics; one owns training/adapters/checkpoints after the frozen split and vector contract is set. Integration owner owns baseline comparison and active-version selection.

**Gate:** reproduce a report from fixed configs/seeds and permitted data, without artist/recording leakage. Show honest per-aspect sample counts and failure cases; do not infer broad quality from a tiny set. Only separately training-permitted catalogue tracks, including eligible contributions, enter training; transient uploads do not. If B3 underperforms, B2 remains active.

**Current implementation status:** the manifest exporter, baseline benchmark and validation-gated calibration are implemented. The Phase 8 evidence gate still requires a permitted corpus, curator-reviewed recording/artist identities, independent judgments and (for B1) a licensed frozen mix encoder; none are bundled or claimed as measured quality. B3 remains inactive without separately eligible labels and a supported validation comparison.

## Phase 9 — Reliability, storage cost and portfolio handoff

**Build:** exercise migrations from empty, concurrent job claims, idempotence, contribution promotion/rollback, deletion dependencies, S3 outage and cleanup after process death. Benchmark S3 storage/transfer, peak scratch, separator throughput and cached versus upload-to-result p50/p95. Review S3 least privilege, encryption, lifecycle expiry, secret handling, limits and retention. Document reproducible setup, counts split by open-licensed versus contributed assets and by searchable versus training-eligible permissions, model/checkpoint cards, measured results and screenshots; keep restricted media and credentials out of the repository.

**Parallel work:** one agent owns reliability/security cases; another owns measurement and project documentation using only observed results. Integration owner runs the final clean-checkout workflow and resolves any cross-package failures.

**Gate:** a fresh checkout with documented local services and a separately permitted fixture runs `uv sync --group dev` plus `npm ci --prefix dashboard` and builds the frontend before serving it. Every deletion/expiry case has a test; unenrolled query uploads are removed and enrolled originals remain only with verified permissions. Measured cost and latency conditions are reported, and the README makes no unsupported quality or public-readiness claim.

**Current implementation status:** additional lifecycle/concurrency/outage tests and retryable expired-upload cleanup are implemented. An offline operations inventory reports current eligible/training/analysis/source counts and actual private object bytes; optional caller-observed latency samples are summarized without invented measurements. The release gate is **open**: Phase 8 still needs permitted media and human judgments; live PostgreSQL/S3 outage behavior, migration evolution, cloud policy/encryption/lifecycle, fresh-checkout fixture workflow, transfer/cost/scratch measurements and representative p50/p95 have not been independently verified. Do not claim production or quality readiness from synthetic tests.

## Phase integration checklist

At every gate the integration owner records: changed contracts and migrations; targeted unit/integration checks and results; actual counts by aspect and rights source; known failures and next-phase prerequisites. Do not run a broad suite while independent agent edits are still landing. Before moving on, run the smallest checks covering the changed behavior and its callers, then verify the phase's end-to-end acceptance path. Keep one source of truth for docs and APIs; if a decision changes the product contract, update the specification and this plan together.
