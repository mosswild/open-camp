#!/usr/bin/env python3
"""
open-camp: Studio Server (FastAPI + Uvicorn + SQLite + In-App Scheduler + LAN Sync).
Supports both root (/) and subpath (/open-camp/) reverse-proxy routing.
"""

import asyncio
import json
import logging
import os
import sqlite3
import threading
import time
import uuid
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from pydantic import BaseModel, Field

import scraper as sc

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%H:%M:%S",
)
logger = logging.getLogger("open-camp.server")

ROOT_DIR = os.path.dirname(os.path.abspath(__file__))
SUBPATH_PREFIX = "/open-camp"


class ScrapeRunRequest(BaseModel):
    source: str = Field(default="musicbrainz", description="musicbrainz | ccbc | enrich | tags | url | artist")
    tags: Optional[List[str]] = None
    licenses: Optional[List[str]] = None
    limit: Optional[int] = None
    delay: Optional[float] = None
    url: Optional[str] = None
    artist_url: Optional[str] = None
    push: Optional[bool] = None


class BandcampImportRequest(BaseModel):
    url: str
    playlist_name: Optional[str] = None


class ScraperJobPayload(BaseModel):
    name: str = Field(default="New Scrape Job")
    source: str = Field(default="musicbrainz", description="musicbrainz | ccbc | enrich | tags")
    tags: List[str] = Field(default_factory=list)
    licenses: List[str] = Field(default_factory=list)
    limit: Optional[int] = 250
    interval_hours: int = 24
    schedule_time: str = "03:00"
    enabled: bool = True
    auto_push_github: bool = True


class ScraperConfigUpdate(BaseModel):
    priority_tags: Optional[List[str]] = None
    target_licenses: Optional[List[str]] = None
    limit: Optional[int] = None
    delay: Optional[float] = None
    schedule_enabled: Optional[bool] = None
    schedule_interval_hours: Optional[int] = None
    schedule_time: Optional[str] = None
    auto_push_github: Optional[bool] = None
    bandcamp_username: Optional[str] = None
    jobs: Optional[List[Dict[str, Any]]] = None


class PlaylistMergeRequest(BaseModel):
    playlists: List[Dict[str, Any]] = Field(default_factory=list)


class ScrapeState:
    """Thread-safe background scrape state and scheduler coordination."""

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.running: bool = False
        self.stop_requested: bool = False
        self.current_focus: str = ""
        self.evaluated_count: int = 0
        self.saved_count: int = 0
        self.recent_log: str = ""
        self.last_run_at: str = ""
        self.next_run_at: str = ""
        self.last_github_push_status: str = ""
        self.thread: Optional[threading.Thread] = None

    def to_dict(self) -> Dict[str, Any]:
        with self.lock:
            return {
                "running": self.running,
                "current_focus": self.current_focus,
                "evaluated_count": self.evaluated_count,
                "saved_count": self.saved_count,
                "recent_log": self.recent_log,
                "last_run_at": self.last_run_at,
                "next_run_at": self.next_run_at,
                "last_github_push_status": self.last_github_push_status,
            }


scrape_state = ScrapeState()


def compute_next_run(cfg: Dict[str, Any]) -> str:
    """Compute next ISO UTC timestamp when schedule_enabled is True."""
    if not cfg.get("schedule_enabled", cfg.get("enabled")):
        return ""
    interval_h = max(1, int(cfg.get("schedule_interval_hours", cfg.get("interval_hours", 24)) or 24))
    now = datetime.now(timezone.utc)
    sched_time = str(cfg.get("schedule_time") or "03:00").strip()
    try:
        hh, mm = [int(x) for x in sched_time.split(":", 1)]
        candidate = now.replace(hour=hh % 24, minute=mm % 60, second=0, microsecond=0)
        if candidate <= now:
            candidate += timedelta(hours=interval_h)
        return candidate.strftime("%Y-%m-%dT%H:%M:%SZ")
    except Exception:
        return (now + timedelta(hours=interval_h)).strftime("%Y-%m-%dT%H:%M:%SZ")


