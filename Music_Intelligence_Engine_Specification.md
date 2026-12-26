# Music Intelligence Engine

**Product and Engineering Specification · v1.0**  
**Owner:** Devyang Sharma  
**Date:** 24 December 2026  
**Project type:** Noncommercial, solo ML engineering portfolio project  
**Delivery target:** Milestone-based; no deadline unless one is set later  
**Status:** Local dashboard and search engine implemented; local-first acquisition CLI implemented, real dataset/evidence pending

> Build a music discovery engine that understands *why* a listener enjoys a song and finds music with the same specific characteristics, even across unrelated genres and artists.

This is a living specification. It describes the target design, V1 scope, implementation contracts, acceptance gates and deferred work. Proposed settings, benchmarks and dataset sizes are starting points, not measured results. Revisit decisions when actual experiments expose a better trade-off.

---

## 1. Executive summary

The project pre-analyzes a private local catalogue of verified open-licensed music and eligible user-contributed recordings; private S3 remains an optional later storage adapter. A listener uploads a song they like as a query; the engine analyzes that whole song on demand and returns the five highest-scoring distinct catalogue tracks ranked by selected aspects: drums, rhythm, bass, vocals, melody, harmony, production, lyrics, structure, overall sonic character or a combination. An upload may also become a catalogue asset if the uploader explicitly requests enrollment and its storage, analysis and display permissions are verified; model training requires separate verified permission. Otherwise query media remains temporary and is deleted. Results show measured evidence, the score and which aspects were comparable.

The technical focus is music information retrieval (MIR), audio signal processing, representation learning, conditional metric learning, recommender systems and scalable backend design. This is **not a business, startup, research-paper or music-streaming project**. It is intended to be a polished, reproducible and substantial engineering portfolio project with production-quality practices. No commercialization, paid features, enterprise integration, investor material or publication plan is in scope.

The product ultimately has two layers:

1. **Music Intelligence Engine** — ingestion, analysis, model training, embeddings, search, recommendation, feedback and API. Build this first.
2. **Music Discovery App** — a future mobile-oriented swipe/reels experience backed by the same engine. The user can discover songs rapidly without learning music theory. Build only after the engine works reliably.

A minimal interactive dashboard will be built in V1 as a diagnostic and demonstration interface, not the final consumer app.

## 2. Product problem and success criteria

### 2.1 What problem are we solving?

Broad genre-based or listening-history-based recommendations may fail when someone likes only a specific part of a song. An unrelated song might have an almost identical rhythmic feel, while a song from the same artist might have nothing of the characteristic the listener wants. Modern discovery tools do use audio features, models and personalization; our value is the ability to control **which aspects** of music drive retrieval, rather than claiming that existing systems do not analyze audio.

The problem is therefore conditional similarity: two tracks can be highly similar for one purpose and dissimilar for another. The engine should represent this directly.

### 2.2 User stories

- As a listener, I can upload a song I like, select overall sound or individual aspects and retrieve the highest-scoring whole songs from the catalogue.
- As a listener, I can emphasize drums and bass while ignoring lyrics or vocals.
- As a listener, I see up to five distinct catalogue songs in descending score order, with unavailable aspects disclosed; fewer are returned if fewer qualify.
- As a contributor, I can request that my uploaded recording be added to the catalogue when the necessary rights are verified; merely possessing a file does not grant storage, recommendation or training rights.
- As a listener, I can optionally search descriptions such as “warm bass, sparse percussion and intimate vocals.”
- As a listener, I can select more/less of a specific property and immediately refine the ranking.
- As a listener, I can mark a recommendation as liked, disliked, irrelevant or a good match for a particular attribute; my own preference profile should adapt.
- As a developer, I can inspect the features, embeddings, candidate scores, model version, provenance and failure reason for any analyzed track.
- As a developer, I can add a new authorized source or replace an encoder without rewriting the entire engine.

### 2.3 Product principles

- **Attribute-specific:** separate similarity from generic genre matching.
- **Whole-song first:** internal model windows may inform whole-track features; V1 does not match or return sections.
- **Controllable:** explicit weights override learned taste when the user chooses them.
- **Honest:** confidence, missing features and ranking scores are distinct. Do not invent explanations or report cosine similarity as a probability of enjoyment.
- **Discoverable:** related but unfamiliar songs should be easy to find; avoid repetitive same-artist results by default where enough candidates exist.
- **Modular:** data source, separations, encoders, indexes and rankers are replaceable.
- **Reproducible:** each feature and model release has lineage, configuration, version and evaluation results.
- **Rights-aware:** noncommercial intent does not automatically grant permission to obtain, process, train on, redistribute or publicly demonstrate recordings or lyrics.

## 3. Scope, deliverables and boundaries

### V1 must have

- Rights-verified catalogue of open-licensed and eligible user-contributed recordings with per-recording provenance/permissions; private local originals, optional authorized lyrics and batch ingestion from approved files. Approved-source downloads require the local-only curator-reviewed CLI; no source discovery or real recording corpus is bundled.
- Reliable catalogue preprocessing and whole-song analysis; extraction jobs are cached and restartable. Keep decoded audio and estimated stems temporary rather than storing another permanent media collection.
- Independent representation of all ten musical dimensions specified in §5. Baselines may be heuristic, pretrained or learned. A dimension can be unavailable per track, but the system must support it and explicitly report missing or low-confidence analysis.
- Full-mix and estimated instrument-stem representations.
- User-uploaded reference song: bounded upload, short-lived private staging and on-demand whole-song inference with the same active extractor versions. If explicit catalogue enrollment is requested and rights are verified, retain the original in the private catalogue and reuse its compatible analysis; otherwise purge query media. Delete temporary stems either way. A catalogue contribution is trainable only if separately permitted.
- Whole-song aspect-weighted search, metadata filters, up to five distinct results in descending similarity score, and explainable result cards. If analysis takes time, return a job ID and progress instead of claiming instant results.
- Basic local user feedback and taste profile.
- At least one trainable specialized component (initially a rhythmic similarity adapter), compared against an untrained baseline. Train only when suitable authorized labels are available; an honest unsuccessful or deferred training result is preferable to fabricated quality.
- REST API, local dashboard, automated tests, evaluation harness, README and reproducible setup.

### V1 stretch goals (do not jeopardize the core)

Natural-language search via audio/text retrieval, richer melodic transcription, conversational query refinement, approximate-nearest-neighbor indexes at scale, multiple reference songs in one query, 1,000–5,000 indexed tracks.

### Deferred

Section/interval matching, final swipe/reels UI, mobile clients, authenticated public service, collaborative filtering across users, large mainstream catalogue, automated playlist export, social features, music-generation functionality, streaming audio hosting, commercial deployment and monetization. No academic research publication deliverable.

### Definition of done

A fresh checkout can start the local database and API, register verified open-licensed fixtures in private local storage, run catalogue analyses, upload a reference song, track its on-demand analysis job, search whole tracks with different attributes, return the top five by score, persist feedback and show results in the dashboard. An upload without verified enrollment rights is deleted after processing, including failed or expired jobs; an eligible opted-in recording becomes a private catalogue asset with separate training permission. A documented benchmark shows retrieval behavior, failures, upload-to-result latency and model comparison only after real permitted data and judgments are available. Rights and model licenses are recorded. The demo does not need perfect results or every song in existence; it must not claim production readiness or state-of-the-art quality without evidence.

## 4. Architecture overview

