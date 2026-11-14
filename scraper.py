#!/usr/bin/env python3
"""
open-camp: Targeted Bandcamp Creative Commons Scraper, SQLite Manager & GitHub Exporter.
"""

import argparse
import base64
import html as html_lib
import json
import logging
import os
import re
import sqlite3
import sys
import time
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional, Set, Tuple
from urllib.parse import urljoin, urlparse, urlunparse

import requests
from bs4 import BeautifulSoup
from py_bandcamp import BandCamp, BandcampAlbum, set_session as pybc_set_session

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%H:%M:%S",
)
logger = logging.getLogger("open-camp.scraper")

ROOT_DIR = os.path.dirname(os.path.abspath(__file__))
DEFAULT_DATA_DIR = os.environ.get("DATA_DIR", os.path.join(ROOT_DIR, "data"))
REPO_DATA_DIR = os.path.join(ROOT_DIR, "data")

USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36"
)

ALL_CC_LICENSES = [
    "CC0",
    "CC BY",
    "CC BY-SA",
    "CC BY-ND",
    "CC BY-NC",
    "CC BY-NC-SA",
    "CC BY-NC-ND",
]

LICENSE_TAG_SEEDS = ["cc0", "public-domain", "creative-commons", "by", "royalty-free"]

CC_URL_MAP = {
    "by": "CC BY",
    "by-sa": "CC BY-SA",
    "by-nd": "CC BY-ND",
    "by-nc": "CC BY-NC",
    "by-nc-sa": "CC BY-NC-SA",
    "by-nc-nd": "CC BY-NC-ND",
}


def get_db_path(data_dir: Optional[str] = None) -> str:
    d = data_dir or os.environ.get("DATA_DIR", DEFAULT_DATA_DIR)
    os.makedirs(d, exist_ok=True)
    return os.path.join(d, "opencamp.db")


def get_config_path(data_dir: Optional[str] = None) -> str:
    d = data_dir or os.environ.get("DATA_DIR", DEFAULT_DATA_DIR)
    os.makedirs(d, exist_ok=True)
    runtime_cfg = os.path.join(d, "scraper_config.json")
    repo_cfg = os.path.join(REPO_DATA_DIR, "scraper_config.json")
    if not os.path.exists(runtime_cfg) and os.path.exists(repo_cfg):
        try:
            with open(repo_cfg, "r", encoding="utf-8") as f:
                data = f.read()
            with open(runtime_cfg, "w", encoding="utf-8") as f:
                f.write(data)
        except OSError:
            return repo_cfg
    return runtime_cfg if os.path.exists(runtime_cfg) else repo_cfg


def get_catalog_paths(data_dir: Optional[str] = None) -> List[str]:
    """Return all catalog.json locations to keep in sync (repo data/ and DATA_DIR)."""
    paths = []
    os.makedirs(REPO_DATA_DIR, exist_ok=True)
    repo_cat = os.path.join(REPO_DATA_DIR, "catalog.json")
    paths.append(repo_cat)
    d = data_dir or os.environ.get("DATA_DIR", DEFAULT_DATA_DIR)
    if os.path.abspath(d) != os.path.abspath(REPO_DATA_DIR):
        os.makedirs(d, exist_ok=True)
        paths.append(os.path.join(d, "catalog.json"))
    return paths


def load_scraper_config(data_dir: Optional[str] = None) -> Dict[str, Any]:
    default_cfg: Dict[str, Any] = {
        "priority_tags": ["folk", "acoustic", "instrumental", "ambient", "chillhop", "downtempo"],
        "target_licenses": ["CC0", "CC BY", "CC BY-NC", "CC BY-SA", "CC BY-NC-SA"],
        "limit": 250,
        "delay": 1.5,
        "schedule_enabled": True,
        "schedule_interval_hours": 24,
        "schedule_time": "03:00",
        "auto_push_github": True,
        "bandcamp_username": "",
    }
    cfg_path = get_config_path(data_dir)
    if os.path.exists(cfg_path):
        try:
            with open(cfg_path, "r", encoding="utf-8") as f:
                loaded = json.load(f)
            if "local_limit" in loaded and "limit" not in loaded:
                loaded["limit"] = loaded["local_limit"]
            default_cfg.update(loaded)
        except Exception as exc:
            logger.warning("Failed to read %s (%s); using defaults.", cfg_path, exc)
    return default_cfg


def save_scraper_config(cfg: Dict[str, Any], data_dir: Optional[str] = None) -> Dict[str, Any]:
    merged = load_scraper_config(data_dir)
    merged.update(cfg)
    cfg_path = get_config_path(data_dir)
    with open(cfg_path, "w", encoding="utf-8") as f:
        json.dump(merged, f, indent=2)
    # Also mirror to repo data/scraper_config.json if writable
    repo_cfg = os.path.join(REPO_DATA_DIR, "scraper_config.json")
    if os.path.abspath(cfg_path) != os.path.abspath(repo_cfg):
        try:
            with open(repo_cfg, "w", encoding="utf-8") as f:
                json.dump(merged, f, indent=2)
        except OSError:
            pass
    return merged


def normalize_bandcamp_url(url: str) -> str:
    """Strip query params/fragments and normalize scheme/trailing slash."""
    if not url:
        return ""
    parsed = urlparse(url.strip())
    scheme = "https"
    netloc = parsed.netloc.lower()
    path = re.sub(r"/+$", "", parsed.path)
    if not netloc or not path:
        return ""
    return urlunparse((scheme, netloc, path, "", "", ""))