def ensure_jobs_in_config(cfg: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Ensure cfg['jobs'] exists, seeding a default job from legacy config fields if needed."""
    jobs = cfg.get("jobs")
    if isinstance(jobs, list) and len(jobs) > 0:
        return jobs
    default_job = {
        "id": f"job_{uuid.uuid4().hex[:8]}",
        "name": "MusicBrainz CC Discovery",
        "source": str(cfg.get("schedule_source") or "musicbrainz"),
        "tags": list(cfg.get("priority_tags") or []),
        "licenses": list(cfg.get("target_licenses") or []),
        "limit": cfg.get("limit", 250),
        "interval_hours": int(cfg.get("schedule_interval_hours", 24) or 24),
        "schedule_time": str(cfg.get("schedule_time") or "03:00"),
        "enabled": bool(cfg.get("schedule_enabled", True)),
        "auto_push_github": bool(cfg.get("auto_push_github", True)),
        "last_run_at": "",
        "next_run_at": compute_next_run(cfg),
    }
    cfg["jobs"] = [default_job]
    sc.save_scraper_config(cfg)
    return cfg["jobs"]


def _progress_callback(payload: Dict[str, Any]) -> None:
    with scrape_state.lock:
        focus = payload.get("current_focus") or payload.get("focus") or ""
        if focus:
            scrape_state.current_focus = str(focus)
        if "evaluated_count" in payload or "evaluated" in payload:
            scrape_state.evaluated_count = int(payload.get("evaluated_count", payload.get("evaluated", 0)))
        if "saved_count" in payload or "saved" in payload:
            scrape_state.saved_count = int(payload.get("saved_count", payload.get("saved", 0)))
        msg = payload.get("last_log") or payload.get("message")
        if msg:
            scrape_state.recent_log = str(msg)


def start_background_scrape(req: ScrapeRunRequest, job_id: Optional[str] = None) -> bool:
    """Launch a background scrape thread if one is not already running."""
    with scrape_state.lock:
        if scrape_state.running:
            return False
        scrape_state.running = True
        scrape_state.stop_requested = False
        scrape_state.current_focus = req.source
        scrape_state.evaluated_count = 0
        scrape_state.saved_count = 0
        scrape_state.recent_log = "Starting scrape..."

    def _worker() -> None:
        cfg = sc.load_scraper_config()
        tags = req.tags if req.tags is not None else cfg.get("priority_tags", [])
        licenses = req.licenses if req.licenses is not None else cfg.get("target_licenses", sc.ALL_CC_LICENSES)
        limit = req.limit if req.limit is not None else int(cfg.get("limit", 250))
        delay = req.delay if req.delay is not None else float(cfg.get("delay", 1.5))
        should_push = req.push if req.push is not None else bool(cfg.get("auto_push_github", True))

        bot = sc.BandcampScraper(
            delay=delay,
            target_licenses=licenses,
            stop_check=lambda: scrape_state.stop_requested,
            progress_cb=_progress_callback,
        )
        try:
            if req.url:
                url_low = req.url.lower()
                if "/album/" in url_low or "/track/" in url_low:
                    bot.process_release_url(req.url, force=True)
                else:
                    bot.scrape_artist(req.url, limit=limit)
            elif req.artist_url:
                bot.scrape_artist(req.artist_url, limit=limit)
            elif req.source == "ccbc":
                bot.seed_from_ccbc(limit=req.limit, priority_tags=tags or None)
            elif req.source == "enrich":
                bot.enrich_missing_metadata(limit=limit)
            elif req.source == "tags":
                bot.scrape_priority_tags(tags, limit=limit)
            else:
                bot.seed_from_musicbrainz(limit=limit, tags=tags or None)

            sc.export_catalog_json(bot.db_path)
            if should_push and not scrape_state.stop_requested:
                push_res = sc.push_catalog_to_github()
                with scrape_state.lock:
                    scrape_state.last_github_push_status = str(push_res.get("message") or push_res.get("status") or "")
        except Exception as exc:
            logger.exception("Background scrape failed: %s", exc)
            with scrape_state.lock:
                scrape_state.recent_log = f"Error: {exc}"
        finally:
            now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            latest_cfg = sc.load_scraper_config()
            if job_id:
                jobs = ensure_jobs_in_config(latest_cfg)
                for j in jobs:
                    if j.get("id") == job_id:
                        j["last_run_at"] = now_iso
                        j["next_run_at"] = compute_next_run(j)
                        break
                sc.save_scraper_config(latest_cfg)
            with scrape_state.lock:
                scrape_state.running = False
                scrape_state.stop_requested = False
                scrape_state.last_run_at = now_iso
                scrape_state.next_run_at = compute_next_run(latest_cfg)

    t = threading.Thread(target=_worker, daemon=True, name="opencamp-scraper")
    scrape_state.thread = t
    t.start()
    return True


def read_playlists_from_db(db_path: Optional[str] = None) -> List[Dict[str, Any]]:
    """Read all playlists and their items from SQLite in frontend schema format."""
    path = sc.init_db(db_path)
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    try:
        pl_rows = conn.execute(
            "SELECT id, name, is_pinned, is_archived, bandcamp_url, updated_at FROM playlists ORDER BY (id = 'default') DESC, is_pinned DESC, name ASC"
        ).fetchall()
        playlists: List[Dict[str, Any]] = []
        for pl in pl_rows:
            items = conn.execute(
                """
                SELECT item_type, album_url, album_title, track_title, artist,
                       license_type, license_version, license_url, custom_credit_note,
                       note, used_in_cut, timestamp, edited, added_at
                FROM playlist_items
                WHERE playlist_id = ?
                ORDER BY id ASC
                """,
                (pl["id"],),
            ).fetchall()
            playlists.append(
                {
                    "id": pl["id"],
                    "name": pl["name"],
                    "isPinned": bool(pl["is_pinned"]),
                    "isArchived": bool(pl["is_archived"]),
                    "bandcampUrl": pl["bandcamp_url"] or "",
                    "updatedAt": pl["updated_at"] or "",
                    "tracks": [
                        {
                            "itemType": it["item_type"] or "track",
                            "albumUrl": it["album_url"],
                            "albumTitle": it["album_title"] or "",
                            "trackTitle": it["track_title"] or "",
                            "artist": it["artist"] or "",
                            "licenseType": it["license_type"] or "",
                            "licenseVersion": it["license_version"] or "",
                            "licenseUrl": it["license_url"] or "",
                            "customCreditNote": it["custom_credit_note"] or "",
                            "note": it["note"] or "",
                            "usedInCut": bool(it["used_in_cut"]),
                            "timestamp": it["timestamp"] or "",
                            "edited": bool(it["edited"]),
                            "addedAt": it["added_at"] or "",
                        }
                        for it in items
                    ],
                }
            )
        return playlists
    finally:
        conn.close()


def merge_playlists_into_db(incoming: List[Dict[str, Any]], db_path: Optional[str] = None) -> List[Dict[str, Any]]:
    """
    Merge incoming playlists/items into SQLite by id (or case-insensitive name),
    preserving existing usedInCut, note, and timestamp fields on existing items.
    """
    path = sc.init_db(db_path)
    now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    try:
        with conn:
            existing_rows = conn.execute("SELECT id, name FROM playlists").fetchall()
            by_id = {r["id"]: r["id"] for r in existing_rows}
            by_name = {r["name"].strip().lower(): r["id"] for r in existing_rows}

            for pl in incoming:
                raw_name = str(pl.get("name") or "").strip() or "Untitled Playlist"
                raw_id = str(pl.get("id") or "").strip()
                target_id = None
                if raw_id and raw_id in by_id:
                    target_id = by_id[raw_id]
                elif raw_name.lower() in by_name:
                    target_id = by_name[raw_name.lower()]
                else:
                    target_id = raw_id or f"pl_{uuid.uuid4().hex[:12]}"
                    conn.execute(
                        """
                        INSERT INTO playlists (id, name, is_pinned, is_archived, bandcamp_url, updated_at)
                        VALUES (?, ?, ?, ?, ?, ?)
                        """,
                        (
                            target_id,
                            raw_name,
                            1 if pl.get("isPinned") else 0,
                            1 if pl.get("isArchived") else 0,
                            str(pl.get("bandcampUrl") or ""),
                            str(pl.get("updatedAt") or now_iso),
                        ),
                    )
                    by_id[target_id] = target_id
                    by_name[raw_name.lower()] = target_id

                for tr in pl.get("tracks") or []:
                    album_url = sc.normalize_bandcamp_url(str(tr.get("albumUrl") or ""))
                    if not album_url:
                        continue
                    track_title = str(tr.get("trackTitle") or "")
                    conn.execute(
                        """
                        INSERT OR IGNORE INTO playlist_items (
                            playlist_id, item_type, album_url, album_title, track_title,
                            artist, license_type, license_version, license_url,
                            custom_credit_note, note, used_in_cut, timestamp, edited, added_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            target_id,
                            str(tr.get("itemType") or "track"),
                            album_url,
                            str(tr.get("albumTitle") or ""),
                            track_title,
                            str(tr.get("artist") or ""),
                            str(tr.get("licenseType") or ""),
                            str(tr.get("licenseVersion") or ""),
                            str(tr.get("licenseUrl") or ""),
                            str(tr.get("customCreditNote") or ""),
                            str(tr.get("note") or ""),
                            1 if tr.get("usedInCut") else 0,
                            str(tr.get("timestamp") or ""),
                            1 if tr.get("edited", True) else 0,
                            str(tr.get("addedAt") or now_iso),
                        ),
                    )
    finally:
        conn.close()
    return read_playlists_from_db(path)


