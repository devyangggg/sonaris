"""Local-only HTTP interface. Run with uvicorn bound to 127.0.0.1."""
from __future__ import annotations

from dataclasses import asdict, is_dataclass
import ipaddress
import json
import math
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import threading
import time
from typing import Any
from uuid import uuid4

from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.concurrency import run_in_threadpool
from pydantic import BaseModel

from .domain import ANALYSIS_VERSION, ASPECTS
from .query import authorized, options_from_dict, serialize_results
from .retrieval import rank


class SearchRequest(BaseModel):
    track_id: str
    aspects: list[str] | None = None
    weights: dict[str, float] | None = None
    filters: dict[str, Any] | None = None


class AnalysisRequest(BaseModel):
    track_id: str


class FeedbackRequest(BaseModel):
    profile_id: str
    track_id: str
    idempotency_key: str
    event_type: str
    aspect: str | None = None
    value: float | None = None
    query_id: str | None = None


def _options(data: dict) -> dict:
    allowed = {"aspects", "weights", "filters", "catalogue_enrollment"}
    if set(data) - allowed:
        raise ValueError("Unknown search options")
    aspects = data.get("aspects")
    if aspects is not None and (not isinstance(aspects, list) or not aspects or
                                len(set(aspects)) != len(aspects) or
                                any(a not in ASPECTS for a in aspects)):
        raise ValueError("Invalid aspects")
    weights = data.get("weights")
    if weights is not None:
        if not isinstance(weights, dict) or any(
            k not in ASPECTS or isinstance(v, bool) or not isinstance(v, (int, float))
            or not math.isfinite(v) or v < 0 for k, v in weights.items()
        ):
            raise ValueError("Invalid weights")
        if any(k not in (aspects or ASPECTS) for k in weights):
            raise ValueError("Weights must reference selected aspects")
        if not any(weights.get(a, 0) > 0 for a in (aspects or ASPECTS)):
            raise ValueError("At least one selected weight must be positive")
    if data.get("filters") is not None and not isinstance(data["filters"], dict):
        raise ValueError("Invalid filters")
    enrollment = data.get("catalogue_enrollment")
    if enrollment is not None and not isinstance(enrollment, dict):
        raise ValueError("Invalid enrollment")
    return {k: v for k, v in data.items() if k != "catalogue_enrollment" and v is not None}


def _json(value):
    return asdict(value) if is_dataclass(value) else value


def _public_job(job):
    keys = ("status", "stage", "progress", "results", "enrollment", "error", "expires_at", "cleanup_pending")
    return {"job_id": job["job_id"], **{k: job[k] for k in keys if k in job}}