```mermaid
flowchart TD
  A[Verified open-licensed and eligible contributed recordings + manifest] --> B[Private local catalogue originals]
  B --> C[Batch worker: one track at a time]
  C --> D[Decode, mix DSP, optional stem estimates]
  D --> E[Whole-song aspect features + encoder vectors]
  E --> F[SQLite catalogue for local pilot]
  E --> G[Remove temporary decoded audio and stems]
  H[User uploads a liked song + aspects] --> I[Short-lived private query staging]
  I --> J[On-demand worker: same active extractors]
  J --> K[Whole-song query vectors]
  J --> L[Remove temporary stems]
  F --> M[Comparable catalogue vectors]
  K --> M
  M --> N[Exact scores, optional filters, top five]
  N --> T{Opt-in + verified catalogue rights?}
  T -->|yes, after scoring| B
  T -->|no| U[Delete staged query audio]
  N --> O[Result cards + per-aspect coverage]
  O --> P[Dashboard via FastAPI]
  F --> Q[Evaluation + versioned training]
  Q --> F
```

### 4.1 Offline analysis versus online retrieval

**Catalogue preparation:** verify per-asset license/provenance, register originals in private local storage, decode one track at a time, extract and pool whole-song features, optionally separate stems, index vectors and delete temporary audio/stems. Analyze again only for a changed extraction version; batch GPU work if necessary. The local downloader consumes curator-approved direct URLs only and uses the same registration path.

**Query time:** accept a bounded uploaded reference file and aspect selection; stage it privately, run the same active whole-song extractors on this one reference, compare with pre-indexed catalogue vectors, score and return up to five results. Score against the existing eligible catalogue before any enrollment so the query cannot recommend itself. If the uploader requested catalogue enrollment and the corresponding recording rights are verified, register/copy the original into the private catalogue, deduplicate by asset hash while retaining the separate source/rights record, and persist compatible features; training requires its own permission flag. Without that gate, delete staged media and query vectors. Remove scratch/stems on every path; expire abandoned jobs and unapproved uploads with cleanup and orphan reconciliation (plus a lifecycle rule if S3 is later adopted). Do not repeat full-catalogue analysis per query.

### 4.2 Boundaries and service layout

Start as a modular Python application with a FastAPI process, a separate analysis worker/CLI, a private local object root and SQLite. Store verified open-licensed and eligible contributed originals under `catalog/`; stage query uploads under a separate short-lived `queries/` prefix shared by the API and worker. A verified, opted-in upload can be promoted from staging into the catalogue after the query is scored; all other uploads expire. Use bounded local scratch for decoding/separation; never persist full decoded audio or stems as a second catalogue. Store catalogue metadata/embeddings and job state in SQLite and versioned checkpoints privately. PostgreSQL + pgvector and private S3 are optional compatible adapters for future scale, not required for the local pilot. The worker consumes durable job records or explicitly runs a batch; no need for Kafka, Kubernetes, Celery or microservices in V1. Limit local filesystem access and configure cleanup/expiry for staged uploads.

The domain interfaces must not depend on a particular external music service. A future dashboard or mobile client should require no change to extraction models. Keep raw stems off the public API; derived features and analysis status are generally sufficient.

### 4.3 Data lifecycle

Catalogue: `registered -> validated -> queued -> processing -> partial/ready/failed -> indexed -> deleted/retired`. Query: `uploaded -> staged -> analyzing -> ranked/failed -> purged` unless `ranked -> verified_enrollment -> catalogued -> staged_copy_purged`.

Catalogue tracks can be partially analyzed. Store per-attribute states `ready`, `missing_input`, `low_confidence`, `failed`, `not_run`, `not_permitted`; do not block usable rhythm matching merely because lyrics are absent. Avoid indexing an empty or nonfinite vector. Duplicate ingestion of identical bytes with the same analysis configuration is idempotent, but separate source/license registrations must remain distinct. An extractor version change creates new feature records, never silently overwrites a benchmark. Query vectors and uploaded audio are transient unless verified catalogue enrollment is explicitly requested; catalogue permission does not imply model-training, lyric or public-demo permission.

## 5. Musical attribute taxonomy and feature design

These are independent *matching objectives*, not a list of superficial tags. Some aspects overlap: groove and drum patterns both concern timing, while drum timbre and production share spectral cues. Track correlations and avoid accidentally double-counting them unless the listener explicitly weights both.

| Dimension | Meaning / target | V1 implementation | Key caveat |
|---|---|---|---|
| `rhythm` | Pulse, groove, rhythmic density and timing | Beat/onset tracking, tempogram, beat-normalized percussive onset features, syncopation proxy, periodicity and local tempo statistics | BPM alone is not rhythmic similarity. Beat-tracker half/double-tempo errors need handling. |
| `drums` | Drum pattern and sound | Estimated drum stem; onset sequence, beat-relative histogram, band energies and percussive embedding; optional pretrained drum transcription if reliable | Separate timing from drum timbre where possible; separation artifacts and absent drums reduce confidence. |
| `bass` | Bass sound, rhythmic placement and tonal movement | Estimated bass stem; energy/onsets, pitch/chroma where confident, rhythmic and spectral descriptors | Do not claim exact bass notes for noisy/polyphonic sections. |
| `melody` | Tonal contour and repeating motifs | Predominant pitch contour where confidence allows; pitch-interval features, chroma-based proxy, audio embedding | Exact melody transcription is not a V1 guarantee. Chroma is a pitch-class summary, not a melody sequence. |
| `harmony` | Tonal organization and harmonic movement | Chroma, estimated key/mode, transition statistics and optional chord estimates | Chord labels may be unavailable or ambiguous. |
| `vocals` | Vocal sound, phrasing and delivery | Estimated vocal stem; voice presence, F0 contour statistics where valid, spectral features and vocal representation | Similar vocal sound does not prove singer identity or lyrical meaning. Instrumentals have unavailable vocal scores. |
| `lyrics` | Semantic subject, emotion and storytelling | Authorized lyrics; multilingual sentence embeddings and optional theme labels; chunk and pool long text | Text meaning ≠ delivery. Missing lyrics stay missing; do not replace them with invented words or music captions. |
| `production` | Sonic texture, mix characteristics, energy and dynamics | MFCC/spectral descriptors, loudness proxy, dynamics statistics, harmonic/percussive ratio and instrumentation descriptors | These measure perceptual proxies, not specific studio equipment or exact mixing technique. |
| `structure` | Arrangement and evolution over time | Whole-song energy/chroma self-similarity, novelty statistics and repetition summaries | Labels like verse/chorus are optional heuristics, not guaranteed semantic annotations; no section matching in V1. |
| `overall` | Broad sonic similarity | Pooled pretrained music/audio embeddings from mixed audio | Broad similarity can be dominated by genre or timbre; benchmark and keep separate from the aspect-specific spaces. |

### 5.1 Explicit descriptors vs learned representations

Use both. Explicit descriptors are inspectable and useful as a baseline, for explanations, and for features such as tempo and energy. Learned embeddings capture combinations difficult to hand engineer. Maintain a normalized deterministic descriptor vector and an encoder vector where useful; compare their performance rather than concatenating blindly.

For each catalogue aspect persist: whole-song feature vector, feature names where applicable, optional human-readable descriptors, input provenance, model/preprocessor version, availability state, quality indicators and creation timestamp. The query uses the same transformations but its vectors remain temporary. Train scalers on the training subset only; do not leak held-out examples into preprocessing. Standardize continuous features and L2-normalize cosine embedding vectors. Retain unscaled interpretable values separately.

### 5.2 Rhythm specialization (first custom ML focus)

Rhythm and drums warrant extra attention because a tempo average loses the pattern. Construct beat-aligned onset features from eligible original recordings or estimated drum stems:

1. Track pulse and confidence; compare plausible half/double tempo hypotheses when ambiguous.
2. Extract onset-strength and spectral-band onset features; distinguish low/mid/high percussion proxies rather than claiming instrument-level transcription without validation.
3. Map events to beat-relative coordinates; retain both quantized positions and microtiming offsets when sufficiently reliable.
4. Calculate density, periodicity, off-beat emphasis, swing/syncopation proxies and repeated-pattern statistics.
5. Form fixed-length embeddings using hand-crafted features and an optional trainable projection over stem/audio encoder features.
6. Compare groove representations independently of absolute BPM; BPM can remain a soft or hard user filter.