async def _scheduler_loop() -> None:
    """In-container background scheduler polling every 30s across configured jobs."""
    while True:
        try:
            await asyncio.sleep(30)
            with scrape_state.lock:
                if scrape_state.running:
                    continue
            cfg = sc.load_scraper_config()
            jobs = ensure_jobs_in_config(cfg)
            now_utc = datetime.now(timezone.utc)
            for job in jobs:
                if not job.get("enabled"):
                    continue
                next_at = job.get("next_run_at") or compute_next_run(job)
                if not next_at:
                    continue
                due_dt = datetime.fromisoformat(next_at.replace("Z", "+00:00"))
                if now_utc >= due_dt:
                    logger.info("Scheduled job '%s' (%s) triggered", job.get("name"), job.get("id"))
                    start_background_scrape(
                        ScrapeRunRequest(
                            source=str(job.get("source") or "musicbrainz"),
                            tags=job.get("tags") or None,
                            licenses=job.get("licenses") or None,
                            limit=job.get("limit"),
                            push=job.get("auto_push_github"),
                        ),
                        job_id=job.get("id"),
                    )
                    break
        except asyncio.CancelledError:
            break
        except Exception as exc:
            logger.warning("Scheduler tick error: %s", exc)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    sc.init_db()
    cfg = sc.load_scraper_config()
    with scrape_state.lock:
        scrape_state.next_run_at = compute_next_run(cfg)
    task = asyncio.create_task(_scheduler_loop())
    try:
        yield
    finally:
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass


app = FastAPI(title="open-camp Studio Server", lifespan=lifespan)


@app.middleware("http")
async def subpath_and_cache_middleware(request: Request, call_next):
    path = request.scope.get("path", "")
    if path == SUBPATH_PREFIX:
        request.scope["path"] = "/"
    elif path.startswith(SUBPATH_PREFIX + "/"):
        request.scope["path"] = path[len(SUBPATH_PREFIX):]

    response: Response = await call_next(request)
    req_path = request.scope.get("path", "")
    if req_path == "/" or req_path.endswith((".html", ".js", ".css")):
        response.headers["Cache-Control"] = "no-cache"
    return response


@app.get("/api/health")
def api_health() -> Dict[str, Any]:
    return {"ok": True, "mode": "studio", "db_path": sc.get_db_path()}


@app.get("/api/catalog")
def api_catalog() -> List[Dict[str, Any]]:
    return sc.get_all_albums()


@app.get("/api/playlists")
def api_get_playlists() -> List[Dict[str, Any]]:
    return read_playlists_from_db()


@app.post("/api/playlists/merge")
def api_merge_playlists(payload: PlaylistMergeRequest) -> Dict[str, Any]:
    merged = merge_playlists_into_db(payload.playlists)
    return {"ok": True, "playlists": merged}