def create_app(repository=None, store=None, settings=None, *, local_only: bool = True) -> FastAPI:
    app = FastAPI(title="Sonaris", version="1")
    app.state.repository, app.state.store, app.state.settings = repository, store, settings
    init_lock = threading.RLock()

    def services():
        with init_lock:
            return initialize_services()

    def initialize_services():
        if app.state.settings is None:
            from .config import Settings
            app.state.settings = Settings.from_env()
        cfg = app.state.settings
        if app.state.store is None:
            from .storage import LocalObjectStore, ObjectStore
            local_root = os.environ.get("SONARIS_LOCAL_OBJECT_ROOT")
            if local_root and cfg.database_url.startswith("sqlite:///"):
                app.state.store = LocalObjectStore(Path(local_root))
            else:
                app.state.store = ObjectStore(cfg.s3_bucket, endpoint_url=cfg.s3_endpoint_url,
                                              region_name=cfg.s3_region, access_key=cfg.s3_access_key,
                                              secret_key=cfg.s3_secret_key)
        if app.state.repository is None:
            from .catalogue import CatalogRepository
            app.state.repository = CatalogRepository(cfg.database_url, object_store=app.state.store)
            app.state.repository.init_schema()
        return app.state.repository, app.state.store, cfg

    @app.middleware("http")
    async def restrict_remote(request: Request, call_next):
        if local_only:
            host = request.client.host if request.client else ""
            try:
                local = ipaddress.ip_address(host).is_loopback
            except ValueError:
                local = False
            if not local:
                return JSONResponse({"error": {"code": "local_only", "message": "Local access only."}}, status_code=403)
        if request.method == "POST" and request.url.path == "/v1/search/jobs":
            if app.state.settings is None:
                from .config import Settings
                app.state.settings = Settings.from_env()
            limit = app.state.settings.max_upload_bytes + 512_000
            length = request.headers.get("content-length")
            if length and length.isdecimal() and int(length) > limit:
                return JSONResponse({"error": {"code": "upload_too_large", "message": "Upload exceeds the size limit."}}, status_code=413)
            receive = request._receive
            received = 0
            exceeded = False

            async def bounded_receive():
                nonlocal received, exceeded
                message = await receive()
                received += len(message.get("body", b""))
                if received > limit:
                    exceeded = True
                    raise HTTPException(413, {"code": "upload_too_large", "message": "Upload exceeds the size limit."})
                return message

            request._receive = bounded_receive
            response = await call_next(request)
            if exceeded:
                return JSONResponse({"error": {"code": "upload_too_large", "message": "Upload exceeds the size limit."}}, status_code=413)
            return response
        return await call_next(request)

    @app.exception_handler(HTTPException)
    async def http_error(request: Request, exc: HTTPException):
        detail = exc.detail if isinstance(exc.detail, dict) else {"code": "request_error", "message": str(exc.detail)}
        return JSONResponse({"error": detail}, status_code=exc.status_code)

    @app.exception_handler(RequestValidationError)
    async def validation_error(request: Request, exc: RequestValidationError):
        return JSONResponse({"error": {"code": "invalid_request", "message": "Request validation failed."}},
                            status_code=422)

    @app.get("/health")
    def health():
        repo, _, _ = services()
        repo.list_tracks()
        return {"status": "ok", "database": "ready", "analysis_version": ANALYSIS_VERSION}

    @app.get("/v1/capabilities")
    def capabilities():
        return {"aspects": ASPECTS, "query_modes": ["indexed", "upload"],
                "analysis_version": ANALYSIS_VERSION, "max_results": 5,
                "limitations": ["Whole-song similarity only", "No playback",
                                "Drums and vocals require the optional configured Demucs separator; bass uses a mix proxy"]}

    @app.get("/v1/tracks")
    def tracks(query: str = "", limit: int = 50, cursor: int = 0):
        if limit < 1 or limit > 100 or cursor < 0:
            raise HTTPException(422, "Invalid pagination")
        repo, _, _ = services()
        records = [_json(t) for t in repo.list_tracks()]
        records = [t for t in records if query.casefold() in
                   (str(t.get("title", "")) + " " + str(t.get("artist", ""))).casefold()]
        # Explicit metadata allowlist: never expose storage keys or source evidence.
        records = [{k: t[k] for k in ("track_id", "title", "artist", "duration_s", "analysis_status") if k in t} for t in records]
        end = cursor + limit
        return {"tracks": records[cursor:end], "next_cursor": end if end < len(records) else None}

    def track_metadata(track_id):
        repo, _, _ = services()
        record = repo.get_track(track_id)
        if record is None:
            raise HTTPException(404, "Track not found")
        return record

    def candidate(track_id):
        repo, _, _ = services()
        result = repo.get_candidate(track_id)
        if result is None:
            record = track_metadata(track_id)
            raise HTTPException(409, {"code": "analysis_unavailable",
                                      "message": "Track analysis is not ready.",
                                      "analysis_status": record["analysis_status"]})
        return result

    @app.get("/v1/tracks/{track_id}")
    def track(track_id: str):
        record = track_metadata(track_id)
        result = {k: record[k] for k in ("track_id", "title", "artist", "analysis_status")}
        repo, _, _ = services()
        c = repo.get_candidate(track_id)
        if c is not None:
            result["duration_s"] = c.analysis.duration_s
            result["available_aspects"] = [k for k, v in c.analysis.features.items() if v.state == "ready"]
        else:
            result["duration_s"] = None
            result["available_aspects"] = []
        return result

    @app.get("/v1/tracks/{track_id}/analysis")
    def analysis(track_id: str):
        c = candidate(track_id)
        return {"track_id": c.track_id, "version": c.analysis.version,
                "duration_s": c.analysis.duration_s,
                "features": {k: {"state": f.state, "descriptors": f.descriptors,
                                  "quality": f.quality, "version": f.version}
                             for k, f in c.analysis.features.items()}}

    @app.post("/v1/analysis/jobs", status_code=202)
    def submit_analysis(body: AnalysisRequest):
        track_metadata(body.track_id)
        repo, _, _ = services()
        job_id = repo.enqueue_analysis_job(uuid4().hex, body.track_id, ANALYSIS_VERSION)
        return {"job_id": job_id, "status_url": f"/v1/analysis/jobs/{job_id}"}

    @app.get("/v1/analysis/jobs/{job_id}")
    def analysis_job(job_id: str):
        repo, _, _ = services()
        job = repo.get_analysis_job(job_id)
        if not job:
            raise HTTPException(404, "Analysis job not found")
        return {k: job[k] for k in ("job_id", "track_id", "status", "stage", "progress", "error", "version") if k in job}

    @app.post("/v1/search")
    def search(body: SearchRequest):
        c = candidate(body.track_id)
        repo, _, _ = services()
        try:
            data = _options({k: v for k, v in body.model_dump(exclude={"track_id"}).items() if v is not None})
            hits = rank(c.analysis, repo.list_candidates(), options_from_dict(data),
                        exclude_sha256=c.sha256, exclude_track_id=c.track_id)
        except ValueError as exc:
            raise HTTPException(422, {"code": "invalid_query", "message": str(exc)}) from exc
        return {"results": serialize_results(hits), "score_semantics": "normalized_model_similarity_not_probability"}

    @app.post("/v1/search/jobs", status_code=202)
    async def submit(audio: UploadFile = File(...), options: str = Form("{}"), lyrics: str | None = Form(None)):
        repo, objects, cfg = services()
        try:
            data = json.loads(options)
            if not isinstance(data, dict):
                raise ValueError("Options must be an object")
            search_options = _options(data)
        except (ValueError, TypeError) as exc:
            raise HTTPException(422, {"code": "invalid_options", "message": str(exc)}) from exc
        enrollment = data.get("catalogue_enrollment") or {}
        if lyrics is not None:
            rights = repo.get_rights(enrollment.get("approved_rights_record_id", ""))
            if not authorized(rights, enrollment.get("owner_id", ""), lyrics=True):
                raise HTTPException(403, {"code": "lyrics_rights_required", "message": "Approved lyrics rights are required."})
            if len(lyrics.encode("utf-8")) > 256_000:
                raise HTTPException(413, "Lyrics are too large")
        job_id = uuid4().hex
        audio_key = f"queries/{job_id}/audio"
        lyric_key = f"queries/{job_id}/lyrics" if lyrics is not None else None
        created = False
        try:
            with TemporaryDirectory(prefix="sonaris-upload-") as scratch:
                path = Path(scratch) / "audio"
                total = 0
                with path.open("wb") as out:
                    while chunk := await audio.read(1024 * 1024):
                        total += len(chunk)
                        if total > cfg.max_upload_bytes:
                            raise HTTPException(413, {"code": "upload_too_large", "message": "Upload exceeds the size limit."})
                        out.write(chunk)
                if not total:
                    raise HTTPException(422, "Empty upload")
                repo.create_job(job_id, {"status": "staging", "stage": "staging", "progress": 0.0,
                    "audio_key": audio_key, "lyrics_key": lyric_key, "options": search_options,
                    "enrollment": enrollment, "expires_at": time.time() + cfg.job_ttl_seconds})
                created = True
                await run_in_threadpool(objects.upload, path, audio_key)
                if lyric_key:
                    lyric_path = Path(scratch) / "lyrics"
                    lyric_path.write_text(lyrics, encoding="utf-8")
                    await run_in_threadpool(objects.upload, lyric_path, lyric_key)
                if not repo.finalize_staging(job_id):
                    raise HTTPException(410, {"code": "upload_expired", "message": "Upload expired before staging completed."})
        except Exception:
            if created:
                try:
                    for key in (audio_key, lyric_key):
                        if key:
                            await run_in_threadpool(objects.delete, key)
                except Exception:
                    # Keep the staging record so the expiry sweeper can retry.
                    pass
                else:
                    repo.delete_job(job_id)
            raise
        finally:
            await audio.close()
        return {"job_id": job_id, "status": "queued", "status_url": f"/v1/search/jobs/{job_id}"}

    @app.get("/v1/search/jobs/{job_id}")
    def job_status(job_id: str):
        repo, _, _ = services()
        job = repo.get_job(job_id)
        if not job or job["expires_at"] <= time.time():
            raise HTTPException(404, "Job not found or expired")
        return _public_job(job)

    @app.delete("/v1/search/jobs/{job_id}", status_code=202)
    def cancel_job(job_id: str):
        repo, _, _ = services()
        job = repo.get_job(job_id)
        if not job or job["expires_at"] <= time.time():
            raise HTTPException(404, "Job not found or expired")
        state = repo.request_cancel(job_id)
        if state not in {"queued", "processing"}:
            raise HTTPException(409, {"code": "not_cancellable", "message": "Job has already finished or entered promotion."})
        return {"job_id": job_id, "status": "cancel_requested"}

    @app.post("/v1/feedback", status_code=201)
    def feedback(body: FeedbackRequest):
        if body.event_type not in {"like", "dislike", "aspect_match"} or (body.aspect is not None and body.aspect not in ASPECTS):
            raise HTTPException(422, "Invalid feedback")
        repo, _, _ = services()
        if repo.get_candidate(body.track_id) is None:
            raise HTTPException(404, "Track not found")
        repo.record_feedback(body.model_dump())
        return {"status": "recorded"}

    @app.get("/v1/profiles/{profile_id}")
    def profile(profile_id: str):
        repo, _, _ = services()
        return repo.get_profile(profile_id)

    @app.delete("/v1/profiles/{profile_id}", status_code=204)
    def delete_profile(profile_id: str):
        repo, _, _ = services()
        repo.delete_profile(profile_id)

    @app.delete("/v1/tracks/{track_id}", status_code=204)
    def delete_track(track_id: str):
        track_metadata(track_id)
        repo, _, _ = services()
        repo.delete_track(track_id)

    dashboard_build = Path(__file__).resolve().parents[2] / "dashboard" / "dist"
    if dashboard_build.is_dir():
        app.mount("/", StaticFiles(directory=dashboard_build, html=True), name="dashboard")

    return app


app = create_app()