This design supports tempo-relative matching without discarding the difference between slow and fast music. No reconstruction or generation of music is required.

## 6. Data strategy and rights controls

### 6.1 Initial catalogue

The persistent catalogue contains verified open-licensed recordings from approved local or connected sources and user-contributed recordings eligible for catalogue storage and analysis. Record permissions per item and purpose: private storage/indexing, recommendation visibility, model training, lyric analysis and any public demonstration are separate. Possessing or uploading a song does not itself establish those rights. Query inference is available without catalogue enrollment; only an explicit opt-in backed by verified rights promotes its original and compatible features into the private local catalogue. Without those permissions, purge the upload after its result. Do not use unauthorized scraped commercial catalogues, extract audio from streaming services, bypass DRM or assume a downloadable archive grants training rights. Noncommercial intent does not override provider terms or copyright restrictions.

| Source | Candidate purpose | Constraint / decision |
|---|---|---|
| Wikimedia Commons | Candidate freely licensed recordings | Check each file's license and recording/composition provenance, and preserve attribution where required. |
| Opted-in user contributions | Incrementally grow the private catalogue | Enroll only after verifying authority for storage, analysis and recommendation visibility; training and public demo require separate grants. Unverified uploads remain one-off queries and are purged. |
| Free Music Archive (FMA) | General music metadata and candidate collection | Individual records can have different licenses; verify source and applicable permissions. The FMA-specific license is not equivalent to a blanket CC grant. |
| MTG-Jamendo | Candidate audio-tagging benchmark / metadata | Dataset explicitly limited to noncommercial research and academic use; check that a noncommercial portfolio use is permitted or obtain permission. Do not assume public deployment or redistribution is covered. |
| Groove MIDI Dataset | Rhythm labels/features; reference for supervised rhythm tasks | CC BY 4.0 per documentation. Respect attribution; use existing authorized data only, without rendering or generating new music. |
| MUSDB18 | Separation evaluation only, if eligible | Academic-use conditions; obtain required access and permission. Not a default public demo dataset. |
| Song Describer | Caption/audio alignment benchmark, if permitted | Captions are descriptions, not lyrics. Check dataset terms and per-item licenses. |
| Internet Archive | Candidate catalogue of recordings with verified rights | Item-by-item evidence of license and rights. No bulk assumption based on availability; many items are noncommercial or otherwise restricted. |
| MusicBrainz | Track identity metadata | CC0 core records; supplementary data has other terms. It is metadata, not permission to use a recording. |

Anna's Archive's reported scraped Spotify corpus is excluded. Spotify integration is excluded from V1. Do not download protected music from unauthorized external sources. If desired tracks are unavailable with suitable rights, accept their absence instead of substituting an illicit source. Public hosting of audio and lyrics is also out of scope.

### 6.2 Scale targets

- **Smoke fixture:** 20–50 diverse authorized tracks with known metadata; include instrumental, vocal, missing lyrics, unusual meter/tempo, degraded audio and duplicate cases where permitted. Existing silence is respected; a silent source is flagged, not filled.
- **Minimum functional corpus:** 100–300 tracks with enough variation to validate candidate search and query controls.
- **Working target:** about 1,000 tracks once processing time and permissions are established.
- **Stretch:** 5,000 tracks within the time/compute budget; catalogue size is secondary to correct functionality and credible evaluation.

Never count tracks in a source's advertised catalogue as tracks actually indexed. Report actual counts by attribute and provenance.

### 6.3 Manifest (required before processing)

Suggested CSV or JSONL schema; extend as needed:

```json
{
  "source_id": "open-recording-001",
  "source_name": "verified_open_license",
  "source_url": "https://example.org/recordings/track-001",
  "asset_key": "catalog/open-recording-001.flac",
  "recording_id": "optional-recording-id",
  "title": "Example track",
  "artist": "Example artist",
  "license_identifier": "CC-BY-4.0",
  "license_evidence": "source page and license snapshot reference",
  "permissions": {
    "catalogue_analysis": true,
    "model_training": true,
    "public_derived_demo": false,
    "audio_redistribution": false,
    "lyrics_analysis": false
  },
  "lyrics_key": null,
  "sha256": "computed-during-ingestion"
}
```

Permission flags are **verified records**, not a legal determination made by the code; default unknown to denied. The open-licensed example above is for initial catalogue assets; contributed uploads need a distinct rights record that explicitly covers private storage, analysis and recommendation visibility before promotion. Training, lyrics and public demonstration remain independent flags. Keep recording and composition rights separate from text/lyrics rights where applicable. A source URL is provenance, not an instruction to fetch protected music. Track source/license registrations separately from content hashes so duplicates do not erase distinct permissions or metadata. Do not include private permission records, raw audio, isolated stems, lyrics or unrestricted data copies in Git. Check rights for released embeddings/checkpoints and the public dashboard. Deletion removes a corresponding private original only when no other registration depends on it, plus derived records, indexes and tied feedback; assess affected trained models before publication. Unenrolled query uploads are deleted independently of catalogue records.

### 6.4 Lyrics availability

Use authorized lyric text associated with verified catalogue assets, or transcription only where permitted. Transcription confidence is especially important for sung vocals and multilingual songs. Store catalogue text privately, language and chunk embeddings; preserve separate statuses for instrumental songs, missing text, unsupported languages and disallowed analysis. For uploaded references, do not infer lyrics from audio by default: optionally accept separately supplied authorized lyric text for this one query and purge it with the upload. Never hallucinate lyrics. Audio captions may support text-to-audio retrieval but are not semantic lyric analysis.

## 7. Audio ingestion and extraction pipeline

### 7.1 File and track registration

1. Validate each catalogue manifest entry, recorded license and permitted operation before accepting its approved private local object. Probe currently supported WAV, FLAC and OGG; reject corrupt, unreadable and excessively large inputs with structured errors. MP3/MP4 are unsupported until the decoder contract changes.
2. Hash bytes for immutable asset identity; keep each source/license registration and metadata separate even when bytes match. Record duration, sample rate, channels and format.
3. Read one private object into bounded temporary scratch and decode to float PCM without changing the stored original. Use model-specific sample rates/channels, preserve stereo for production descriptors when useful and flag silence/clipping/too-short inputs.
4. Run mix-level DSP and optional estimated source separation; compute whole-song per-stem features. Internal encoder windows are pooled into whole-track vectors, not indexed or returned as matched sections.
5. Analyze optional authorized text. Persist catalogue features with quality/status/version metadata and index finite compatible vectors.
6. Finalize analysis record, count coverage and elapsed time, expose job status, and remove temporary audio/stems on completion or failure.

### 7.2 Whole-song analysis

Encoders may internally use overlapping windows subject to their context limits, but V1 stores and compares only whole-song aspect representations. Start with duration-aware pooling and retain summary statistics such as variance/repetition where they improve whole-song rhythm or structure. No user-selected intervals, candidate section indexing, section timestamps or section-level scores are exposed.

Apply the identical preprocessing, internal windowing, pooling and extractor versions to catalogue tracks and uploaded queries. Do not pad missing musical content; for short inputs, mark unsupported or use documented nonmusical numerical padding only if the encoder requires it and exclude padding from pooling. Reject comparisons across incompatible extractor/model versions unless an explicitly validated mapping exists.

### 7.3 Source separation and models

Demucs/equivalent is a candidate stem separator; outputs are *estimates*, not exact stems. Evaluate artifacts and silent stems. Do not infer drums from full-mix attacks: piano attacks can look percussive, so drum matching requires a measured drum stem and remains unavailable without a configured separator. Bass may retain an explicitly labeled mix proxy; vocals require a stem. Do not expose, retain or play extracted stems from uploaded references, including enrolled originals. Analyze only rights-verified catalogue assets or user-provided audio for the requested query inference; enrollment is separately gated. Capture device, model/checkpoint ID, inference configuration, duration and errors. Separate model wrappers from feature extractors so a different separator/encoder can be swapped in.

## 8. ML implementation strategy