@app.get("/api/scraper/config")
def api_get_scraper_config() -> Dict[str, Any]:
    return sc.load_scraper_config()


@app.post("/api/scraper/config")
def api_save_scraper_config(payload: ScraperConfigUpdate) -> Dict[str, Any]:
    cfg = sc.load_scraper_config()
    updates = payload.model_dump(exclude_none=True)
    cfg.update(updates)
    saved = sc.save_scraper_config(cfg)
    with scrape_state.lock:
        scrape_state.next_run_at = compute_next_run(saved)
    return saved


@app.get("/api/scraper/jobs")
def api_list_jobs() -> Dict[str, Any]:
    cfg = sc.load_scraper_config()
    return {"jobs": ensure_jobs_in_config(cfg)}


@app.post("/api/scraper/jobs")
def api_create_job(payload: ScraperJobPayload) -> Dict[str, Any]:
    cfg = sc.load_scraper_config()
    jobs = ensure_jobs_in_config(cfg)
    job = payload.model_dump()
    job["id"] = f"job_{uuid.uuid4().hex[:8]}"
    job["last_run_at"] = ""
    job["next_run_at"] = compute_next_run(job)
    jobs.append(job)
    cfg["jobs"] = jobs
    sc.save_scraper_config(cfg)
    return {"ok": True, "job": job, "jobs": jobs}


@app.put("/api/scraper/jobs/{job_id}")
def api_update_job(job_id: str, payload: ScraperJobPayload) -> Dict[str, Any]:
    cfg = sc.load_scraper_config()
    jobs = ensure_jobs_in_config(cfg)
    for idx, existing in enumerate(jobs):
        if existing.get("id") == job_id:
            updated = payload.model_dump()
            updated["id"] = job_id
            updated["last_run_at"] = existing.get("last_run_at", "")
            updated["next_run_at"] = compute_next_run(updated)
            jobs[idx] = updated
            cfg["jobs"] = jobs
            sc.save_scraper_config(cfg)
            return {"ok": True, "job": updated, "jobs": jobs}
    raise HTTPException(status_code=404, detail="Job not found")


@app.delete("/api/scraper/jobs/{job_id}")
def api_delete_job(job_id: str) -> Dict[str, Any]:
    cfg = sc.load_scraper_config()
    jobs = ensure_jobs_in_config(cfg)
    filtered = [j for j in jobs if j.get("id") != job_id]
    if len(filtered) == len(jobs):
        raise HTTPException(status_code=404, detail="Job not found")
    cfg["jobs"] = filtered
    sc.save_scraper_config(cfg)
    return {"ok": True, "jobs": filtered}


@app.post("/api/scraper/jobs/{job_id}/run")
def api_run_job(job_id: str) -> Dict[str, Any]:
    cfg = sc.load_scraper_config()
    jobs = ensure_jobs_in_config(cfg)
    job = next((j for j in jobs if j.get("id") == job_id), None)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")
    started = start_background_scrape(
        ScrapeRunRequest(
            source=str(job.get("source") or "musicbrainz"),
            tags=job.get("tags") or None,
            licenses=job.get("licenses") or None,
            limit=job.get("limit"),
            push=job.get("auto_push_github"),
        ),
        job_id=job_id,
    )
    if not started:
        raise HTTPException(status_code=409, detail="A scrape is already running.")
    return {"ok": True, "status": "started", "job_id": job_id}


@app.get("/api/scraper/status")
def api_scraper_status() -> Dict[str, Any]:
    return scrape_state.to_dict()