def init_db(db_path: Optional[str] = None) -> str:
    """Initialize SQLite tables for albums, seen_urls, playlists, and playlist_items."""
    path = db_path or get_db_path()
    conn = sqlite3.connect(path)
    try:
        with conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS albums (
                    album_url TEXT PRIMARY KEY,
                    title TEXT NOT NULL,
                    artist TEXT NOT NULL,
                    embed_id TEXT DEFAULT '',
                    cover_url TEXT DEFAULT '',
                    tags TEXT DEFAULT '[]',
                    minimum_price REAL DEFAULT 0.0,
                    release_date TEXT DEFAULT '',
                    scraped_at TEXT NOT NULL,
                    tracks TEXT DEFAULT '[]',
                    license_type TEXT NOT NULL,
                    license_version TEXT DEFAULT '',
                    license_url TEXT DEFAULT '',
                    custom_credit_note TEXT DEFAULT ''
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS seen_urls (
                    album_url TEXT PRIMARY KEY,
                    status TEXT NOT NULL,
                    checked_at TEXT NOT NULL
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS playlists (
                    id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    is_pinned INTEGER DEFAULT 0,
                    is_archived INTEGER DEFAULT 0,
                    bandcamp_url TEXT DEFAULT '',
                    updated_at TEXT NOT NULL
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS playlist_items (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    playlist_id TEXT NOT NULL,
                    item_type TEXT DEFAULT 'track',
                    album_url TEXT NOT NULL,
                    album_title TEXT DEFAULT '',
                    track_title TEXT DEFAULT '',
                    artist TEXT DEFAULT '',
                    license_type TEXT DEFAULT '',
                    license_version TEXT DEFAULT '',
                    license_url TEXT DEFAULT '',
                    custom_credit_note TEXT DEFAULT '',
                    note TEXT DEFAULT '',
                    used_in_cut INTEGER DEFAULT 0,
                    timestamp TEXT DEFAULT '',
                    edited INTEGER DEFAULT 1,
                    added_at TEXT NOT NULL,
                    UNIQUE(playlist_id, album_url, track_title),
                    FOREIGN KEY(playlist_id) REFERENCES playlists(id) ON DELETE CASCADE
                )
                """
            )
            conn.execute("CREATE INDEX IF NOT EXISTS idx_albums_url ON albums(album_url)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_albums_scraped ON albums(scraped_at DESC)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_albums_artist ON albums(artist)")
            now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            conn.execute(
                """
                INSERT OR IGNORE INTO playlists (id, name, is_pinned, is_archived, bandcamp_url, updated_at)
                VALUES ('default', 'General Stash', 1, 0, '', ?)
                """,
                (now_iso,),
            )
    finally:
        conn.close()

    bootstrap_db_from_catalog(path)
    return path


def bootstrap_db_from_catalog(db_path: Optional[str] = None) -> int:
    """Stateless bootstrap: upsert any existing data/catalog.json records into SQLite."""
    path = db_path or get_db_path()
    catalog_file = None
    for candidate in get_catalog_paths():
        if os.path.exists(candidate):
            catalog_file = candidate
            break
    if not catalog_file:
        return 0

    try:
        with open(catalog_file, "r", encoding="utf-8") as f:
            items = json.load(f)
        if not isinstance(items, list):
            return 0
    except Exception as exc:
        logger.warning("Could not bootstrap from %s: %s", catalog_file, exc)
        return 0

    inserted = 0
    conn = sqlite3.connect(path)
    try:
        with conn:
            for item in items:
                album_url = normalize_bandcamp_url(item.get("album_url", ""))
                if not album_url:
                    continue
                scraped_at = item.get("scraped_at") or datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
                cur = conn.execute(
                    """
                    INSERT OR IGNORE INTO albums (
                        album_url, title, artist, embed_id, cover_url, tags,
                        minimum_price, release_date, scraped_at, tracks,
                        license_type, license_version, license_url, custom_credit_note
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        album_url,
                        item.get("title", "Untitled"),
                        item.get("artist", "Unknown Artist"),
                        str(item.get("embed_id", "")),
                        item.get("cover_url", ""),
                        json.dumps(item.get("tags", []), ensure_ascii=False),
                        float(item.get("minimum_price", 0.0) or 0.0),
                        item.get("release_date", ""),
                        scraped_at,
                        json.dumps(item.get("tracks", []), ensure_ascii=False),
                        item.get("license_type", "CC BY"),
                        str(item.get("license_version", "")),
                        item.get("license_url", ""),
                        item.get("custom_credit_note", ""),
                    ),
                )
                if cur.rowcount > 0:
                    inserted += 1
                conn.execute(
                    """
                    INSERT OR IGNORE INTO seen_urls (album_url, status, checked_at)
                    VALUES (?, 'saved', ?)
                    """,
                    (album_url, scraped_at),
                )
    finally:
        conn.close()
    return inserted


def get_all_albums(db_path: Optional[str] = None) -> List[Dict[str, Any]]:
    path = db_path or get_db_path()
    if not os.path.exists(path):
        init_db(path)
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    try:
        rows = conn.execute(
            "SELECT * FROM albums ORDER BY scraped_at DESC, release_date DESC"
        ).fetchall()
        albums = []
        for r in rows:
            try:
                tags = json.loads(r["tags"] or "[]")
            except Exception:
                tags = []
            try:
                tracks = json.loads(r["tracks"] or "[]")
            except Exception:
                tracks = []
            albums.append(
                {
                    "album_url": r["album_url"],
                    "title": r["title"],
                    "artist": r["artist"],
                    "embed_id": r["embed_id"],
                    "cover_url": r["cover_url"],
                    "tags": tags,
                    "minimum_price": r["minimum_price"],
                    "release_date": r["release_date"],
                    "scraped_at": r["scraped_at"],
                    "tracks": tracks,
                    "license_type": r["license_type"],
                    "license_version": r["license_version"],
                    "license_url": r["license_url"],
                    "custom_credit_note": r["custom_credit_note"],
                }
            )
        return albums
    finally:
        conn.close()


def export_catalog_json(db_path: Optional[str] = None, data_dir: Optional[str] = None) -> int:
    """Export all indexed albums in SQLite to minified data/catalog.json."""
    albums = get_all_albums(db_path)
    payload = json.dumps(albums, ensure_ascii=False, separators=(",", ":"))
    for out_path in get_catalog_paths(data_dir):
        try:
            with open(out_path, "w", encoding="utf-8") as f:
                f.write(payload)
        except OSError as exc:
            logger.warning("Could not write catalog to %s: %s", out_path, exc)
    logger.info("Exported %d albums to minified catalog.json", len(albums))
    return len(albums)


def push_catalog_to_github(
    data_dir: Optional[str] = None,
    github_token: Optional[str] = None,
    github_repo: Optional[str] = None,
) -> Dict[str, Any]:
    """Push minified data/catalog.json to GitHub via the GitHub Contents REST API."""
    token = (github_token or os.environ.get("GITHUB_TOKEN") or "").strip()
    repo = (github_repo or os.environ.get("GITHUB_REPO") or "mosswild/open-camp").strip()
    if not token:
        return {
            "ok": False,
            "status": "skipped",
            "message": "GITHUB_TOKEN not configured; skipped GitHub push.",
        }

    catalog_paths = get_catalog_paths(data_dir)
    cat_file = next((p for p in catalog_paths if os.path.exists(p)), None)
    if not cat_file:
        export_catalog_json(data_dir=data_dir)
        cat_file = catalog_paths[0]

    with open(cat_file, "rb") as f:
        raw_bytes = f.read()
    encoded_content = base64.b64encode(raw_bytes).decode("ascii")

    api_url = f"https://api.github.com/repos/{repo}/contents/data/catalog.json"
    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "open-camp-scraper",
    }

    try:
        get_resp = requests.get(api_url, headers=headers, timeout=20)
        sha = None
        if get_resp.status_code == 200:
            sha = get_resp.json().get("sha")
        elif get_resp.status_code != 404:
            return {
                "ok": False,
                "status": "error",
                "message": f"GitHub GET failed ({get_resp.status_code}): {get_resp.text[:200]}",
            }

        body: Dict[str, Any] = {
            "message": f"chore(catalog): update catalog.json ({datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M UTC')})",
            "content": encoded_content,
        }
        if sha:
            body["sha"] = sha

        put_resp = requests.put(api_url, headers=headers, json=body, timeout=30)
        if put_resp.status_code in (200, 201):
            commit_sha = put_resp.json().get("commit", {}).get("sha", "")[:7]
            msg = f"Pushed data/catalog.json to {repo} ({commit_sha})"
            logger.info(msg)
            return {"ok": True, "status": "pushed", "message": msg, "commit": commit_sha}
        return {
            "ok": False,
            "status": "error",
            "message": f"GitHub PUT failed ({put_resp.status_code}): {put_resp.text[:200]}",
        }
    except Exception as exc:
        logger.error("GitHub push error: %s", exc)
        return {"ok": False, "status": "error", "message": str(exc)}


def parse_bandcamp_date(date_str: Optional[str]) -> str:
    """Convert Bandcamp date strings (e.g. '12 Nov 2024 00:00:00 GMT' or '20240501') to YYYY-MM-DD."""
    if not date_str:
        return ""
    s = str(date_str).strip()
    for fmt in (
        "%d %b %Y %H:%M:%S %Z",
        "%d %b %Y %H:%M:%S",
        "%Y-%m-%dT%H:%M:%SZ",
        "%Y-%m-%d",
        "%Y%m%d",
    ):
        try:
            dt = datetime.strptime(s, fmt)
            return dt.strftime("%Y-%m-%d")
        except ValueError:
            continue
    m = re.search(r"(\d{1,2}\s+[A-Za-z]{3}\s+\d{4})", s)
    if m:
        try:
            return datetime.strptime(m.group(1), "%d %b %Y").strftime("%Y-%m-%d")
        except ValueError:
            pass
    return ""


def detect_license(
    soup: BeautifulSoup,
    ld_json: Dict[str, Any],
    tags: List[str],
    description_text: str,
    current: Dict[str, Any] = None,
) -> Optional[Tuple[str, str, str]]:
    """
    Determine (license_type, license_version, license_url) for a Bandcamp page.
    Returns None if the release is All Rights Reserved with no CC0/Public Domain declaration.
    """
    tags_lower = {t.lower().strip() for t in tags}
    desc_lower = (description_text or "").lower()
    current = current or {}

    # 1. Explicit CC0 / Public Domain override in tags or album description
    # (Bandcamp's native license dropdown does not have a CC0 option, so CC0 creators
    # declare it in tags or description text even when footer says All Rights Reserved or CC BY.)
    cc0_tag_markers = {"cc0", "cc-0", "public domain", "public-domain", "no copyright"}
    cc0_text_patterns = [
        r"\bcc0\b",
        r"\bcc-0\b",
        r"\bpublic\s+domain\b",
        r"creativecommons\.org/publicdomain/zero",
        r"\bno\s+rights\s+reserved\b",
    ]
    if (tags_lower & cc0_tag_markers) or any(re.search(p, desc_lower) for p in cc0_text_patterns):
        return ("CC0", "1.0", "https://creativecommons.org/publicdomain/zero/1.0/")

    # 2. Check license URL in JSON-LD or HTML anchor tags
    candidate_urls: List[str] = []
    if isinstance(ld_json.get("license"), str):
        candidate_urls.append(ld_json["license"])

    for a_tag in soup.find_all("a", href=True):
        href = a_tag["href"]
        if "creativecommons.org/" in href:
            candidate_urls.append(href)

    for raw_url in candidate_urls:
        u_lower = raw_url.lower().strip()
        if "publicdomain/zero" in u_lower or "/zero/" in u_lower:
            return ("CC0", "1.0", "https://creativecommons.org/publicdomain/zero/1.0/")

        m = re.search(
            r"creativecommons\.org/licenses/(by(?:-nc)?(?:-sa|-nd)?)/(\\\d+\\.\\\d+)",
            u_lower,
        )
        if m:
            code = m.group(1)
            ver = m.group(2)
            lic_type = CC_URL_MAP.get(code)
            if lic_type:
                canonical = f"https://creativecommons.org/licenses/{code}/{ver}/"
                return (lic_type, ver, canonical)

    # 2b. Check copyrightNotice field for license name
    if isinstance(ld_json.get("copyrightNotice"), str):
        copyright_notice = ld_json["copyrightNotice"].strip().lower()
        if "attribution" in copyright_notice:
            # This could be CC-BY or CC-BY-SA
            # Check for "share alike" to distinguish
            if "share alike" in copyright_notice or "sharealike" in copyright_notice:
                # CC-BY-SA
                return ("CC BY-SA", "4.0", "https://creativecommons.org/licenses/by-sa/4.0/")
            elif "no derivatives" in copyright_notice or "nd" in copyright_notice:
                # CC-BY-ND
                return ("CC BY-ND", "4.0", "https://creativecommons.org/licenses/by-nd/4.0/")
            else:
                # Default to CC-BY for "attribution" only
                return ("CC BY", "4.0", "https://creativecommons.org/licenses/by/4.0/")

    # 3. Check JSON-LD copyrightNotice field
    if isinstance(ld_json.get("copyrightNotice"), str):
        copyright_notice = ld_json["copyrightNotice"].strip().lower()
        if copyright_notice == "attribution":
            # Check publisher.description for CC0 declaration
            publisher = ld_json.get("publisher", {})
            publisher_desc = str(publisher.get("description", "")).lower()
            if ("cc0" in publisher_desc or "public domain" in publisher_desc or "no copyright" in publisher_desc or "this music is creative commons" in publisher_desc):
                return ("CC0", "1.0", "https://creativecommons.org/publicdomain/zero/1.0/")

    # 4. Fallback: Check explicit CC license declaration in description text
    text_cc_match = re.search(
        r"\bcc[\s-]+(by(?:[\s-]+nc)?(?:[\s-]+sa|[\s-]+nd)?)(?:\s+(\d\\.\\d))?\b",
        desc_lower,
    )
    if text_cc_match:
        raw_code = re.sub(r"[\s_]+", "-", text_cc_match.group(1).strip())
        ver = text_cc_match.group(2) or "4.0"
        lic_type = CC_URL_MAP.get(raw_code)
        if lic_type:
            canonical = f"https://creativecommons.org/licenses/{raw_code}/{ver}/"
            return (lic_type, ver, canonical)

    # 5. Check JSON-LD additionalProperty for license_name
    if isinstance(ld_json.get("additionalProperty"), list):
        for prop in ld_json["additionalProperty"]:
            if isinstance(prop, dict) and prop.get("name") == "license_name":
                license_name = str(prop.get("value", "")).strip().lower()
                if license_name == "attribution":
                    # Check publisher.description for CC0 declaration
                    publisher = ld_json.get("publisher", {})
                    publisher_desc = str(publisher.get("description", "")).lower()
                    if ("cc0" in publisher_desc or "public domain" in publisher_desc or "no copyright" in publisher_desc or "this music is creative commons" in publisher_desc):
                        return ("CC0", "1.0", "https://creativecommons.org/publicdomain/zero/1.0/")

    # 6. Special case: Bandcamp numeric license type 6 says "CC BY" but page declares CC0
    # Check data-tralbum current.license_type for numeric value
    if isinstance(current, dict) and current.get("license_type") is not None:
        try:
            lic_num = int(current["license_type"])
            if lic_num == 6:
                # Bandcamp sometimes shows 6 for CC BY but page says CC0 - check description
                desc_text = desc_lower
                if "cc0" in desc_text or "public domain" in desc_text or "no copyright" in desc_text:
                    return ("CC0", "1.0", "https://creativecommons.org/publicdomain/zero/1.0/")
        except (TypeError, ValueError, KeyError):
            pass

    return None


def extract_custom_credit_note(description_text: str) -> str:
    """Return any sentence in the album notes mentioning 'credit' or 'attribution'."""
    if not description_text:
        return ""
    cleaned = re.sub(r"\s+", " ", description_text).strip()
    sentences = re.split(r"(?<=[.!?])\s+|\n+", cleaned)
    matches = []
    for sent in sentences:
        s_low = sent.lower()
        if "credit" in s_low or "attribut" in s_low:
            s_trim = sent.strip()
            if 5 <= len(s_trim) <= 240:
                matches.append(s_trim)
    if not matches:
        return ""
    joined = " ".join(matches[:2])
    return joined[:240]


def parse_album_html(html_text: str, page_url: str) -> Optional[Dict[str, Any]]:
    """
    Parse a Bandcamp album or track page HTML into the open-camp catalog schema.
    Returns None if the release is not Creative Commons or cannot be parsed.
    """
    soup = BeautifulSoup(html_text, "html.parser")

    # 1. Extract data-tralbum JSON if present
    tralbum: Dict[str, Any] = {}
    tr_script = soup.find("script", attrs={"data-tralbum": True})
    if tr_script and tr_script.get("data-tralbum"):
        try:
            tralbum = json.loads(tr_script["data-tralbum"])
        except Exception:
            try:
                tralbum = json.loads(html_lib.unescape(tr_script["data-tralbum"]))
            except Exception as exc:
                logger.debug("Could not decode data-tralbum on %s: %s", page_url, exc)

    # 2. Extract JSON-LD (MusicAlbum / MusicRecording) if present
    ld_json: Dict[str, Any] = {}
    for script in soup.find_all("script", attrs={"type": "application/ld+json"}):
        raw = (script.string or script.get_text() or "").strip()
        if not raw:
            continue
        try:
            parsed = json.loads(raw)
            if isinstance(parsed, dict) and parsed.get("@type") in ("MusicAlbum", "MusicRecording"):
                ld_json = parsed
                break
        except Exception:
            continue

    current = tralbum.get("current") or {}

    # Canonical URL
    canonical_url = (
        tralbum.get("url")
        or ld_json.get("@id")
        or (soup.find("link", rel="canonical") or {}).get("href")
        or page_url
    )
    album_url = normalize_bandcamp_url(canonical_url)
    if not album_url:
        return None

    # Title
    title = (
        current.get("title")
        or ld_json.get("name")
        or (soup.select_one("h2.trackTitle") and soup.select_one("h2.trackTitle").get_text(strip=True))
        or ""
    ).strip()

    # Artist
    artist = (
        tralbum.get("artist")
        or current.get("artist")
        or (ld_json.get("byArtist") or {}).get("name")
        or (soup.select_one("#name-section h3 span a") and soup.select_one("#name-section h3 span a").get_text(strip=True))
        or ""
    ).strip()

    if not title or not artist:
        return None

    # Embed ID
    embed_id = ""
    if tralbum.get("id"):
        embed_id = str(tralbum["id"])
    elif current.get("id"):
        embed_id = str(current["id"])
    else:
        bc_props = soup.find("meta", attrs={"name": "bc-page-properties"})
        if bc_props and bc_props.get("content"):
            try:
                props = json.loads(bc_props["content"])
                if props.get("item_id"):
                    embed_id = str(props["item_id"])
            except Exception:
                pass
        if not embed_id and isinstance(ld_json.get("albumRelease"), list):
            for rel in ld_json["albumRelease"]:
                aid = (rel.get("additionalProperty") or [])
                for prop in aid:
                    if isinstance(prop, dict) and prop.get("name") == "item_id":
                        embed_id = str(prop.get("value"))
                        break

    # Cover URL
    cover_url = ""
    if tralbum.get("art_id"):
        cover_url = f"https://f4.bcbits.com/img/a{tralbum['art_id']}_16.jpg"
    elif isinstance(ld_json.get("image"), str):
        cover_url = ld_json["image"]
    elif isinstance(ld_json.get("image"), list) and ld_json["image"]:
        cover_url = ld_json["image"][0]
    else:
        art_img = soup.select_one("#tralbumArt img") or soup.find("meta", property="og:image")
        if art_img:
            cover_url = art_img.get("src") or art_img.get("content") or ""

    # Tags (lowercase, deduplicated)
    tag_list: List[str] = []
    seen_tags: Set[str] = set()
    for a_tag in soup.select("a.tag"):
        t = a_tag.get_text(strip=True).lower()
        if t and t not in seen_tags:
            seen_tags.add(t)
            tag_list.append(t)
    if isinstance(ld_json.get("keywords"), list):
        for kw in ld_json["keywords"]:
            t = str(kw).strip().lower()
            if t and t not in seen_tags:
                seen_tags.add(t)
                tag_list.append(t)
    elif isinstance(ld_json.get("keywords"), str):
        for kw in ld_json["keywords"].split(","):
            t = kw.strip().lower()
            if t and t not in seen_tags:
                seen_tags.add(t)
                tag_list.append(t)

    # Description / About / Credits text
    desc_parts: List[str] = []
    if current.get("about"):
        desc_parts.append(str(current["about"]))
    if current.get("credits"):
        desc_parts.append(str(current["credits"]))
    if ld_json.get("description"):
        desc_parts.append(str(ld_json["description"]))
    if ld_json.get("copyrightNotice"):
        desc_parts.append(ld_json["copyrightNotice"])
    for sel in ("div.tralbum-about", "div.tralbum-credits"):
        el = soup.select_one(sel)
        if el:
            desc_parts.append(el.get_text(" ", strip=True))
    full_description = "\n".join(desc_parts)

    # Detect Creative Commons License
    lic_info = detect_license(soup, ld_json, tag_list, full_description, current)
    if lic_info:
        license_type, license_version, license_url = lic_info
    else:
        return None

    # Minimum Price
    min_price = 0.0
    if current.get("minimum_price") is not None:
        try:
            min_price = float(current["minimum_price"])
        except (TypeError, ValueError):
            min_price = 0.0
    else:
        # Check JSON-LD offers
        offers = ld_json.get("offers") or {}
        if isinstance(offers, dict) and offers.get("price") is not None:
            try:
                min_price = float(offers["price"])
            except (TypeError, ValueError):
                min_price = 0.0

    # Release Date
    release_date = parse_bandcamp_date(
        current.get("release_date")
        or current.get("publish_date")
        or ld_json.get("datePublished")
    )

    # Tracks
    tracks: List[Dict[str, Any]] = []
    parsed_base = urlparse(album_url)
    artist_base = f"{parsed_base.scheme}://{parsed_base.netloc}"

    trackinfo = tralbum.get("trackinfo")
    if isinstance(trackinfo, list) and trackinfo:
        for t_obj in trackinfo:
            if not isinstance(t_obj, dict):
                continue
            t_title = (t_obj.get("title") or "").strip()
            if not t_title:
                continue
            t_link = t_obj.get("title_link") or ""
            if t_link.startswith("/"):
                t_url = urljoin(artist_base, t_link)
            elif t_link.startswith("http"):
                t_url = normalize_bandcamp_url(t_link)
            else:
                t_url = album_url
            try:
                dur = round(float(t_obj.get("duration") or 0.0), 1)
            except (TypeError, ValueError):
                dur = 0.0
            tracks.append(
                {
                    "title": t_title,
                    "track_url": t_url,
                    "duration": dur,
                }
            )
    elif isinstance(ld_json.get("track"), dict):
        items = ld_json["track"].get("itemListElement") or []
        for entry in items:
            item = entry.get("item") if isinstance(entry, dict) else None
            if not isinstance(item, dict):
                continue
            t_title = (item.get("name") or "").strip()
            t_url = normalize_bandcamp_url(item.get("@id") or album_url)
            dur = 0.0
            dur_str = item.get("duration") or ""
            # Parse ISO 8601 duration like P00H03M12S or PT3M12S
            m_dur = re.search(r"(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?$", str(dur_str))
            if m_dur and any(m_dur.groups()):
                h = int(m_dur.group(1) or 0)
                mins = int(m_dur.group(2) or 0)
                secs = int(m_dur.group(3) or 0)
                dur = float(h * 3600 + mins * 60 + secs)
            if t_title:
                tracks.append({"title": t_title, "track_url": t_url, "duration": dur})

    if not tracks:
        tracks.append({"title": title, "track_url": album_url, "duration": 0.0})

    custom_credit_note = extract_custom_credit_note(full_description)
    scraped_at = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    return {
        "album_url": album_url,
        "title": title,
        "artist": artist,
        "embed_id": embed_id,
        "cover_url": cover_url,
        "tags": tag_list,
        "minimum_price": round(min_price, 2),
        "release_date": release_date,
        "scraped_at": scraped_at,
        "tracks": tracks,
        "license_type": license_type,
        "license_version": license_version,
        "license_url": license_url,
        "custom_credit_note": custom_credit_note,
    }


class BandcampScraper:
    """Stateful scraper with polite rate-limiting, SQLite deduplication, and stop hooks."""

    def __init__(
        self,
        db_path: Optional[str] = None,
        delay: float = 1.5,
        target_licenses: Optional[List[str]] = None,
        stop_check: Optional[Callable[[], bool]] = None,
        progress_cb: Optional[Callable[[Dict[str, Any]], None]] = None,
    ):
        self.db_path = init_db(db_path)
        self.delay = max(0.2, float(delay))
        self.target_licenses: Set[str] = set(target_licenses or ALL_CC_LICENSES)
        self.stop_check = stop_check
        self.progress_cb = progress_cb
        
        # Set up py_bandcamp stealth mode by default (uses curl_cffi via PYBANDCAMP_TRANSPORT env var)
        transport = os.environ.get('PYBANDCAMP_TRANSPORT', 'curl_cffi')
        if transport:
            try:
                from py_bandcamp import set_session
                from curl_cffi.requests import get, post as curl_get, curl_post
                stealth_session = curl_get.Session()
                stealth_session.headers.update({
                    "Accept": "application/json, text/javascript, */*; q=0.01",
                    "Accept-Language": "en-US,en;q=0.5",
                    "User-Agent": USER_AGENT,
                })
                set_session(stealth_session)
                logger.info(f"Using py_bandcamp stealth session with {transport}")
                
                # Patch requests.get/post to use curl_cffi (bypasses Fastly)
                try:
                    import requests
                    original_get = requests.get
                    original_post = requests.post
                    
                    def patched_get(*args, **kwargs):
                        return curl_get(*args, **kwargs)
                    
                    def patched_post(*args, **kwargs):
                        return curl_post(*args, **kwargs)
                    
                    requests.get = patched_get
                    requests.post = patched_post
                    logger.info("Patched requests.get/post to use curl_cffi")
                except ImportError:
                    logger.warning("curl_cffi not installed; falling back to default session")
                except Exception as e:
                    logger.warning(f"Failed to set stealth session: {e}")
            except ImportError:
                logger.warning("curl_cffi not installed; falling back to default session")
            except Exception as e:
                logger.warning(f"Failed to set stealth session: {e}")
        # Always ensure requests is available for fallback
        try:
            from curl_cffi.requests import get, post as curl_get, curl_post
            session = curl_get.Session()
            session.headers.update({"User-Agent": USER_AGENT})
        except ImportError:
            import requests
            session = requests.Session()
            session.headers.update({"User-Agent": USER_AGENT})
        except Exception:
            import requests
            session = requests.Session()
            session.headers.update({"User-Agent": USER_AGENT})
        self.session = session
        
        # Import and patch BandCamp to use stealth session
        try:
            from py_bandcamp import BandCamp as PyBandCamp
            self._original_search = PyBandCamp.search
            @classmethod
            def stealth_search(cls, name, albums=True, tracks=True, artists=True,
                             labels=False, max_pages=10, _page=1, _seen=None):
                """Search using stealth session instead of requests.get."""
                _seen = _seen or set()
                
                # Use Bandcamp's item_type filter when only one type is requested
                if tracks and not albums and not artists and not labels:
                    item_type = "t"
                elif albums and not tracks and not artists and not labels:
                    item_type = "a"
                elif artists and not albums and not tracks and not labels:
                    item_type = "b"
                else:
                    item_type = None
                
                params = {"page": _page, "q": name}
                if item_type:
                    params["item_type"] = item_type
                
                # Use stealth session
                from curl_cffi import requests as curl_requests
                resp = curl_requests.get('http://bandcamp.com/search', params=params)
                
                from bs4 import BeautifulSoup
                soup = BeautifulSoup(resp.content, 'html.parser')
                
                page_results = []
                for item in soup.find_all("li", class_="searchresult"):
                    item_type_text = item.find('div', class_='itemtype').text.strip().lower()
                    if item_type_text == "album" and albums:
                        data = PyBandCamp._parse_album(item)
                    elif item_type_text == "track" and tracks:
                        data = PyBandCamp._parse_track(item)
                    elif item_type_text == "artist" and artists:
                        data = PyBandCamp._parse_artist(item)
                    elif item_type_text == "label" and labels:
                        data = PyBandCamp._parse_label(item)
                    else:
                        continue
                    if data is None or str(data) in _seen:
                        continue
                    _seen.add(str(data))
                    page_results.append(data)
                    yield data
                    
                    if not page_results or _page >= max_pages:
                        return
                    yield from stealth_search(name, albums=albums, tracks=tracks,
                                              artists=artists, labels=labels,
                                              max_pages=max_pages, _page=_page + 1,
                                              _seen=_seen)
            
            PyBandCamp.search = stealth_search
            logger.info("Patched BandCamp.search to use stealth session")
        except Exception as e:
            logger.warning(f"Failed to patch BandCamp.search: {e}")
        
        self.pybc = BandCamp()
        self.session = requests.Session()
        self.session.headers.update({"User-Agent": USER_AGENT})
        self.evaluated_count = 0
        self.saved_count = 0
        self.skipped_seen_count = 0
        self.consecutive_blocks = 0
        self.current_focus = "idle"
        self.last_log = ""

    def _emit_progress(self, msg: str) -> None:
        self.last_log = msg
        logger.info(msg)
        if self.progress_cb:
            self.progress_cb(
                {
                    "current_focus": self.current_focus,
                    "evaluated_count": self.evaluated_count,
                    "saved_count": self.saved_count,
                    "skipped_seen_count": self.skipped_seen_count,
                    "last_log": self.last_log,
                }
            )

    def should_stop(self) -> bool:
        if self.stop_check and self.stop_check():
            return True
        if self.consecutive_blocks >= 4:
            logger.warning("Stopping early after %d consecutive HTTP 429/403 blocks.", self.consecutive_blocks)
            return True
        return False

    def is_url_seen(self, album_url: str) -> bool:
        """Check if URL has been seen/processed."""
        norm = normalize_bandcamp_url(album_url)
        if not norm:
            return True
        
        # Use py_bandcamp's seen tracking if available
        if hasattr(self.pybc, '_seen'):
            return norm in self.pybc._seen
        
        norm = normalize_bandcamp_url(album_url)
        if not norm:
            return True
        conn = sqlite3.connect(self.db_path)
        try:
            row = conn.execute(
                "SELECT 1 FROM seen_urls WHERE album_url = ?", (norm,)
            ).fetchone()
            return row is not None
        finally:
            conn.close()

    def get_album_from_db(self, album_url: str) -> Optional[Dict[str, Any]]:
        norm = normalize_bandcamp_url(album_url)
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        try:
            row = conn.execute(
                "SELECT * FROM albums WHERE album_url = ?", (norm,)
            ).fetchone()
            if not row:
                return None
            return {
                "album_url": row["album_url"],
                "title": row["title"],
                "artist": row["artist"],
                "embed_id": row["embed_id"],
                "cover_url": row["cover_url"],
                "tags": json.loads(row["tags"] or "[]"),
                "minimum_price": row["minimum_price"],
                "release_date": row["release_date"],
                "scraped_at": row["scraped_at"],
                "tracks": json.loads(row["tracks"] or "[]"),
                "license_type": row["license_type"],
                "license_version": row["license_version"],
                "license_url": row["license_url"],
                "custom_credit_note": row["custom_credit_note"],
            }
        finally:
            conn.close()

    def _mark_seen(self, album_url: str, status: str) -> None:
        norm = normalize_bandcamp_url(album_url)
        if not norm:
            return
        now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        conn = sqlite3.connect(self.db_path)
        try:
            with conn:
                conn.execute(
                    """
                    INSERT OR REPLACE INTO seen_urls (album_url, status, checked_at)
                    VALUES (?, ?, ?)
                    """,
                    (norm, status, now_iso),
                )
        finally:
            conn.close()

    def _save_album(self, album: Dict[str, Any]) -> None:
        conn = sqlite3.connect(self.db_path)
        try:
            with conn:
                conn.execute(
                    """
                    INSERT OR REPLACE INTO albums (
                        album_url, title, artist, embed_id, cover_url, tags,
                        minimum_price, release_date, scraped_at, tracks,
                        license_type, license_version, license_url, custom_credit_note
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        album["album_url"],
                        album["title"],
                        album["artist"],
                        album["embed_id"],
                        album["cover_url"],
                        json.dumps(album["tags"], ensure_ascii=False),
                        album["minimum_price"],
                        album["release_date"],
                        album["scraped_at"],
                        json.dumps(album["tracks"], ensure_ascii=False),
                        album["license_type"],
                        album["license_version"],
                        album["license_url"],
                        album["custom_credit_note"],
                    ),
                )
                conn.execute(
                    """
                    INSERT OR REPLACE INTO seen_urls (album_url, status, checked_at)
                    VALUES (?, 'saved', ?)
                    """,
                    (album["album_url"], album["scraped_at"]),
                )
        finally:
            conn.close()

    def fetch_with_backoff(self, url: str, method: str = "GET", **kwargs: Any) -> Optional[requests.Response]:
        """Fetch URL using py_bandcamp's stealth session (configured via PYBANDCAMP_TRANSPORT env var)."""
        if self.should_stop():
            return None
        
        try:
            if method == "POST":
                resp = self.session.post(url, timeout=20, **kwargs)
            else:
                resp = self.session.get(url, timeout=20, **kwargs)

            if resp.status_code == 200:
                self.consecutive_blocks = 0
                return resp
            if resp.status_code in (429, 403):
                logger.warning("HTTP %d on %s", resp.status_code, url)
                return None
            logger.warning("HTTP %d on %s", resp.status_code, url)
            return None
        except requests.RequestException as exc:
            logger.warning("Request error on %s: %s", url, exc)
            return None

    def fetch_with_stealth(self, url: str, method: str = "GET", **kwargs: Any) -> Optional[requests.Response]:
        """Fetch URL using the stealth session for Bandcamp pages."""
        if self.should_stop():
            return None
        
        try:
            # Use curl_cffi session when available
            try:
                from curl_cffi import requests as curl_requests
                if method == "POST":
                    resp = curl_requests.post(url, timeout=20, **kwargs)
                else:
                    resp = curl_requests.get(url, timeout=20, **kwargs)
            except ImportError:
                # Fallback to regular requests
                if method == "POST":
                    resp = self.session.post(url, timeout=20, **kwargs)
                else:
                    resp = self.session.get(url, timeout=20, **kwargs)
            
            if resp.status_code == 200:
                self.consecutive_blocks = 0
                return resp
            if resp.status_code in (429, 403):
                logger.warning("HTTP %d on %s", resp.status_code, url)
                return None
            logger.warning("HTTP %d on %s", resp.status_code, url)
            return None
        except requests.RequestException as exc:
            logger.warning("Request error on %s: %s", url, exc)
            return None

    def process_release_url(
        self, url: str, force: bool = False
    ) -> Optional[Dict[str, Any]]:
        """Evaluate a single Bandcamp album/track URL, saving to SQLite if it matches target CC licenses."""
        norm_url = normalize_bandcamp_url(url)
        if not norm_url or ("/album/" not in norm_url and "/track/" not in norm_url):
            return None

        if not force and self.is_url_seen(norm_url):
            self.skipped_seen_count += 1
            return self.get_album_from_db(norm_url)

        # Use py_bandcamp's stealth session for Bandcamp pages
        self._emit_progress(f"Fetching URL with stealth: {norm_url}")
        fetch_resp = self.fetch_with_stealth(norm_url)
        if not fetch_resp:
            # If stealth fetch fails, try regular fetch as fallback
            fetch_resp = self.fetch_with_backoff(norm_url)
        time.sleep(self.delay)
        if not fetch_resp:
            return None

        self.evaluated_count += 1
        album = parse_album_html(fetch_resp.text, norm_url)
        if not album:
            self._mark_seen(norm_url, "rejected_non_cc")
            self._emit_progress(f"Skipped (non-CC): {norm_url}")
            return None

        if self.target_licenses and album["license_type"] not in self.target_licenses:
            self._mark_seen(norm_url, f"filtered_{album['license_type']}")
            self._emit_progress(
                f"Skipped ({album['license_type']} not in target filter): {album['artist']} - {album['title']}"
            )
            return None

        self._save_album(album)
        self.saved_count += 1
        self._emit_progress(
            f"Saved [{album['license_type']}] {album['artist']} — {album['title']} (${album['minimum_price']:.2f})"
        )
        return album

    def scrape_artist(self, artist_url: str, limit: int = 250) -> List[Dict[str, Any]]:
        """Discover and index releases from a Bandcamp artist's /music page."""
        parsed = urlparse(artist_url.strip())
        base_url = f"https://{parsed.netloc}"
        music_url = f"{base_url}/music"
        self.current_focus = f"artist:{parsed.netloc}"
        self._emit_progress(f"Fetching artist discography: {music_url}")

        resp = self.fetch_with_backoff(music_url)
        if not resp:
            resp = self.fetch_with_backoff(base_url)
        if not resp:
            return []

        soup = BeautifulSoup(resp.text, "html.parser")
        candidate_urls: List[str] = []
        seen_cands: Set[str] = set()

        def add_cand(href: str) -> None:
            full = normalize_bandcamp_url(urljoin(base_url, href))
            if full and ("/album/" in full or "/track/" in full) and full not in seen_cands:
                seen_cands.add(full)
                candidate_urls.append(full)

        # If artist page IS a single album/track page directly
        canonical = (soup.find("link", rel="canonical") or {}).get("href", "")
        if "/album/" in canonical or "/track/" in canonical:
            add_cand(canonical)

        # Parse music-grid links
        for a_tag in soup.select("#music-grid a[href], ol.music-grid a[href], a[href^='/album/'], a[href^='/track/']"):
            add_cand(a_tag["href"])

        # Parse data-client-items JSON attribute (for artists with >12 releases)
        grid_el = soup.find(attrs={"data-client-items": True})
        if grid_el and grid_el.get("data-client-items"):
            try:
                client_items = json.loads(grid_el["data-client-items"])
                for ci in client_items:
                    if isinstance(ci, dict) and ci.get("page_url"):
                        add_cand(ci["page_url"])
            except Exception:
                pass

        self._emit_progress(f"Found {len(candidate_urls)} releases on {parsed.netloc}")
        saved: List[Dict[str, Any]] = []
        for cand in candidate_urls:
            if self.should_stop() or self.saved_count >= limit:
                break
            if self.is_url_seen(cand):
                self.skipped_seen_count += 1
                continue
            res = self.process_release_url(cand)
            if res:
                saved.append(res)
        return saved

    def discover_candidates_for_tags(self, tags: List[str], page: int = 0) -> List[str]:
        """
        Query Bandcamp's Discover & Tag endpoints for a list of tag slugs.
        Uses three fallback mechanisms:
        1. Bandcamp Discover JSON API (/api/discover/1/discover_web)
        2. Bandcamp Tag Hub JSON / HTML (https://bandcamp.com/tag/{tag}?tab=all_releases)
        """
        urls: List[str] = []
        seen: Set[str] = set()

        def add_url(u: str) -> None:
            norm = normalize_bandcamp_url(u)
            if norm and ("/album/" in norm or "/track/" in norm) and norm not in seen:
                seen.add(norm)
                urls.append(norm)

        # 1. Try Bandcamp Discover Web JSON endpoint
        discover_payload = {
            "g": "all",
            "s": "top",
            "p": page,
            "gn": 0,
            "f": "all",
            "w": 0,
            "t": ",".join(tags),
            "lo": True,
            "lo_action_url": "https://bandcamp.com",
        }
        try:
            # Use stealth fetch for Bandcamp API
            resp = self.fetch_with_stealth(
                "https://bandcamp.com/api/discover/1/discover_web",
                method="POST",
                json=discover_payload,
                headers={"Accept": "application/json"},
                timeout=15,
            )
            if resp and resp.status_code == 200:
                # Check if response is JSON or HTML
                content_type = resp.headers.get('content-type', '')
                if 'application/json' in content_type:
                    try:
                        data = resp.json()
                        for item in data.get("items") or []:
                            domain = item.get("band_url") or ""
                            url_hints = item.get("url_hints") or {}
                            subdomain = url_hints.get("subdomain")
                            custom_dom = url_hints.get("custom_domain")
                            slug = url_hints.get("slug")
                            item_type = url_hints.get("item_type", "a")
                            path_type = "album" if item_type == "a" else "track"
                            if slug and (custom_dom or subdomain):
                                host = custom_dom if custom_dom else f"{subdomain}.bandcamp.com"
                                add_url(f"https://{host}/{path_type}/{slug}")
                            elif domain and slug:
                                add_url(urljoin(domain, f"/{path_type}/{slug}"))
                    except Exception:
                        pass
                else:
                    # Response is HTML (challenge page) - fall through to tag endpoint
                    logger.debug("Bandcamp discover API returned HTML, using tag endpoint fallback")
            else:
                logger.debug(f"Bandcamp discover API error: {resp.status_code if resp else 'No response'}")
        except Exception as exc:
            logger.debug("discover_web API notice for %s: %s", tags, exc)

        # 2. Also query Bandcamp /tag/<slug> page on page 0 if needed
        if len(urls) < 10 and page == 0:
            for tag in tags:
                tag_slug = re.sub(r"\s+", "-", tag.strip().lower())
                tag_url = f"https://bandcamp.com/tag/{tag_slug}?tab=all_releases"
                resp = self.fetch_with_stealth(tag_url)
                if not resp:
                    continue
                soup = BeautifulSoup(resp.text, "html.parser")
                # Check #pagedata[data-blob]
                pagedata = soup.find("div", id="pagedata")
                if pagedata and pagedata.get("data-blob"):
                    try:
                        blob = json.loads(pagedata["data-blob"])
                        # Check hub.tabs[].dig_deeper.results or collections
                        hub = blob.get("hub") or {}
                        for tab in hub.get("tabs") or []:
                            dd = tab.get("dig_deeper") or {}
                            for item in dd.get("results") or []:
                                if isinstance(item, dict) and item.get("tralbum_url"):
                                    add_url(item["tralbum_url"])
                            for col in tab.get("collections") or []:
                                for item in col.get("items") or []:
                                    if isinstance(item, dict) and item.get("tralbum_url"):
                                        add_url(item["tralbum_url"])
                        # Also scan raw data-blob string for any https://*.bandcamp.com/album/* URLs
                        for m in re.findall(
                            r"https?://[a-zA-Z0-9.-]+\.bandcamp\.com/(?:album|track)/[a-zA-Z0-9_-]+",
                            pagedata["data-blob"],
                        ):
                            add_url(m)
                    except Exception:
                        pass
                # Also check direct hrefs on tag page
                for a_tag in soup.find_all("a", href=True):
                    href = a_tag["href"]
                    if ".bandcamp.com/album/" in href or ".bandcamp.com/track/" in href:
                        add_url(href)

        # 3. Fallback to py_bandcamp BandCamp.search_tag if still sparse
        if len(urls) < 10 and page == 0 and not self.should_stop():
            for tag in tags:
                if self.should_stop():
                    break
                try:
                    # Ensure py_bandcamp is using our stealth session
                    pybc_set_session(self.session)
                    for item in BandCamp.search_tag(
                        tag, albums=True, tracks=False, artists=False, labels=False, max_pages=1
                    ):
                        item_url = getattr(item, "url", None)
                        if item_url:
                            add_url(item_url)
                except Exception as exc:
                    logger.debug("py_bandcamp.search_tag notice for %s: %s", tag, exc)

        return urls

    def _scrape_with_pybandcamp(self, tags: List[str], limit: int, delay: float) -> List[Dict[str, Any]]:
        """Use py_bandcamp to scrape tag-based searches (bypasses Fastly)."""
        logger.info("Using py_bandcamp for tag search (bypasses Fastly)")
        self.current_focus = f"pybandcamp:{','.join(tags)}"
        saved: List[Dict[str, Any]] = []
        
        try:
            # Use py_bandcamp's search for each tag
            for tag in tags:
                tag_slug = re.sub(r"\s+", "-", tag.strip().lower())
                logger.info(f"Searching py_bandcamp tag: {tag_slug}")
                
                # Get candidates from py_bandcamp search
                candidates = list(self.pybc.search(tag, albums=True, tracks=False, 
                                                    artists=False, labels=False,
                                                    max_pages=10))
                
                if not candidates:
                    logger.warning(f"No candidates found for tag: {tag}")
                    continue
                
                logger.info(f"Found {len(candidates)} candidates for tag: {tag}")
                
                # Process each candidate
                for candidate in candidates:
                    if self.should_stop() or self.saved_count >= limit:
                        break
                    
                    # Skip if already seen in DB
                    if self.is_url_seen(candidate.url):
                        continue
                    
                    # Get full album data via py_bandcamp
                    try:
                        # Parse the candidate using py_bandcamp's track parser
                        parsed = BandcampAlbum({"url": candidate.url}, parse=False)
                        parsed.parse_page()
                        
                        album_data = parsed.data
                        
                        # Check license
                        if self.target_licenses and album_data.get("license") not in self.target_licenses:
                            continue
                        
                        # Check price
                        min_price = float(album_data.get("file_mp3-128") or 0)
                        if min_price > 0 and self.config.get("nyp_free_only", False):
                            continue
                        
                        # Get tracklist
                        tracklist = []
                        if parsed.tracklist:
                            for track in parsed.tracklist:
                                tracklist.append({
                                    "track_name": track.track_name,
                                    "artist": track.artist,
                                    "duration": track.duration,
                                    "stream": track.stream,
                                })
                        
                        # Save to DB
                        self._save_album({
                            "album_url": candidate.url,
                            "title": album_data.get("title") or album_data.get("album_name"),
                            "artist": album_data.get("artist") or "",
                            "embed_id": str(album_data.get("id", "")),
                            "cover_url": album_data.get("image") or "",
                            "tags": album_data.get("tags") or [],
                            "minimum_price": min_price,
                            "release_date": album_data.get("release_date") or "",
                            "scraped_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                            "tracks": tracklist,
                            "license_type": album_data.get("license", "Unknown"),
                            "license_version": album_data.get("license", "Unknown"),
                            "license_url": album_data.get("license_url", ""),
                            "custom_credit_note": "",
                        })
                        
                        self.saved_count += 1
                        self._emit_progress(
                            f"Saved via py_bandcamp [{album_data.get('license', 'Unknown')}] "
                            f"{album_data.get('artist', 'Unknown')} — {album_data.get('title', 'Unknown')} "
                            f"(${min_price:.2f})"
                        )
                        saved.append({"source": "py_bandcamp", "url": candidate.url})
                    
                    except Exception as e:
                        logger.debug(f"Error processing py_bandcamp candidate: {e}")
                        continue
                
                # Respect delay between requests
                time.sleep(delay)
            
            logger.info(f"py_bandcamp scrape complete: evaluated={self.evaluated_count}, saved={self.saved_count}")
        except Exception as exc:
            logger.error(f"py_bandcamp scrape failed: {exc}")
        return saved
            
    def scrape_priority_tags(self, priority_tags: List[str], limit: int = 250) -> List[Dict[str, Any]]:
        """Pair license tags with priority genre tags in order until `limit` new albums are saved."""
        saved: List[Dict[str, Any]] = []
        clean_genres = [t.strip().lower() for t in priority_tags if t.strip()]
        if not clean_genres:
            clean_genres = ["ambient", "instrumental", "folk"]

        tag_pairs: List[List[str]] = []
        for lic_tag in LICENSE_TAG_SEEDS:
            for genre in clean_genres:
                if lic_tag != genre:
                    tag_pairs.append([lic_tag, genre])
            tag_pairs.append([lic_tag])

        for pair in tag_pairs:
            if self.should_stop() or self.saved_count >= limit:
                break
            self.current_focus = "+".join(pair)
            for page in range(0, 3):
                if self.should_stop() or self.saved_count >= limit:
                    break
                cands = self.discover_candidates_for_tags(pair, page=page)
                if not cands:
                    break
                self._emit_progress(
                    f"Focus [{self.current_focus}] page {page + 1}: {len(cands)} candidates"
                )
                for cand in cands:
                    if self.should_stop() or self.saved_count >= limit:
                        break
                    if self.is_url_seen(cand):
                        self.skipped_seen_count += 1
                        continue
                    res = self.process_release_url(cand)
                    if res:
                        saved.append(res)
        return saved

    def import_bandcamp_playlist_or_wishlist(
        self, url: str, playlist_name: Optional[str] = None
    ) -> Dict[str, Any]:
        """
        Pull a public Bandcamp Fan Playlist (bandcamp.com/{user}/playlist/{slug})
        or Wishlist/Collection (bandcamp.com/{user}/wishlist) into open-camp.
        Indexes any unindexed CC releases and creates/updates the corresponding playlist in SQLite.
        """
        self.current_focus = f"bandcamp-import:{url}"
        self._emit_progress(f"Fetching Bandcamp page: {url}")
        resp = self.fetch_with_backoff(url)
        if not resp:
            return {"ok": False, "message": f"Failed to fetch {url}"}

        soup = BeautifulSoup(resp.text, "html.parser")
        inferred_name = playlist_name or ""
        candidate_urls: List[str] = []
        seen_u: Set[str] = set()

        def add_u(u: str) -> None:
            norm = normalize_bandcamp_url(u)
            if norm and ("/album/" in norm or "/track/" in norm) and norm not in seen_u:
                seen_u.add(norm)
                candidate_urls.append(norm)

        pagedata = soup.find("div", id="pagedata")
        if pagedata and pagedata.get("data-blob"):
            raw_blob = pagedata["data-blob"]
            try:
                blob = json.loads(raw_blob)
                if not inferred_name:
                    pl_info = blob.get("playlist") or blob.get("fan_data") or {}
                    inferred_name = (
                        pl_info.get("title")
                        or pl_info.get("name")
                        or (f"{pl_info.get('username', 'Bandcamp')} Wishlist" if "wishlist" in url.lower() else "")
                    )
                for m in re.findall(
                    r"https?://[a-zA-Z0-9.-]+\.bandcamp\.com/(?:album|track)/[a-zA-Z0-9_-]+",
                    raw_blob,
                ):
                    add_u(m)
                # Also check item_cache in wishlist/collection pages
                item_cache = blob.get("item_cache") or {}
                for section in item_cache.values():
                    if isinstance(section, dict):
                        for entry in section.values():
                            if isinstance(entry, dict) and entry.get("item_url"):
                                add_u(entry["item_url"])
            except Exception:
                pass

        if not inferred_name:
            title_el = soup.find("title")
            inferred_name = (
                title_el.get_text(strip=True).split("|")[0].strip()
                if title_el
                else "Bandcamp Imported Playlist"
            )

        for a_tag in soup.find_all("a", href=True):
            href = a_tag["href"]
            if ".bandcamp.com/album/" in href or ".bandcamp.com/track/" in href:
                add_u(href)

        imported_albums: List[Dict[str, Any]] = []
        for cand in candidate_urls:
            if self.should_stop():
                break
            existing = self.get_album_from_db(cand)
            if existing:
                imported_albums.append(existing)
            else:
                res = self.process_release_url(cand, force=True)
                if res:
                    imported_albums.append(res)

        # Upsert playlist into SQLite
        slug_id = "pl_bc_" + re.sub(r"[^a-z0-9]+", "_", inferred_name.lower()).strip("_")[:32]
        now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        conn = sqlite3.connect(self.db_path)
        try:
            with conn:
                conn.execute(
                    """
                    INSERT INTO playlists (id, name, is_pinned, is_archived, bandcamp_url, updated_at)
                    VALUES (?, ?, 0, 0, ?, ?)
                    ON CONFLICT(id) DO UPDATE SET
                        name = excluded.name,
                        bandcamp_url = excluded.bandcamp_url,
                        updated_at = excluded.updated_at
                    """,
                    (slug_id, inferred_name, url, now_iso),
                )
                for alb in imported_albums:
                    conn.execute(
                        """
                        INSERT OR IGNORE INTO playlist_items (
                            playlist_id, item_type, album_url, album_title, track_title,
                            artist, license_type, license_version, license_url,
                            custom_credit_note, note, used_in_cut, timestamp, edited, added_at
                        ) VALUES (?, 'album', ?, ?, '', ?, ?, ?, ?, ?, 'Imported from Bandcamp', 0, '', 1, ?)
                        """,
                        (
                            slug_id,
                            alb["album_url"],
                            alb["title"],
                            alb["artist"],
                            alb["license_type"],
                            alb["license_version"],
                            alb["license_url"],
                            alb["custom_credit_note"],
                            now_iso,
                        ),
                    )
        finally:
            conn.close()

        export_catalog_json(self.db_path)
        return {
            "ok": True,
            "playlist_id": slug_id,
            "playlist_name": inferred_name,
            "candidates_found": len(candidate_urls),
            "cc_imported_count": len(imported_albums),
        }

    def seed_from_ccbc(
        self,
        limit: Optional[int] = None,
        priority_tags: Optional[List[str]] = None,
    ) -> int:
        """
        Preload opencamp.db from the public handeyeco/cc-bc GitHub dataset
        (licenses.json, tags.json, urls.json). Deduplicates by album_url so
        entries never collide with py_bandcamp or MusicBrainz.
        
        Args:
            limit: Max albums to seed
            priority_tags: Filter by genre/tag (e.g., ["folk"]) - optional
        """
        base = "https://raw.githubusercontent.com/handeyeco/cc-bc/main/public"
        self.current_focus = "seed:cc-bc"
        self._emit_progress("Downloading handeyeco/cc-bc licenses.json and tags.json...")

        lic_resp = self.session.get(f"{base}/licenses.json", timeout=30)
        lic_resp.raise_for_status()
        licenses_raw = lic_resp.json()
        lic_map: Dict[int, Tuple[str, str]] = {}
        for l_obj in licenses_raw:
            bc_id = l_obj.get("bc_id")
            code = (l_obj.get("name") or "").lower().strip()
            lic_name = CC_URL_MAP.get(code)
            if bc_id is not None and lic_name:
                lic_map[int(bc_id)] = (lic_name, l_obj.get("url") or "")

        tags_resp = self.session.get(f"{base}/tags.json", timeout=60)
        tags_resp.raise_for_status()
        tag_map: Dict[int, str] = {
            int(t["tag_id"]): (t.get("name") or "").strip().lower()
            for t in tags_resp.json()
            if t.get("tag_id") is not None and t.get("name")
        }

        self._emit_progress("Downloading handeyeco/cc-bc urls.json (~30 MB)...")
        urls_resp = self.session.get(f"{base}/urls.json", timeout=120)
        urls_resp.raise_for_status()
        urls_raw = urls_resp.json()

        filter_tags = {t.strip().lower() for t in (priority_tags or []) if t.strip()}
        now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        inserted = 0
        conn = sqlite3.connect(self.db_path)
        try:
            with conn:
                for entry in urls_raw:
                    if self.should_stop():
                        break
                    if limit is not None and inserted >= limit:
                        break
                    album_url = normalize_bandcamp_url(entry.get("url") or "")
                    if not album_url:
                        continue

                    lic_pair = lic_map.get(int(entry.get("license") or -1))
                    if not lic_pair:
                        continue
                    lic_type, lic_url = lic_pair
                    lic_ver = "4.0"

                    item_tags = [
                        tag_map[tid]
                        for tid in (entry.get("tags") or [])
                        if tid in tag_map
                    ]
                    if any(t in ("cc0", "cc-0", "public domain", "public-domain") for t in item_tags):
                        lic_type = "CC0"
                        lic_ver = "1.0"
                        lic_url = "https://creativecommons.org/publicdomain/zero/1.0/"

                    if self.target_licenses and lic_type not in self.target_licenses:
                        continue
                    if filter_tags and not (set(item_tags) & filter_tags):
                        continue

                    raw_title = (entry.get("title") or "").strip()
                    if " | " in raw_title:
                        title_part, artist_part = raw_title.rsplit(" | ", 1)
                    else:
                        title_part, artist_part = raw_title or "Untitled", "Unknown Artist"

                    embed_id = str(entry.get("bc_id") or "")
                    cur = conn.execute(
                        """
                        INSERT OR IGNORE INTO albums (
                            album_url, title, artist, embed_id, cover_url, tags,
                            minimum_price, release_date, scraped_at, tracks,
                            license_type, license_version, license_url, custom_credit_note
                        ) VALUES (?, ?, ?, ?, '', ?, 0.0, '', ?, ?, ?, ?, ?, '')
                        """,
                        (
                            album_url,
                            title_part.strip(),
                            artist_part.strip(),
                            embed_id,
                            json.dumps(item_tags, ensure_ascii=False),
                            now_iso,
                            json.dumps([{"title": title_part.strip(), "track_url": album_url, "duration": 0.0}]),
                            lic_type,
                            lic_ver,
                            lic_url,
                        ),
                    )
                    if cur.rowcount > 0:
                        inserted += 1
                        self.saved_count += 1
                    else:
                        self.skipped_seen_count += 1
                    conn.execute(
                        "INSERT OR IGNORE INTO seen_urls (album_url, status, checked_at) VALUES (?, 'saved', ?)",
                        (album_url, now_iso),
                    )
        finally:
            conn.close()

        self._emit_progress(f"Seeded {inserted} new albums from handeyeco/cc-bc.")
        return inserted

    def seed_from_musicbrainz(self, limit: Optional[int] = None, tags: Optional[List[str]] = None) -> int:
        """
        Query MusicBrainz WS/2 API for releases linked to Bandcamp URLs.
        
        Args:
            limit: Max albums to seed
            tags: Filter by genre/tag (e.g., ["folk"]) - optional
        """
        self.current_focus = "seed:musicbrainz"
        self._emit_progress("Querying MusicBrainz for Bandcamp releases...")
        mb_headers = {
            "User-Agent": "open-camp/0.1 (https://github.com/mosswild/open-camp)",
            "Accept": "application/json",
        }
        inserted = 0
        offset = 0
        page_size = 25
        
        # Build MusicBrainz query params - add CC tag filter if target_licenses is specified
        # Also add genre/tag filter if tags is specified
        mb_query_params = {
            "fmt": "json",
            "limit": page_size,
            "offset": offset,
        }
        
        # Dynamically add CC license tag filter if target_licenses is set
        # This reduces the number of releases we need to fetch details for
        if self.target_licenses:
            # Map target licenses to MusicBrainz tag names
            # Accepts both "CC BY" (with space) and "CC-BY" (with dash) formats
            cc_tag_map = {
                "CC0": "cc0",
                "CC-BY": "cc-by",
                "CC BY": "cc-by",
                "CC BY-SA": "cc-by-sa",
                "CC-BY-SA": "cc-by-sa",
                "CC BY-NC": "cc-by-nc",
                "CC-BY-NC": "cc-by-nc",
                "CC BY-NC-SA": "cc-by-nc-sa",
                "CC-BY-NC-SA": "cc-by-nc-sa",
                "CC BY-NC-ND": "cc-by-nc-nd",
                "CC-BY-NC-ND": "cc-by-nc-nd",
            }
            # Build tag query: tag:"cc0" OR tag:"cc-by" OR ...
            tags = tags or []  # Use passed tags or empty list
            cc_tags = []
            for lic in self.target_licenses:
                # Normalize license name: replace hyphens with spaces for mapping lookup
                lic_normalized = lic.replace("-", " ")
                tag = cc_tag_map.get(lic_normalized, lic_normalized.lower().replace("-", "-"))
                cc_tags.append(f'tag:"{tag}"')
            if cc_tags:
                # Add CC tag filter to reduce API calls
                mb_query_params["query"] = " OR ".join(cc_tags)
                self._emit_progress(f"Querying MusicBrainz with CC tags: {', '.join(self.target_licenses)}")
            else:
                self._emit_progress("Querying MusicBrainz (no CC tag filter)")
        else:
            self._emit_progress("Querying MusicBrainz (no license filter)")
        
        # Add genre/tag filter if tags is specified
        if tags:
            # Build genre filter: tag:"folk" OR tag:"acoustic" etc.
            genre_tags = " OR ".join([f'tag:"{t}"' for t in tags])
            if mb_query_params.get("query"):
                mb_query_params["query"] = f'{mb_query_params["query"]} AND ({genre_tags})'
            else:
                mb_query_params["query"] = genre_tags
            self._emit_progress(f"Querying MusicBrainz with tags: {', '.join(tags)}")
        
        # Use a fixed page_size for pagination (ignore limit for MusicBrainz pagination)
        while inserted < (limit or 50) and not self.should_stop():
            time.sleep(1.1)  # MusicBrainz enforces <= 1 req/sec
            resp = self.session.get(
                "https://musicbrainz.org/ws/2/release",
                params=mb_query_params,
                headers=mb_headers,
                timeout=20,
            )
            if resp.status_code != 200:
                logger.warning("MusicBrainz search returned HTTP %d", resp.status_code)
                break
            releases = resp.json().get("releases") or []
            if not releases:
                break
            offset += len(releases)
            
            for rel in releases:
                if inserted >= limit or self.should_stop():
                    break
                mbid = rel.get("id")
                if not mbid:
                    continue
                
                # Fetch detailed release info including cover art
                time.sleep(1.1)
                detail_resp = self.session.get(
                    f"https://musicbrainz.org/ws/2/release/{mbid}",
                    params={"inc": "url-rels+artist-credits+tags+recordings+cover-art", "fmt": "json"},
                    headers=mb_headers,
                    timeout=20,
                )
                if detail_resp.status_code != 200:
                    continue
                detail = detail_resp.json()
                
                # Keep ONLY releases with a Bandcamp album/track URL
                bc_urls = []
                for r_obj in detail.get("relations") or []:
                    res = (r_obj.get("url") or {}).get("resource") or ""
                    if ".bandcamp.com/album/" in res or ".bandcamp.com/track/" in res:
                        bc_urls.append(res)
                
                if not bc_urls:
                    # Skip - not a Bandcamp release
                    continue
                
                album_url = normalize_bandcamp_url(bc_urls[0])
                if not album_url or self.is_url_seen(album_url):
                    self.skipped_seen_count += 1
                    continue
                
                # Get cover art from MusicBrainz if available
                cover_url = ""
                cover_art = detail.get("cover-art") or {}
                if cover_art.get("front") and cover_art["front"].get("image"):
                    cover_url = cover_art["front"]["image"]
                
                mb_tags = [
                    (t.get("name") or "").strip().lower()
                    for t in (detail.get("tags") or [])
                    if t.get("name")
                ]
                
                # Get license info from relations
                lic_url = ""
                lic_type, lic_ver, canonical_lic_url = "Unknown", "", ""
                for r_obj in detail.get("relations") or []:
                    res = (r_obj.get("url") or {}).get("resource") or ""
                    if "creativecommons.org/" in res:
                        lic_url = res
                
                # Parse license from URL if present
                if lic_url:
                    m = re.search(
                        r"creativecommons\.org/licenses/(by(?:-nc)?(?:-sa|-nd)?)/(\d+\.\d+)",
                        lic_url.lower(),
                    )
                    if m and m.group(1) in CC_URL_MAP:
                        lic_type = CC_URL_MAP[m.group(1)]
                        lic_ver = m.group(2)
                        canonical_lic_url = f"https://creativecommons.org/licenses/{m.group(1)}/{lic_ver}/"
                
                # Check for CC0 tags
                if any(t in ("cc0", "public domain") for t in mb_tags):
                    lic_type, lic_ver, canonical_lic_url = "CC0", "1.0", "https://creativecommons.org/publicdomain/zero/1.0/"
                
                # Check MusicBrainz tags for CC license indicators
                mb_cc_tags = ["creative commons", "cc", "cc-by", "public domain", "cc0"]
                if any(tag in mb_tags for tag in mb_cc_tags) and not lic_url:
                    # Default to CC BY if tags suggest CC but no license URL
                    lic_type, lic_ver, canonical_lic_url = "CC BY", "4.0", "https://creativecommons.org/licenses/by/4.0/"
                
                # Filter by target_licenses if specified
                if self.target_licenses and lic_type not in self.target_licenses:
                    continue
                
                # Skip if license is unknown or non-CC
                if lic_type == "Unknown":
                    continue
                
                artist_parts = [
                    ac.get("name") or (ac.get("artist") or {}).get("name", "")
                    for ac in (detail.get("artist-credit") or [])
                ]
                artist = "".join(artist_parts).strip() or "Unknown Artist"
                title = (detail.get("title") or "Untitled").strip()
                release_date = parse_bandcamp_date(detail.get("date"))
                
                # Parse tracks from MusicBrainz
                tracks: List[Dict[str, Any]] = []
                for media in detail.get("media") or []:
                    for tr in media.get("tracks") or []:
                        dur_ms = tr.get("length") or 0
                        tracks.append({
                            "title": (tr.get("title") or "").strip(),
                            "track_url": album_url,
                            "duration": round(float(dur_ms) / 1000.0, 1) if dur_ms else 0.0,
                        })
                if not tracks:
                    tracks.append({"title": title, "track_url": album_url, "duration": 0.0})
                
                # Fetch embed_id from Bandcamp (required for playback)
                self._emit_progress(f"Fetching embed_id for {title}...")
                fetch_resp = self.fetch_with_stealth(album_url)
                if not fetch_resp:
                    # Do NOT save the record if Bandcamp fetch fails
                    # This ensures we only save records with valid embed_id
                    logger.warning(f"Skipping {title} - Bandcamp fetch failed (no embed_id)")
                    continue
                
                soup = BeautifulSoup(fetch_resp.text, "html.parser")
                
                # Extract cover image from Bandcamp if not available from MusicBrainz
                if not cover_url:
                    art_img = soup.select_one("#tralbumArt img") or soup.find("meta", property="og:image")
                    if art_img:
                        cover_url = art_img.get("src") or art_img.get("content") or ""
                
                # Extract embed_id from data-tralbum JSON
                tr_script = soup.find("script", attrs={"data-tralbum": True})
                if tr_script and tr_script.get("data-tralbum"):
                    try:
                        tralbum = json.loads(tr_script["data-tralbum"])
                        current = tralbum.get("current") or {}
                        if tralbum.get("id"):
                            embed_id = str(tralbum["id"])
                        elif current.get("id"):
                            embed_id = str(current["id"])
                        else:
                            embed_id = ""
                    except Exception:
                        embed_id = ""
                else:
                    embed_id = ""
                
                # Skip if no embed_id (required for playback)
                if not embed_id:
                    logger.warning(f"Skipping {title} - no embed_id found")
                    continue
                
                album_record = {
                    "album_url": album_url,
                    "title": title,
                    "artist": artist,
                    "embed_id": embed_id,
                    "cover_url": cover_url,
                    "tags": mb_tags,
                    "minimum_price": 0.0,
                    "release_date": release_date,
                    "scraped_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                    "tracks": tracks,
                    "license_type": lic_type,
                    "license_version": lic_ver,
                    "license_url": canonical_lic_url,
                    "custom_credit_note": "",
                }
                self._save_album(album_record)
                inserted += 1
                self.saved_count += 1
                self._emit_progress(f"MusicBrainz saved [{lic_type}] {artist} — {title}")
        
        return inserted



def main() -> int:
    parser = argparse.ArgumentParser(
        description="open-camp: Targeted Bandcamp Creative Commons Scraper"
    )
    parser.add_argument(
        "--tags",
        type=str,
        default=None,
        help="Comma-separated priority genres (overrides scraper_config.json)",
    )
    parser.add_argument(
        "--licenses",
        type=str,
        default=None,
        help="Comma-separated CC licenses to retain (e.g. 'CC0,CC BY,CC BY-NC')",
    )
    parser.add_argument(
        "--artist",
        type=str,
        default=None,
        help="Bandcamp artist URL (e.g. https://holiznacc0.bandcamp.com) to index discography",
    )
    parser.add_argument(
        "--url",
        type=str,
        default=None,
        help="Single Bandcamp /album/... or /track/... URL to index immediately",
    )
    parser.add_argument(
        "--bandcamp-playlist",
        type=str,
        default=None,
        help="Public Bandcamp playlist or wishlist URL to import",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=None,
        help="Maximum number of new matching albums to index per run",
    )
    parser.add_argument(
        "--delay",
        type=float,
        default=None,
        help="Seconds between individual album page fetches",
    )
    parser.add_argument(
        "--seed-ccbc",
        action="store_true",
        help="Preload opencamp.db from the handeyeco/cc-bc GitHub dataset",
    )
    parser.add_argument(
        "--seed-musicbrainz",
        action="store_true",
        help="Index Bandcamp Creative Commons releases from the MusicBrainz API",
    )
    parser.add_argument(
        "--push",
        action="store_true",
        help="Push updated data/catalog.json to GitHub via REST API upon completion",
    )

    args = parser.parse_args()
    cfg = load_scraper_config()
    
    # Parse tags from CLI or config
    priority_tags = (
        [t.strip() for t in args.tags.split(",") if t.strip()]
        if args.tags
        else cfg.get("priority_tags", [])
    )
    
    # Parse licenses from CLI or config
    target_licenses = (
        [l.strip() for l in args.licenses.split(",") if l.strip()]
        if args.licenses
        else cfg.get("target_licenses", ALL_CC_LICENSES)
    )
    
    limit = args.limit if args.limit is not None else int(cfg.get("limit", 250))
    delay = args.delay if args.delay is not None else float(cfg.get("delay", 1.5))
    
    scraper = BandcampScraper(
        delay=delay,
        target_licenses=target_licenses,
    )
    
    try:
        # Handle seed operations
        if args.seed_ccbc:
            # cc-bc can use priority_tags for filtering
            seed_tags = [t.strip() for t in args.tags.split(",") if t.strip()] if args.tags else None
            scraper.seed_from_ccbc(limit=limit, priority_tags=seed_tags)
        
        if args.seed_musicbrainz:
            # MusicBrainz can use priority_tags for folk filtering
            scraper.seed_from_musicbrainz(limit=limit, tags=priority_tags)
        
        if not args.seed_ccbc and not args.seed_musicbrainz:
            if args.url:
                scraper.current_focus = f"url:{args.url}"
                scraper.process_release_url(args.url, force=True)
            elif args.bandcamp_playlist:
                scraper.import_bandcamp_playlist_or_wishlist(args.bandcamp_playlist)
            elif args.artist:
                scraper.scrape_artist(args.artist, limit=limit)
            else:
                scraper.scrape_priority_tags(priority_tags, limit=limit)
    except KeyboardInterrupt:
        logger.info("Interrupted by user (Ctrl+C); exporting progress to catalog.json...")
    finally:
        total = export_catalog_json(scraper.db_path)
        logger.info(
            "Run summary: evaluated=%d, newly_saved=%d, skipped_seen=%d, total_catalog=%d",
            scraper.evaluated_count,
            scraper.saved_count,
            scraper.skipped_seen_count,
            total,
        )
        if args.push:
            push_catalog_to_github()

    return 0


if __name__ == "__main__":
    sys.exit(main())