### 8.1 Candidate model and library choices

| Component | Candidate | Reason / guardrail |
|---|---|---|
| Audio processing | Librosa, NumPy, SciPy, soundfile; FFmpeg where required | Interpretable DSP and dependable local decoding. Audit dependencies and install compatibility. |
| Source separation | Demucs v4 or compatible alternative | Estimated drum, bass, vocal and other stems. Check code and checkpoint license. |
| General music understanding | MERT or suitable alternative | Self-supervised music representation. MERT-v1-95M model card declares CC BY-NC 4.0; inspect permitted portfolio use and checkpoint distribution conditions. |
| Audio-text retrieval | CLAP (music-suitable checkpoint) | Cross-modal text/audio embedding; optional V1 stretch. Check exact checkpoint and training terms. |
| Lyrics | Sentence Transformers multilingual encoder | Semantic text matching; verify model license/language coverage. |
| Runtime | PyTorch | Shared training and inference framework; CPU fallback and MPS/GPU where supported. |

Pin actual versions and checkpoints only after a smoke test on the MacBook Air M4 or chosen GPU environment. Treat code licenses, weights licenses and input-data licenses as separate. Use a compatible Python version (3.11 is a reasonable candidate, not a compatibility guarantee). Avoid a giant foundation-model training run during V1.

### 8.2 Baselines and specialized models

Establish three testable baselines before trying to improve them:

- **B0:** standardized explicit DSP descriptors and cosine or Euclidean distance appropriate to the feature vector.
- **B1:** frozen full-mix pretrained model embedding; cosine similarity. One global representation.
- **B2:** separate whole-song stem/aspect encodings and explicit features with user-selected weights. This is the first full product baseline.

**B3:** train one specialized conditional metric adapter on permitted data, initially rhythm/drums. Start with a small MLP projection (e.g., candidate input dimension -> 256 hidden -> 128 output, dropout/relu, L2 normalization); encoder frozen. Use feature vectors and legitimate human labels or weak supervision. Choose architecture based on actual feature shape and validation. Record training config, checkpoint hash and training corpus/split identity.

For aspect `k`, create train/validation/test triplets `(anchor, positive, negative)` only from catalogue recordings separately permitted for training, including contributed recordings only when their training permission is verified. Positives must be rhythmically similar by an authorized label or explicit judgment; negatives should include hard negatives (same genre or similar BPM but genuinely different groove) as well as random negatives. Do not assume “different song” means negative or “same genre” means positive. No recording or its duplicates may straddle train and test; non-enrolled query uploads never become training examples. Keep weak labels distinct from human labels.

Triplet loss: `L = max(0, d(a,p) - d(a,n) + margin)`, with cosine distance on normalized vectors or a documented alternative. Test margins and optimization parameters on validation only. Contrastive or multiclass auxiliary objectives can follow once labels are sufficient. Use early stopping; compare performance and failure slices against B0–B2. No claim of independent ground-truth human perception from auto-generated labels.

A simple custom learned scorer from small labeled pairs or triplets is preferable to overfitting an elaborate network. If training labels are insufficient, build the trainer, verify it on appropriately labeled fixtures and ship B2 as the V1 ranker. Report training as deferred/not superior rather than selecting a worse model for appearance.

### 8.3 Training data and splits

Create a frozen, versioned dataset manifest and split by artist/recording family, not by random tracks with shared recordings. Keep all derived features/stems of one recording in the same split. Prevent covers/remasters or exact duplicate hashes crossing splits where identifiable. Keep a validation split for thresholds/hyperparameters and held-out human judgments for reporting. Log random seeds, device, time, dependency versions and data rights.

Practical goal: build at least 30 independently reviewed held-out query/triplet judgments across relevant aspects and more if time allows. Training-label count depends on the authorized source and should be recorded. A few hundred diverse weak/explicit triplets can support an adapter smoke experiment; not evidence of broad generalization. Test rhythm-only and overall separately; do not tune on held-out judgments.

### 8.4 Avoid unnecessary complexity

No LLM is required for core inference, and no generative music system is required. A text model may parse a search request into structured weights/constraints or verbalize measured evidence, but it must not hallucinate attributes, lyrics or unsupported facts. Start with deterministic explanation templates and explicit controls. Use pretrained encoders as instruments; original engineering contributions are the multi-aspect pipeline, on-demand reference inference, representation design, custom metric learning, feedback-aware ranking and measured performance.

## 9. Retrieval and recommendation design

### 9.1 Search contracts

V1 takes exactly one whole-song reference: a user upload, or an already indexed catalogue track. The user selects one or more aspects (default: all), optional nonnegative weights (default: equal) and metadata filters. Return the top five distinct eligible catalogue songs ordered by descending final similarity score with a stable track-ID tie-break; return fewer if the corpus lacks eligible matches. An uploaded reference joins the catalogue only after the current result has been scored and only with explicit enrollment and verified rights; model training requires separate permission. A personalized profile may influence ranking only if explicitly enabled; multi-reference composition and free-text search are later capabilities.

Normalize active weights at request time. The query needs at least one aspect that can be extracted from the reference. If the uploaded song has no selected vocals/instrument, ignore that aspect and warn; if none remain, return a clear error. An instrumental candidate or absent instrument is not a failed extraction: omit that aspect from its comparison. Exclude a candidate with no comparable selected aspect. Show which aspects contributed and their weight coverage rather than inventing a match. Filters (tempo range, instrumental-only, etc.) are hard constraints only when explicitly requested; define and disclose how missing filter fields are handled.

### 9.2 Candidate generation

Maintain independent whole-track embeddings per aspect and compatible extraction version. V1 uses exhaustive scoring of eligible catalogue tracks for correctness and a true top five under combined weights. For larger collections, benchmark approximate/per-aspect candidate retrieval against exhaustive top-five recall before adopting it; a track moderately strong on every aspect can otherwise be missed by each individual aspect's top-k. Never rely solely on overall-sound candidates when the user selected drums or another specific aspect.

Use PostgreSQL/pgvector as canonical persistence and vector search. FAISS may be an optional in-memory baseline/index adapter for benchmarking; do not require two synchronized production indexes in V1. When small, exact SQL/NumPy retrieval is acceptable; HNSW or other ANN can follow once query cost justifies it.

### 9.3 Score composition and missing data

Let `s_k(q,t)` be similarity for aspect k, mapped to a common scale using validation/reference distributions or a documented monotonic mapping. For a unit-normalized cosine vector, raw cosine can be mapped by `(cos + 1)/2` as a starting normalized model score, **not** calibrated probability of human similarity. If mixing metrics, fit validation-based calibration or rank-percentile transforms, record versions, and avoid misleading comparisons across query types.

For selected dimensions `K` available in the reference and comparable dimensions `V(q,t)` also available in candidate `t`:

```
coverage = sum(w_k for k in V) / sum(w_k for k in K)
score = sum(w_k * s_k for k in V) / sum(w_k for k in V)
```

Exclude candidates with no valid aspect; an absent vocal/instrument or unavailable lyrics is ignored rather than scored as zero. Show coverage and missing reasons so an all-aspect average based on one aspect is not misrepresented as a full match. Do not penalize naturally absent instruments by default; evaluate any future minimum-coverage rule against labeled judgments. Explicitly requested lyrics must not be replaced with overall audio similarity. Separate extraction quality from similarity, and never multiply arbitrary confidence values into ranking without validation. Show the numerical similarity score, per-aspect scores, quality states and coverage; never present it as a probability of liking a song. Exclude catalogue duplicates of an uploaded reference by content hash, and exclude the indexed reference itself by default.

### 9.4 Reranking and exploration

By default sort the comparable whole-song similarity score descending, suppress exact duplicates and use stable track-ID tie-breaking. Optional personalized affinity or diversity can follow only when explicitly requested; if enabled, disclose the final ranking score separately from the raw similarity score. Do not diversify away the requested property. If the candidate pool has fewer than five eligible songs, return only those songs and disclose why. Exclude known tracks if the user requests discovery of unfamiliar titles.