@app.post("/api/scraper/run")
def api_scraper_run(payload: ScrapeRunRequest) -> Dict[str, Any]:
    started = start_background_scrape(payload)
    if not started:
        raise HTTPException(status_code=409, detail="A scrape is already running.")
    return {"ok": True, "status": "started"}


@app.post("/api/scraper/stop")
def api_scraper_stop() -> Dict[str, Any]:
    with scrape_state.lock:
        scrape_state.stop_requested = True
    return {"ok": True, "status": "stopping"}


@app.post("/api/scraper/push")
def api_scraper_push() -> Dict[str, Any]:
    sc.export_catalog_json()
    res = sc.push_catalog_to_github()
    with scrape_state.lock:
        scrape_state.last_github_push_status = str(res.get("message") or res.get("status") or "")
    return res


@app.post("/api/bandcamp/import")
def api_bandcamp_import(payload: BandcampImportRequest) -> Dict[str, Any]:
    bot = sc.BandcampScraper()
    res = bot.import_bandcamp_playlist_or_wishlist(payload.url, playlist_name=payload.playlist_name)
    if not res.get("ok"):
        raise HTTPException(status_code=400, detail=res.get("message", "Import failed"))
    return res


@app.get("/sync", response_class=HTMLResponse)
def sync_bridge(return_url: str = "") -> str:
    """1-tap LAN sync bridge: decodes #data=... client-side, POSTs to /api/playlists/merge, redirects back."""
    return """<!DOCTYPE html>
<html lang="en">
<head><meta charset="utf-8"><title>open-camp LAN Sync</title></head>
<body style="font-family:system-ui;background:#141615;color:#ecece8;padding:2rem;">
  <p id="status">Syncing playlists with open-camp Studio Server…</p>
  <script>
    (async () => {
      const params = new URLSearchParams(location.search);
      const ret = params.get("return") || "/";
      const match = location.hash.match(/(?:^#|&)data=([^&]+)/);
      const rawData = match ? decodeURIComponent(match[1]) : "";
      let incoming = [];
      if (rawData) {
        try {
          incoming = JSON.parse(decodeURIComponent(escape(atob(rawData))));
        } catch (e) {
          document.getElementById("status").textContent = "Failed to decode sync payload: " + e.message;
          return;
        }
      }
      const res = await fetch("./api/playlists/merge", {
        method: "POST",
        headers: {"Content-Type": "application/json"},
        body: JSON.stringify({ playlists: Array.isArray(incoming) ? incoming : [] })
      });
      const json = await res.json();
      const encoded = btoa(unescape(encodeURIComponent(JSON.stringify(json.playlists || []))));
      location.href = ret + "#sync_result=" + encodeURIComponent(encoded);
    })();
  </script>
</body>
</html>"""


@app.get("/data/{filename}")
def serve_data_file(filename: str):
    if not (
        filename == "catalog.json"
        or filename == "catalog_manifest.json"
        or (filename.startswith("catalog_") and filename.endswith(".json") and "/" not in filename)
    ):
        raise HTTPException(status_code=404, detail="Not found")
    for base_dir in (sc.DEFAULT_DATA_DIR, os.path.join(ROOT_DIR, "data")):
        candidate = os.path.join(base_dir, filename)
        if os.path.isfile(candidate):
            return FileResponse(candidate, media_type="application/json")
    if filename == "catalog.json":
        return JSONResponse(sc.get_all_albums())
    raise HTTPException(status_code=404, detail="Not found")


@app.get("/")
def serve_index():
    return FileResponse(os.path.join(ROOT_DIR, "index.html"), media_type="text/html")


@app.get("/{file_path:path}")
def serve_static(file_path: str):
    allowed = {"index.html", "app.js", "style.css", "manifest.json"}
    clean = file_path.lstrip("/")
    if clean in allowed:
        full = os.path.join(ROOT_DIR, clean)
        if os.path.isfile(full):
            return FileResponse(full)
    raise HTTPException(status_code=404, detail="Not found")