### 9.5 Personalization

Begin with an opt-in local profile; do not tie it to an external streaming account. Record explicit likes, dislikes, saves and aspect-specific judgments. Keep a per-aspect weighted centroid of liked vectors, an optional negative centroid, and a bounded preference weight adjustment. Normalize embeddings; persist number of observations and profile version. Warm-start only from user-selected references/preferences. Do not interpret an immediate skip as dislike unless explicitly defined; future swipe events have different semantics and can be noisy. Support reset/delete and repeatable replay of events. Explicit user weights override learned weights, not vice versa.

Trade-off: similarity solves "sounds like X" while personalization ranks what a user likely enjoys. Match-first requests should use similarity as the primary rank; personalization is optional and labelled. No cross-user collaborative filtering until sufficient consensual feedback exists. Avoid claiming a personalized model has converged with a handful of examples.

### 9.6 Explainability

Generate explanations from top active matching aspects and actual whole-song descriptor comparisons: e.g. "Strong rhythm match; both show similar beat-relative onset structure" with an actual score and quality state. If descriptor-level evidence is absent, say "Embedding-level similarity" instead of inventing the shared groove pattern. Show which factors were ignored or missing and report model/scoring version for debugging. Do not claim a particular passage matched when only whole-song features were compared.

## 10. Storage model and versioning

Use a private local object root for catalogue originals and short-lived query staging, SQLite for local catalogue metadata and embeddings, and bounded temporary local scratch for decoding and stems. Keep the PostgreSQL + pgvector and private S3 adapters compatible for later scale; versioned migrations are still required as schemas evolve. Store high-dimensional arrays with separate dimensions by encoder/aspect rather than assuming incompatible vectors can share one index. Restrict filesystem access and clean up abandoned query objects; if cloud storage is later approved, require bucket access controls, encryption and lifecycle expiry. Do not put credentials or audio in Git.

| Entity | Main fields / constraints |
|---|---|
| `assets` | Content hash unique, private object key, bytes, format and duration; no rights inferred from hash |
| `tracks` | `track_id` PK, asset_id FK, stable recording metadata, availability and timestamps |
| `sources` | `source_id`, source URL/license evidence, verified permitted operations, attribution and review date; linked to asset/track without collapsing distinct rights records |
| `analysis_jobs` | `job_id`, track_id, stage/status, progress, attempt, error code/message, extraction_version, timestamps; unique track + extraction version for idempotence |
| `query_jobs` | Short-lived job ID, upload status, selected aspects/weights, extraction version, error/status, expiry and optional requested/verified enrollment status; staging keys removed after completion/failure/expiry |
| `features` | track_id, aspect, descriptors JSON, state, quality flags, extractor_version/config_hash; unique track/aspect/version |
| `embeddings` | feature_id FK, aspect, encoder_version, dimension, finite L2-normalized vector; compatible indexes only |
| `users` | Local user/profile ID and settings; minimal personal data |
| `feedback_events` | event_id, profile_id, query_id optional, catalogue track_id, event_type, aspect optional, value, idempotency key, timestamp |
| `profiles` | user/profile ID, version, feature centroids/weights, evidence counts, updated_at |
| `models` | model_id/version, checkpoint/config hashes, input requirements, training split, license reference, evaluation metrics/artifact ref, active flag |
| `queries` (optional) | Query ID, selected aspects/weights, ranker version, timing and result metadata only; bounded retention, no uploaded audio or reusable query embedding |

Version extraction (encoder IDs, source separation, preprocessing and feature schema) separately from score calibration/ranker versions. Do not compare mismatched vector spaces. Keep migrations under version control. Add foreign keys, uniqueness and indexes on track/aspect/version; include status and provenance filtering in search. Controlled model reindex: build new version, verify sample results, switch active version atomically; retain old version for rollback while permitted. Eligible opted-in uploads are promoted with idempotent asset/source registration after scoring; a failed copy or database write must not leave an indexed track without an approved original. Expired query jobs and staged objects must be purged even after worker interruption.

## 11. API specification (proposed V1)

REST under `/v1`; Pydantic request/response models, generated OpenAPI docs, typed error envelope. Local service by default. No unauthenticated public deployment; no arbitrary server paths via HTTP. The catalogue CLI registers approved assets and locally reviewed contributor-rights records. A local-only upload endpoint accepts a reference song for on-demand query inference and optionally enrolls it only with a matching, already approved rights record after ranking. Before any public exposure, add authentication, rate limits, size/duration limits, abuse controls, permission revocation and privacy review.

| Method & path | Responsibility |
|---|---|
| `GET /health` | API readiness, database/index/model status without sensitive paths |
| `GET /v1/capabilities` | Supported aspects, query modes, active model versions and limitations |
| `GET /v1/tracks?query=&limit=&cursor=` | Search/page local catalogue metadata |
| `GET /v1/tracks/{id}` | Track identity, duration, available aspects, analysis coverage, optional permitted playback reference |
| `GET /v1/tracks/{id}/analysis` | Whole-song descriptors, aspect availability, quality and model versions; omit protected text/audio by default |
| `POST /v1/analysis/jobs` | Register catalogue analysis for approved track(s); return 202/job ID; deduplicate |
| `GET /v1/analysis/jobs/{id}` | Catalogue analysis progress, partial readiness, stage and error status |
| `POST /v1/search/jobs` | Multipart reference audio + JSON options (aspects, weights, filters), optional authorized lyric text and optional catalogue-enrollment request backed by an approved rights record; return 202/job ID |
| `GET /v1/search/jobs/{id}` | Query analysis progress, top-five results and enrollment state; query job and unstored media expire on a documented schedule |
| `POST /v1/search` | Whole-song search with an already indexed catalogue track ID as reference |
| `POST /v1/feedback` | Idempotent explicit local feedback event, then profile update/rebuild |
| `GET /v1/profiles/{id}` | Local taste profile and observation counts |
| `DELETE /v1/profiles/{id}` | Reset/delete profile and owned feedback events |
| `DELETE /v1/tracks/{id}` | Local administrative removal of material and derived index/features, audit model dependency |

### 11.1 Example search request

Illustrative options part of a multipart `POST /v1/search/jobs` request with a user-provided audio file; synthetic parameters, not measured output:

```json
{
  "aspects": ["rhythm", "drums", "vocals"],
  "weights": {"rhythm": 0.5, "drums": 0.3, "vocals": 0.2},
  "filters": {"exclude_same_recording": true},
  "catalogue_enrollment": {"requested": true, "approved_rights_record_id": "r001"}
}
```

The upload endpoint returns `202` with a short-lived `job_id` and status URL; `GET /v1/search/jobs/{id}` returns progress, top-five results and enrollment state. For `POST /v1/search`, use the same options plus a `track_id` for an already indexed catalogue reference instead of an upload. Validate file size, format, duration, decoded content, aspects and finite/nonnegative weights; the output count is fixed at five, not client-selected. `catalogue_enrollment` is optional and off by default: it requires a separately approved rights record covering storage, analysis and recommendation visibility. A declaration or mere possession of the audio is not sufficient; if there is no approved record, the query can run but the upload is purged. Model training and public demo require their own permissions. The multipart request may include separately supplied authorized lyric text; it is not inferred from the upload audio by default, and is retained with an enrolled track only if lyric rights permit it. Otherwise purge it with the query. Errors distinguish invalid input, unavailable aspects, worker failure, failed enrollment and expired job. Score first, then enroll without adding the song to its own results. Result metadata expires; unenrolled query media and all temporary stems are deleted on completion, failure and timeout.

### 11.2 Example response (illustrative values only)

```json
{
  "query_id": "q001",
  "ranker_version": "aspect-baseline-v1",
  "score_semantics": "normalized_model_similarity_not_probability",
  "warnings": [],
  "results": [
    {
      "track_id": "t103",
      "rank": 1,
      "score": 0.81,
      "coverage": 1.0,
      "aspects": {
        "rhythm": {"score": 0.89, "state": "ready"},
        "drums": {"score": 0.79, "state": "ready"},
        "vocals": {"score": 0.64, "state": "ready"}
      },
      "explanation": ["Higher whole-song rhythm embedding similarity."],
      "playback_available": false
    }
  ],
  "timing_ms": {"queue": 12, "analyze_reference": 2400, "retrieve": 20, "rerank": 8}
}
```

A score of 0.81 here is consistent with the illustrative weighted average (0.81 when rounded); retrieval timing is a placeholder and excludes on-demand reference analysis, which must be reported separately. Expose full precision internally and return fewer than five results if necessary. For errors return structured `code`, human-readable `message`, optional `details` and `request_id` (e.g., 400 invalid query, 404 unknown/expired job or catalogue track, 409 not analyzed/version mismatch, 413 oversized upload, 422 invalid content/weights, 429 if rate-limited, 503 service unavailable). Never return raw exception traces, upload keys or private object paths to the client.

### 11.3 Dashboard (V1 demo, not the swipe app)

Use a React + TypeScript dashboard built with Vite. TanStack Query handles API server state and job polling; the UI has no duplicate analysis or ranking logic. In development Vite proxies `/v1` and `/health` to loopback FastAPI; the production Vite build is served by the same FastAPI origin. Four sections:

1. **Catalogue / ingestion:** approved local tracks, license state, batch analysis progress, retryable errors and feature coverage.
2. **Track explorer:** measured whole-song BPM/energy/chroma descriptors and available stem/lyric dimensions; no required playback of protected music.
3. **Upload and search:** reference upload, selected aspects, optional weights/filters, job progress and a fixed top-five result list with per-aspect scores, coverage and availability warnings. An optional catalogue-enrollment control is available only with approved rights; show its separate status and whether training is permitted. Otherwise purge the upload. Any listening access must be expressly permitted; otherwise show metadata and analysis only.
4. **Feedback and evaluation:** like/dislike/aspect match on catalogue results and profile state. Show evaluation reports, B0–B3 comparisons and latency only when actual measured data and an API route exist; otherwise keep offline evaluation in the CLI, not a fabricated dashboard panel.

Keep interface clear and distinct from Spotify, Reels or Tinder. Prioritize the engine over visual polish. All controls must affect real requests; if a feature is unsupported, label it disabled with reason rather than offering fake results. Save query IDs so interesting failures can be reproduced.

## 12. Implementation stack and repository

| Category | Choice |
|---|---|
| Dashboard | React + TypeScript + Vite; preserve the existing CSS, use TanStack Query for requests, cache invalidation and upload-job polling; no Redux or Next.js for this local single-page UI |
| Dashboard delivery | Vite dev server with loopback FastAPI proxy; `dashboard/dist/` static build served at `/` by FastAPI after API routes; no separately deployed web server in V1 |
| Backend | Python 3.11+, FastAPI + Pydantic + Uvicorn, managed by `uv`; separate Python worker uses durable database jobs rather than Celery |
| Analysis | NumPy, SciPy and SoundFile DSP baseline; optional explicit local separator/encoder with independently reviewed weights. Train a rhythm/drum adapter only with eligible labels; PyTorch is optional if later models need it, not a claimed current dependency |
| Private media | Private local object root with `catalog/` and short-lived `queries/` for the pilot; existing boto3/S3 adapter and MinIO are optional for a later cloud/integration decision |
| Metadata / vectors | Local SQLite catalogue and exact whole-track scoring first; PostgreSQL + pgvector via psycopg 3 remains an optional scale/integration adapter. Versioned SQL migrations are required as schema evolves |
| Tests | pytest + Ruff for Python; Vitest + React Testing Library for UI behavior; browser-level upload-to-top-five check after Vite build (Playwright when automated) |
| Packaging | Python `pyproject.toml` + `uv.lock`; dashboard `package.json` + `package-lock.json`; Docker Compose for local database/object store |
| Version control | Git; no protected media, model weights, private rights evidence, secrets, `node_modules/` or compiled dashboard output in the repository |

Proposed project tree (names can be adjusted):

```text
music-intelligence-engine/
├── README.md
├── LICENSE                       # select for original code only after dependency audit
├── pyproject.toml
├── compose.yaml
├── .env.example
├── .gitignore
├── configs/
│   ├── analysis.yaml
│   ├── retrieval.yaml
│   └── training.yaml
├── docs/
│   ├── specification.md
│   ├── decisions/                # ADRs: data, model, vector store
│   ├── api.md
│   ├── model_cards/
│   └── data_cards/
├── migrations/
├── src/music_engine/
│   ├── domain/                   # schemas, types, feature registry
│   ├── ingestion/                # verified catalogue manifest, local registration, decode/hash
│   ├── audio/                    # whole-song preprocessing, internal pooling, quality
│   ├── separation/              # cached stem model interface
│   ├── features/                # mix, rhythm, drums, bass, melody, harmony, vocals, lyrics, production, structure
│   ├── encoders/                # model wrappers and normalization
│   ├── storage/                 # local objects, optional S3, DB, features and jobs
│   ├── retrieval/               # candidate generation, scorers, rerank, explanations
│   ├── personalization/         # feedback, profile updates
│   ├── training/                # pairs/triplets, dataset split, adapter, checkpoints
│   ├── evaluation/              # metrics, judgments, reports
│   ├── api/                     # FastAPI routes + DTOs
│   └── cli.py
├── dashboard/                   # React + TypeScript single-page API client
│   ├── package.json
│   ├── package-lock.json
│   ├── vite.config.ts           # local proxy and UI test setup
│   ├── index.html
│   └── src/                   # typed API client, React components and UI tests
├── scripts/                     # batch jobs and reproducible benchmark commands
├── tests/
│   ├── unit/
│   ├── integration/
│   ├── fixtures/                # permitted tiny fixtures; never protected raw music in Git
│   └── regression/
└── artifacts/                   # ignored private cached outputs/checkpoints/reports
```

### 12.1 Interfaces to implement first

- `AudioAsset` / `Track` types, verified catalogue `RightsRecord` and temporary `QueryUpload` with expiry.
- `Analyzer.analyze(asset, analysis_config) -> whole-song result` with per-aspect states; shared by catalogue worker and query worker.
- `FeatureExtractor.extract(inputs, config) -> whole-song FeatureRecord`.
- `Encoder.encode(feature batch, config) -> whole-song EmbeddingRecord`.
- `VectorIndex.search(aspect, query_vector, top_k, filters, version) -> candidate tracks`.
- `Ranker.rank(query, candidates, profile) -> results + evidence`.
- `FeedbackStore.append(event)` and `ProfileBuilder.rebuild(profile_id)`.
- `EvaluationRunner.run(frozen_manifest, comparison_config) -> metrics/report`.

Keep feature registry/config enum as the single source of truth for the ten dimensions. Unit test missing and incompatible states. User-facing flags distinguish absent instruments from failed extraction. CLI commands might be `engine register --manifest ...`, `engine rights approve --manifest ...`, `engine analyze --limit ...`, `engine evaluate --config ...` and `engine train --config ...`; reference uploads, optional verified enrollment and top-five search go through the API/dashboard. These are proposed interfaces to implement, not currently executable commands.

## 13. Practical evaluation and portfolio evidence (not an academic research plan)

### 13.1 What is actually better?

Evaluate query intent, not only genre agreement or artist match. Hold out recordings/artists, compare B0/B1/B2/B3 on the same allowed candidate catalogue, and use blinded judgments where possible. Construct an evaluation manifest with query ID, aspect, permitted whole-song reference, candidate IDs, relevance labels (e.g. 0–3), judge ID local/anonymous, rationale and split. Separate authorized evaluation query files are never enrolled as training data by default. Multiple reviewers are helpful but not required for the solo prototype; report how many judgments are personal, weak or external. No invented benchmarks, no tuning on test examples.

| Metric | Interpretation |
|---|---|
| Recall@K | Fraction of known relevant items retrieved in top K, only within labeled candidate set |
| Precision@K | Relevant fraction of judged retrieved items; make unjudged handling explicit |
| nDCG@K | Ranked graded relevance versus ideal ranking; define gains and discount, report eligible queries |
| MRR | Average reciprocal rank of first known relevant result |
| Pair/triplet preference accuracy | Fraction of judged pairs/triplets ranked in the intended order, per aspect |
| Query upload-to-result latency | Includes on-demand whole-song analysis, queue time and retrieval; report stages separately |
| Coverage | Available and comparable aspects/eligible tracks; counts by aspect and missing reason |
| Diversity / novelty | Distinct artists/recordings and user-known fraction when ground truth exists; avoid optimizing these at expense of specified attribute |
| Processing time / latency | Per-track time by stage and query p50/p95 under stated corpus/device/cache state |
| Storage and throughput | Actual index/embedding/artifact sizes and jobs completed/hour |

A confusion/failure breakdown is more informative than one score. Report rhythm-only, vocal-only, lyric-only (eligible subset), overall and multi-attribute modes; include same-tempo/different-groove, different-tempo/similar-groove, instrumental/lyrics-missing and explicit-weight changes. Include test dataset limitations, potential bias by genre/language, imperfect separation, limited ground-truth labels and confidence. Portfolio matters: README should show real screenshots, architecture, measured metrics with dataset/conditions, example queries and failure cases. If B3 underperforms B2, show both and ship B2.

### 13.2 Minimum functional acceptance tests

- Same file twice with same version creates one track and does not duplicate feature rows. Exact duplicate recordings are suppressed in results unless requested.
- Invalid manifest/unknown permission/corrupt file cannot enter the index. Silent/short inputs are flagged rather than fabricated. Deletion removes indexed data.
- Every aspect has a callable extractor or explicit unsupported/missing state; no default fabricated match values. Test vocal/lyrics missing and filter handling.
- Uploaded reference is analyzed as a whole song with the same active extractor versions as the catalogue. Without approved enrollment rights its audio, text, vectors and stems are purged; with verified opt-in, only the original and permitted features enter the catalogue after scoring. A contribution enters training only with separate verified permission. Interrupted/failed enrollment cannot leave orphan S3 objects or indexed tracks.
- With a small controlled fixture, a strong rhythm-only candidate rises when rhythm is weighted and a vocal-only candidate rises with vocal weight. Missing/absent aspects are ignored with disclosed coverage; candidates with no comparable aspect are excluded rather than given fabricated scores.
- Single uploaded or indexed reference produces up to five distinct catalogue tracks in descending finite score order; fewer are returned if fewer qualify. Invalid weights/file size/format fail clearly, and an opted-in upload is not returned as its own match. Explanations agree with component evidence; unchanged inputs/config produce deterministic rankings with stable-ID ties.
- Feedback persists after restart and changes only intended local profile; reset returns to defaults. Explicit query weights override profile preferences.
- API schema validation, integration with a fresh DB migration, dashboard error/empty states, job failure/retry and model-version mismatch covered.
- Deliver an evaluation report with actual baseline and custom adapter comparisons if run. No numerical quality target is considered met until measured.

### 13.3 Engineering targets (proposed, benchmark before claiming)

- At least 100–300 eligible tracks indexed for the demonstrable V1; target ~1,000 if permissions/compute allow.
- Mean/exact baseline retrieval available for all supported dimensions with sufficient data. Relevance judged on at least 30 held-out comparisons across available aspects; log coverage and split sizes, not just metrics.
- Cached catalogue-vector scoring aim p95 <= 1 s on ~1,000 tracks, measured with warm cache and stated candidate settings/hardware. Report the separate end-to-end upload-to-result p50/p95 including queue time and on-demand inference; do not hide that behind the cached-search target. If missed, document and optimize the measured bottleneck.
- No API crashes on negative tests; jobs are idempotent/restartable; missing/error outputs are structured.
- V1 is working/testable locally, **production-oriented**, not publicly production-ready. No requirement of beating Spotify or any proprietary competitor.

## 14. Resource plan and cost control

The MacBook Air M4 is suitable for coding, database, small DSP jobs, baseline fitting and evaluation; actual model acceleration, memory compatibility and throughput must be tested. CPU fallback is essential. Source separation and larger audio encoders may be GPU-bound. Do a 10–20 track benchmark before paying for compute. Use cloud GPU only when needed and justified; no cost commitments or paid datasets are assumed. Avoid downloading huge collections blindly, and avoid multiple GPU processes on limited memory.

Illustrative storage calculation (not measured): for N catalogue tracks, A whole-song embedding spaces, D dimensions and B bytes per element, raw vector payload is `N * A * D * B`. At 1,000 × 10 × 256 × 4 bytes = 10.24 MB (decimal), excluding database/index overhead, descriptors and model checkpoints. A three-minute stereo 44.1 kHz/16-bit WAV is ~31.75 MB; 1,000 such originals are ~31.75 GB, too large for this local pilot, while compressed originals vary with format/bitrate. The 5 GB-free-space pilot defaults to a 2 GiB persistent-audio cap and 2 GiB free headroom; measure the actual free space and scratch needs. Four persistent WAV stems would add ~127 GB, so keep decoded media/stems temporary. A hypothetical 30 s of accelerator processing per song gives ~8.3 GPU-hours for 1,000 tracks; measure actual throughput and local storage/scratch before considering cloud storage, transfer/retrieval or compute costs. Upload-to-result latency includes a fresh single-song analysis, not only vector scoring.

Use private local-object caching by hash/extractor config for catalogue assets only, retain compact features where permitted and clean temporary audio/stems respecting dependencies and licenses. Query uploads use short-lived staging and are purged rather than kept as a reusable cache. Bound scratch space, upload size/duration, job duration and concurrent separator runs. If S3 becomes necessary, choose bucket region, encryption and lifecycle rules before storing media; do not purchase cloud storage, GPU time or transfer capacity without the user's approval of actual pricing and budget.

## 15. Milestone roadmap (no fixed deadline)

Progress through acceptance gates rather than calendar dates. The first milestone is a rights-cleared, reproducible end-to-end slice; expand coverage, evaluation and presentation as the evidence and available resources permit. A deadline can be set separately later without changing what counts as a working engine.

| Milestone | Focus | Acceptance gate / deliverable |
|---|---|---|
| Foundation | Bootstrap Git, dependency smoke tests, architecture decisions, license manifest, private local object root/prefixes, SQLite schema/migration, registration, hashes, decoder, quality flags, job records and CLI | Fresh environment starts; a small approved open-licensed fixture registers; repeat ingestion is idempotent; private uploads are bounded; no unauthorized ingestion |
| Local catalogue acquisition | Curator-approved direct-download manifest, bounded HTTPS downloader, rights mapping, local quota and atomic catalogue registration | Only verified permitted files enter the existing catalogue; retries, redirects and storage failures leave no partial objects or unapproved tracks |
| Analysis | Mix-level DSP and rhythm/drum baselines; temporary source separation and bass/vocal features; melody/harmony proxies, full-mix encoder, authorized lyrics, structure and whole-song embedding persistence | All ten dimensions have supported or explicit unavailable states; catalogue features are versioned/finite; temporary uploads can run the identical extractor without entering the index |
| Retrieval | Exact whole-song per-aspect search, weights, coverage, uploaded-reference jobs, rights-gated catalogue enrollment, filters, explanations and local feedback | Controlled aspect-weight tests pass; up to five distinct catalogue results sort by score; unenrolled audio is purged, eligible uploads are indexed after scoring, and self/invalid matches are excluded |
| Evaluation and training | Frozen judgments and splits; B0–B2 baselines; train and compare a rhythm adapter when eligible labels exist | Report real retrieval/latency metrics and failures without split leakage; select the best supported ranker or explicitly defer training |
| API and dashboard | FastAPI integration, catalogue/analysis/search/evaluation screens and automated integration tests | A fresh checkout can run the approved end-to-end workflow; UI controls call real API endpoints |
| Hardening and presentation | Regression tests, benchmark, README, screenshots, data/model cards, packaging and cleanup | Fresh-checkout smoke test passes; portfolio evidence is truthful; no restricted assets are distributed |

### Scope management

Prioritize rights checks, query-upload privacy/cleanup, feature availability, retrieval correctness, baseline evaluation and an end-to-end demo over natural-language parsing, ANN or large-corpus targets. Expand the corpus and model depth after the relevant acceptance gates, not to meet a calendar target. If custom adapter training lacks eligible labels, report that limitation and keep the validated baseline. Keep all ten aspects in the schema even if some per-track values cannot be computed; never fake completed features.

## 16. Testing, operations and safety checklist

- Unit tests for normalization, distances, weighting, coverage, finite vectors, filters, ID/hash, upload bounds, expired query cleanup, feedback/profile behavior and permissions.
- Integration: approved local fixture -> catalogue analysis -> feature DB -> index; reference upload -> query job -> same extractor -> ranked top five -> optional verified enrollment or staged-object deletion; DB migrations from empty; worker interrupted and restarted; remove contributed tracks and profile.
- Regression query set with stored seed/config, expected ordering constraints, stable ties, separate upload-analysis/retrieval timings and per-aspect availability.
- File handling: local catalogue acquisition uses only approved direct URLs and reviewed source records, then the existing registration path; query upload accepts bounded format/size/duration without arbitrary server paths or external fetches. Validate decoded content; avoid untrusted serialized model execution and review remote-code loading. Restrict local storage permissions and delete abandoned query objects; if S3 is later enabled, require least-privilege access, encryption and lifecycle expiry. Secrets via environment, not Git. Local service by default; before public exposure add authentication, rate limits, upload limits and privacy review.
- Structured logs: job/query ID, versions, durations, stage and error codes; no raw lyric text, private paths or permission evidence in public logs. Job failures retain partial successes, retry only appropriate recoverable failures. Instrument elapsed CPU/GPU time and memory if available.
- Test fixture selection respects silence, missing modalities and rights. Include an upload not present in the catalogue: without approved rights it remains a one-off query and is purged; with approved catalogue rights it is added after ranking and its existing features are reused. Verify that training eligibility remains independent, duplicate hashes retain distinct source records, and success/error/timeout/restart paths clean staging and stems. Do not create or reconstruct music as a fallback. Public README/demo uses only cleared artifacts and truthful actual results; keep all raw audio and stems out of Git.
- Model/card manifest: source URL, revision/hash, license, permitted uses, input requirements, limits and metrics. Data cards: source, allowed operations, actual counts, split and selection criteria. Dependency inventory, known risks and release notes for reproducibility.

## 17. Future swipe-based discovery app (deferred)

The swipe interface will consume the same API, not require a separate recommender. Future feed endpoint can leverage diverse top-k retrieval and profile-based exploration, with pagination/seen exclusions. A listener could choose a new song, save it, skip, explicitly dislike, or request more of a specific attribute. Feed feedback must retain distinct event semantics; a skip can mean a noisy preview rather than dislike. Explainable optional detail remains accessible but out of the primary flow.

A future client may add preview selection for **authorized existing** catalogue recordings only where playback/preview rights permit. Do not assume permission to train grants preview or distribution rights. For unplayable tracks, display metadata and authorized external links only if appropriate. App styling and interactions are original, not copies of existing products. The final app remains outside V1 scope.

## 18. Decision log and open questions

| Decision | Status |
|---|---|
| Noncommercial portfolio, no business/revenue plan or academic paper | Confirmed |
| Solo, milestone-based engine development; no deadline set | Confirmed |
| All musical aspects represented on day one of V1, implemented incrementally | Confirmed (baseline depth, not guaranteed SOTA) |
| Pretrained models plus specialized custom training | Confirmed |
| Dashboard for testing, swipe app deferred | Confirmed |
| Verified open-licensed and eligible opted-in contributed originals in private local storage for the pilot; S3 optional later; unenrolled uploads remain transient | Confirmed |
| Contributed recording requires approved catalogue rights; training, lyrics and demo require separate permissions | Confirmed |
| Whole-song aspect similarity, on-demand reference analysis and fixed top-five results; no section matching in V1 | Confirmed |
| No unauthorized music ingestion or public audio hosting | Confirmed |
| Concrete dataset subset and permissions | Resolve before ingestion; rights reviewed per asset/source |
| Exact encoder/checkpoint versions, GPU need, cloud budget | Resolve after compatibility and throughput smoke tests |
| Choice of custom adapter labels and acceptance threshold | Resolve after dataset audit, retain baseline if inadequate |
| Exact descriptor calibration and coverage thresholds | Provisional; benchmark against held-out evidence |
| Software license for the original code and public showcase contents | Resolve after auditing dependencies and assets; do not relicense third-party files |

When starting implementation, read this specification and begin with the foundation milestone. Update this document whenever decisions change; capture why in a short ADR. Do not silently switch scope or claim that unimplemented work is done.

## 19. Reference links and source notes

Prior market and technical discussion informed this specification. These references support tool/data selection and constraints; the design choices, numerical targets and estimated roadmap are our proposals, not vendor guarantees. Verify current licenses, documentation and versions before use. No audio was retrieved in the creation of this document.

- Free Music Archive: [FMA dataset repository](https://github.com/mdeff/fma), [FMA license guide](https://freemusicarchive.org/License_Guide), [FMA-specific license](https://freemusicarchive.org/FMA_Licenselegalcode).
- [MTG-Jamendo dataset and explicit license restrictions](https://github.com/MTG/mtg-jamendo-dataset).
- [Song Describer Dataset data card](https://github.com/mulab-mir/song-describer-dataset/blob/main/docs/datacard.md).
- [Groove MIDI Dataset, including license information](https://magenta.tensorflow.org/datasets/groove).
- [MUSDB18 access and academic-use notes](https://sigsep.github.io/datasets/musdb.html).
- [MusicBrainz data license](https://musicbrainz.org/doc/About/Data_License).
- [Internet Archive rights guidance](https://archivesupport.zendesk.com/hc/en-us/articles/360014759692-Rights).
- [Wikimedia Commons licensing policy](https://commons.wikimedia.org/wiki/Commons:Licensing).
- [Spotify Developer Policy](https://developer.spotify.com/policy), [2024 Web API restrictions](https://developer.spotify.com/blog/2024-11-27-changes-to-the-web-api), [2026 developer access update](https://developer.spotify.com/blog/2026-02-06-update-on-developer-access-and-platform-security).
- [Demucs source separation project](https://github.com/vvigot/demucs).
- [MERT paper](https://arxiv.org/abs/2306.00107), [MERT-v1-95M model card and license](https://huggingface.co/m-a-p/MERT-v1-95M).
- [CLAP audio/text representation project](https://github.com/LAION-AI/CLAP).
- [Instrument-part perceptual music similarity study](https://arxiv.org/abs/2502.02138). Relevant to the motivation for independent aspect representations, not a requirement to publish academic work.
- [Cyanite similarity search](https://docs.cyanite.ai/docs/concepts/search/), [AIMS](https://www.aimsapi.com/products/similarity-search), [Soundverse Trace](https://www.soundverse.ai/features/trace), [Cosine.club](https://cosine.club/about), [Sonik](https://sonik.club/app), [Swipefy](https://swipefy.app/). Existing tools demonstrate that similarity and feed-based discovery are not novel in themselves. Our goal is to learn and demonstrate an original implementation, not copy any interface or proprietary assets.

---

**End of v1.0. Start with the foundation milestone: rights-cleared fixtures, reproducible environment and ingestion contracts.**
