#!/usr/bin/env python3
"""Offline unit tests for open-camp scraper.py."""

import base64
import json
import os
import sqlite3
import tempfile
import unittest
from unittest.mock import MagicMock, patch

from bs4 import BeautifulSoup

import scraper as sc


def _make_bandcamp_html(
    title: str = "Test Album",
    artist: str = "Test Artist",
    license_url: str = "https://creativecommons.org/licenses/by/4.0/",
    tags: list | None = None,
    embed_id: str = "1234567890",
) -> str:
    """Build minimal Bandcamp album HTML parseable by parse_album_html()."""
    tags = tags or ["ambient"]
    tag_links = "".join(f'<a class="tag" href="/tag/{t}">{t}</a>' for t in tags)
    tralbum = {
        "id": int(embed_id),
        "current": {"id": int(embed_id), "title": title, "minimum_price": 0.0},
        "artist": artist,
        "trackinfo": [{"title": "Track 1", "title_link": "/track/track-1", "duration": 120.0}],
    }
    tralbum_json = json.dumps(tralbum).replace('"', "&quot;")
    return f"""<!DOCTYPE html>
<html>
<head>
  <meta property="og:title" content="{title}, by {artist}" />
  <meta property="og:image" content="https://f4.bcbits.com/img/a123_10.jpg" />
  <meta itemprop="license" content="{license_url}" />
</head>
<body>
  <div id="name-section">
    <h2 class="trackTitle">{title}</h2>
    <h3>by <span><a href="/">{artist}</a></span></h3>
  </div>
  <div id="tralbumArt"><img src="https://f4.bcbits.com/img/a123_10.jpg" /></div>
  <div class="tralbumData tralbum-tags">{tag_links}</div>
  <div id="license"><a class="cc-icons" href="{license_url}">CC</a></div>
  <script type="text/javascript" data-tralbum="{tralbum_json}"></script>
</body>
</html>"""


class TestScraperUnit(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self.tmpdir.name, "test_opencamp.db")
        self.repo_data = os.path.join(self.tmpdir.name, "data")
        os.makedirs(self.repo_data, exist_ok=True)
        self._repo_data_patch = patch.object(sc, "REPO_DATA_DIR", self.repo_data)
        self._default_data_patch = patch.object(sc, "DEFAULT_DATA_DIR", self.repo_data)
        self._bootstrap_patch = patch.object(sc, "bootstrap_db_from_catalog", return_value=0)
        self._repo_data_patch.start()
        self._default_data_patch.start()
        self._bootstrap_patch.start()

    def tearDown(self):
        self._bootstrap_patch.stop()
        self._default_data_patch.stop()
        self._repo_data_patch.stop()
        self.tmpdir.cleanup()

    def test_license_normalization(self):
        s = sc.BandcampScraper(
            db_path=self.db_path,
            target_licenses=["cc0", "cc 0", "cc-by", "CC-BY-SA", "cc-by-nc-nd"],
        )
        self.assertEqual(
            s.target_licenses,
            {"CC0", "CC BY", "CC BY-SA", "CC BY-NC-ND"},
        )

    def test_resolve_musicbrainz_api_key_precedence(self):
        key_file = os.path.join(self.tmpdir.name, "MUSICBRAINZ_API_KEY")
        with open(key_file, "w", encoding="utf-8") as f:
            f.write("file-key-123\n")

        with patch.object(sc, "ROOT_DIR", self.tmpdir.name):
            # Explicit argument wins
            with patch.dict(os.environ, {"MUSICBRAINZ_API_KEY": "env-key-456"}):
                self.assertEqual(
                    sc.BandcampScraper._resolve_musicbrainz_api_key("arg-key-789"),
                    "arg-key-789",
                )
                # Env var wins over file
                self.assertEqual(
                    sc.BandcampScraper._resolve_musicbrainz_api_key(None),
                    "env-key-456",
                )
            # File fallback when env var is absent
            with patch.dict(os.environ, {}, clear=True):
                self.assertEqual(
                    sc.BandcampScraper._resolve_musicbrainz_api_key(None),
                    "file-key-123",
                )

    def test_process_release_url_tag_filter_does_not_save_non_matching(self):
        s = sc.BandcampScraper(
            db_path=self.db_path,
            delay=0.2,
            target_licenses=["CC0", "CC BY"],
        )
        html_noise = _make_bandcamp_html(title="Noise Track", tags=["noise", "drone"])
        html_folk = _make_bandcamp_html(title="Folk Song", tags=["acoustic"], embed_id="999")

        resp_noise = MagicMock(status_code=200, text=html_noise)
        resp_folk = MagicMock(status_code=200, text=html_folk)

        with patch.object(s, "fetch_with_stealth", side_effect=[resp_noise, resp_folk]), \
             patch("scraper.time.sleep"):
            res1 = s.process_release_url(
                "https://artist1.bandcamp.com/album/noise",
                tag_filter={"folk"},
            )
            res2 = s.process_release_url(
                "https://artist2.bandcamp.com/album/folk-song",
                tag_filter={"folk"},
                extra_tags={"folk"},
            )

        self.assertIsNone(res1)
        self.assertIsNotNone(res2)
        self.assertEqual(s.saved_count, 1)

        conn = sqlite3.connect(self.db_path)
        try:
            albums_count = conn.execute("SELECT COUNT(*) FROM albums").fetchone()[0]
            seen_status = conn.execute(
                "SELECT status FROM seen_urls WHERE album_url = ?",
                ("https://artist1.bandcamp.com/album/noise",),
            ).fetchone()[0]
        finally:
            conn.close()
        self.assertEqual(albums_count, 1)
        self.assertEqual(seen_status, "filtered_tags")

    def test_seed_from_musicbrainz_respects_limit_and_skips_seen_for_max_scans(self):
        # Create a fake REPO_DATA_DIR/catalog.json with one pre-existing URL
        with open(os.path.join(self.repo_data, "catalog.json"), "w", encoding="utf-8") as f:
            json.dump([{"album_url": "https://existing-json.bandcamp.com/album/already"}], f)

        s = sc.BandcampScraper(
            db_path=self.db_path,
            delay=0.2,
            target_licenses=["cc0", "cc-by"],
        )
        # Mark another URL as already seen in SQLite
        s._mark_seen("https://existing-db.bandcamp.com/album/already", "saved")

        # Mock MusicBrainz /ws/2/url and /ws/2/release responses
        def fake_mb_get(url, params, headers, max_retries=3):
            resp = MagicMock(status_code=200)
            if url.endswith("/ws/2/url"):
                res_url = params.get("resource", "")
                if "zero/1.0" in res_url:
                    resp.json.return_value = {
                        "relations": [
                            {"release": {"id": "mb-json-seen"}},
                            {"release": {"id": "mb-new-1"}},
                            {"release": {"id": "mb-new-3"}},
                        ]
                    }
                elif "by/4.0" in res_url:
                    resp.json.return_value = {
                        "relations": [
                            {"release": {"id": "mb-db-seen"}},
                            {"release": {"id": "mb-new-2"}},
                        ]
                    }
                else:
                    resp.json.return_value = {"relations": []}
                return resp

            mbid = url.rsplit("/", 1)[-1]
            url_map = {
                "mb-json-seen": "https://existing-json.bandcamp.com/album/already",
                "mb-db-seen": "https://existing-db.bandcamp.com/album/already",
                "mb-new-1": "https://new1.bandcamp.com/album/one",
                "mb-new-2": "https://new2.bandcamp.com/album/two",
                "mb-new-3": "https://new3.bandcamp.com/album/three",
            }
            resp.json.return_value = {
                "relations": [{"url": {"resource": url_map[mbid]}}],
                "tags": [{"name": "folk"}],
            }
            return resp

        html_ok = _make_bandcamp_html(
            title="New Folk",
            license_url="https://creativecommons.org/licenses/by/4.0/",
            tags=["folk"],
        )

        with patch.object(s, "_mb_get", side_effect=fake_mb_get), \
             patch.object(s, "fetch_with_stealth", return_value=MagicMock(status_code=200, text=html_ok)), \
             patch("scraper.time.sleep"):
            # max_scans=2 should skip the 2 already-seen URLs without counting them,
            # and stop after scanning the 2 new URLs (saving both).
            inserted = s.seed_from_musicbrainz(limit=5, tags=["folk"], max_scans=2)

        self.assertEqual(inserted, 2)
        self.assertEqual(s.skipped_seen_count, 2)
        conn = sqlite3.connect(self.db_path)
        try:
            albums_count = conn.execute("SELECT COUNT(*) FROM albums").fetchone()[0]
        finally:
            conn.close()
        self.assertEqual(albums_count, 2)

    def test_detect_license_all_cc_variants_and_cc0_fallback(self):
        cases = [
            ("https://creativecommons.org/publicdomain/zero/1.0/", "CC0", "1.0"),
            ("https://creativecommons.org/licenses/by/4.0/", "CC BY", "4.0"),
            ("https://creativecommons.org/licenses/by-sa/3.0/", "CC BY-SA", "3.0"),
            ("https://creativecommons.org/licenses/by-nd/4.0/", "CC BY-ND", "4.0"),
            ("https://creativecommons.org/licenses/by-nc/4.0/", "CC BY-NC", "4.0"),
            ("https://creativecommons.org/licenses/by-nc-sa/4.0/", "CC BY-NC-SA", "4.0"),
            ("https://creativecommons.org/licenses/by-nc-nd/4.0/", "CC BY-NC-ND", "4.0"),
        ]
        for lic_url, expected_type, expected_ver in cases:
            soup = BeautifulSoup(f'<a href="{lic_url}">CC</a>', "html.parser")
            res = sc.detect_license(soup, {}, [], "")
            self.assertEqual(res[:2], (expected_type, expected_ver))

        # CC0 fallback when footer says All Rights Reserved (no CC link) but tags/desc declare CC0
        arr_soup = BeautifulSoup("<footer>All Rights Reserved</footer>", "html.parser")
        self.assertIsNone(sc.detect_license(arr_soup, {}, ["folk"], "Just a normal album."))
        cc0_tag_res = sc.detect_license(arr_soup, {}, ["cc0", "folk"], "")
        self.assertEqual(cc0_tag_res[0], "CC0")
        cc0_desc_res = sc.detect_license(arr_soup, {}, [], "Released into the public domain.")
        self.assertEqual(cc0_desc_res[0], "CC0")

    def test_extract_custom_credit_note_and_normalize_url(self):
        desc = "Recorded in Portland. Please credit Artist Name when using in videos. Mastered 2025."
        note = sc.extract_custom_credit_note(desc)
        self.assertIn("Please credit Artist Name", note)
        self.assertNotIn("Recorded in Portland", note)

        self.assertEqual(
            sc.normalize_bandcamp_url("https://artist.bandcamp.com/album/demo/?from=search#top"),
            "https://artist.bandcamp.com/album/demo",
        )
        self.assertEqual(sc.normalize_bandcamp_url("not-a-url"), "")
        self.assertEqual(sc.parse_bandcamp_date("15 Nov 2026 00:00:00 GMT"), "2026-11-15")

    def test_mb_get_retries_503_and_respects_stop_check(self):
        s = sc.BandcampScraper(db_path=self.db_path, delay=0.2)
        resp_503 = MagicMock(status_code=503, headers={"Retry-After": "1"})
        resp_200 = MagicMock(status_code=200)

        with patch.object(s.session, "get", side_effect=[resp_503, resp_200]) as mock_get, \
             patch("scraper.time.sleep"):
            out = s._mb_get("https://musicbrainz.org/ws/2/url", {}, {})
        self.assertIs(out, resp_200)
        self.assertEqual(mock_get.call_count, 2)

        s_stopped = sc.BandcampScraper(db_path=self.db_path, delay=0.2, stop_check=lambda: True)
        with patch.object(s_stopped.session, "get") as mock_get_stopped:
            self.assertIsNone(s_stopped._mb_get("https://musicbrainz.org/ws/2/url", {}, {}))
        mock_get_stopped.assert_not_called()

    def test_seed_from_ccbc_filters_tags_and_licenses(self):
        s = sc.BandcampScraper(db_path=self.db_path, delay=0.2, target_licenses=["CC0", "CC BY"])

        licenses_payload = [
            {"bc_id": 1, "name": "by", "url": "https://creativecommons.org/licenses/by/4.0/"},
            {"bc_id": 2, "name": "by-nc-nd", "url": "https://creativecommons.org/licenses/by-nc-nd/4.0/"},
        ]
        tags_payload = [{"tag_id": 10, "name": "folk"}, {"tag_id": 20, "name": "metal"}]
        urls_payload = [
            {"url": "https://a.bandcamp.com/album/folk-by", "title": "Folk BY", "artist": "A", "license": 1, "tags": [10]},
            {"url": "https://b.bandcamp.com/album/metal-by", "title": "Metal BY", "artist": "B", "license": 1, "tags": [20]},
            {"url": "https://c.bandcamp.com/album/folk-nd", "title": "Folk ND", "artist": "C", "license": 2, "tags": [10]},
        ]

        def fake_get(url, timeout=30):
            r = MagicMock(status_code=200)
            if url.endswith("licenses.json"):
                r.json.return_value = licenses_payload
            elif url.endswith("tags.json"):
                r.json.return_value = tags_payload
            elif url.endswith("urls.json"):
                r.json.return_value = urls_payload
            return r

        with patch.object(s.session, "get", side_effect=fake_get):
            inserted = s.seed_from_ccbc(limit=10, priority_tags=["folk"])

        self.assertEqual(inserted, 1)
        albums = sc.get_all_albums(self.db_path)
        self.assertEqual(len(albums), 1)
        self.assertEqual(albums[0]["album_url"], "https://a.bandcamp.com/album/folk-by")

    def test_scrape_artist_extracts_grid_and_client_items(self):
        s = sc.BandcampScraper(db_path=self.db_path, delay=0.2, target_licenses=["CC BY"])
        artist_html = """
        <html><body>
          <ol id="music-grid" data-client-items='[{"page_url": "/album/extra-album"}]'>
            <li><a href="/album/first-album">First</a></li>
            <li><a href="/track/single-track">Single</a></li>
          </ol>
        </body></html>
        """
        resp = MagicMock(status_code=200, text=artist_html)
        with patch.object(s, "fetch_with_backoff", return_value=resp), \
             patch.object(s, "process_release_url", side_effect=lambda u: {"album_url": u}) as mock_proc:
            results = s.scrape_artist("https://demo.bandcamp.com", limit=10)

        self.assertEqual(len(results), 3)
        called_urls = [c.args[0] for c in mock_proc.call_args_list]
        self.assertEqual(
            called_urls,
            [
                "https://demo.bandcamp.com/album/first-album",
                "https://demo.bandcamp.com/track/single-track",
                "https://demo.bandcamp.com/album/extra-album",
            ],
        )

    def test_import_bandcamp_playlist_or_wishlist_parses_data_blob(self):
        s = sc.BandcampScraper(db_path=self.db_path, delay=0.2, target_licenses=["CC BY"])
        blob = {
            "playlist": {"title": "Trail Vibes"},
            "item_cache": {
                "1": {"item_url": "https://hiker.bandcamp.com/album/pine-trails"}
            },
        }
        blob_attr = json.dumps(blob).replace("'", "&#39;")
        pl_html = f"<html><body><div id='pagedata' data-blob='{blob_attr}'></div></body></html>"
        album_html = _make_bandcamp_html(title="Pine Trails", artist="Hiker", tags=["folk"])

        with patch.object(s, "fetch_with_backoff", return_value=MagicMock(status_code=200, text=pl_html)), \
             patch.object(s, "fetch_with_stealth", return_value=MagicMock(status_code=200, text=album_html)), \
             patch("scraper.time.sleep"):
            res = s.import_bandcamp_playlist_or_wishlist("https://bandcamp.com/user/playlist/trail-vibes")

        self.assertTrue(res["ok"])
        self.assertEqual(res["playlist_name"], "Trail Vibes")
        self.assertEqual(res["cc_imported_count"], 1)

        conn = sqlite3.connect(self.db_path)
        try:
            pl_row = conn.execute("SELECT name FROM playlists WHERE name = 'Trail Vibes'").fetchone()
            item_count = conn.execute("SELECT COUNT(*) FROM playlist_items").fetchone()[0]
        finally:
            conn.close()
        self.assertIsNotNone(pl_row)
        self.assertEqual(item_count, 1)

    def test_export_and_bootstrap_catalog_roundtrip_and_github_push(self):
        s = sc.BandcampScraper(db_path=self.db_path, delay=0.2)
        s._save_album({
            "album_url": "https://roundtrip.bandcamp.com/album/test",
            "title": "Roundtrip",
            "artist": "Tester",
            "embed_id": "4242",
            "cover_url": "https://f4.bcbits.com/img/a42_10.jpg",
            "tags": ["folk", "acoustic"],
            "minimum_price": 0.0,
            "release_date": "2026-11-15",
            "scraped_at": "2026-11-15T19:00:00Z",
            "tracks": [{"title": "Track A", "track_url": "https://roundtrip.bandcamp.com/album/test", "duration": 95.0}],
            "license_type": "CC BY",
            "license_version": "4.0",
            "license_url": "https://creativecommons.org/licenses/by/4.0/",
            "custom_credit_note": "Credit Tester",
        })

        exported_count = sc.export_catalog_json(db_path=self.db_path, data_dir=self.repo_data)
        self.assertEqual(exported_count, 1)

        # Bootstrap into a brand-new DB (temporarily stop _bootstrap_patch)
        self._bootstrap_patch.stop()
        try:
            fresh_db = os.path.join(self.tmpdir.name, "fresh.db")
            sc.init_db(fresh_db)
            fresh_albums = sc.get_all_albums(fresh_db)
        finally:
            self._bootstrap_patch.start()

        self.assertEqual(len(fresh_albums), 1)
        self.assertEqual(fresh_albums[0]["title"], "Roundtrip")
        self.assertEqual(fresh_albums[0]["tags"], ["folk", "acoustic"])

        # Mock GitHub Contents API GET (existing sha) + PUT
        get_resp = MagicMock(status_code=200)
        get_resp.json.return_value = {"sha": "abc123sha"}
        put_resp = MagicMock(status_code=200)
        put_resp.json.return_value = {"commit": {"sha": "def456commit"}}

        with patch("scraper.requests.get", return_value=get_resp), \
             patch("scraper.requests.put", return_value=put_resp) as mock_put:
            push_res = sc.push_catalog_to_github(
                data_dir=self.repo_data,
                github_token="ghp_testtoken",
                github_repo="mosswild/open-camp",
            )

        self.assertTrue(push_res["ok"])
        self.assertEqual(push_res["commit"], "def456c")
        sent_payload = mock_put.call_args.kwargs["json"]
        self.assertEqual(sent_payload["sha"], "abc123sha")
        decoded = json.loads(base64.b64decode(sent_payload["content"]).decode("utf-8"))
        self.assertEqual(decoded[0]["title"], "Roundtrip")

    def test_scrape_bandcamp_url_with_default_curl_cffi_stealth(self):
        from curl_cffi import requests as curl_requests

        # Ensure curl_cffi stealth is enabled by default even when PYBANDCAMP_TRANSPORT is unset
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("PYBANDCAMP_TRANSPORT", None)
            s = sc.BandcampScraper(db_path=self.db_path, delay=0.2)

        self.assertIsInstance(s.session, curl_requests.Session)
        album = s.process_release_url("https://holiznacc0.bandcamp.com/track/city-in-the-rearview")
        self.assertIsNotNone(album)
        self.assertEqual(album["artist"], "Holizna")
        self.assertEqual(album["title"], "City In The Rearview")
        self.assertTrue(album["license_type"].startswith("CC"))
        self.assertTrue(album["embed_id"])
        self.assertTrue(album["cover_url"])

    def test_multi_source_pipeline_ccbc_musicbrainz_and_urls_same_db(self):
        s = sc.BandcampScraper(
            db_path=self.db_path,
            delay=0.2,
            target_licenses=["cc0", "cc-by", "cc-by-sa"],
        )
        self.assertEqual(sc.get_all_albums(self.db_path), [])

        licenses_payload = [{"bc_id": 1, "name": "by", "url": "https://creativecommons.org/licenses/by/4.0/"}]
        tags_payload = [{"tag_id": 10, "name": "folk"}]

        rounds = [
            {
                "ccbc_urls": [
                    {"url": "https://ccbc1.bandcamp.com/album/one", "title": "CCBC One", "artist": "CCBC Artist", "license": 1, "tags": [10], "bc_id": 9001},
                    {"url": "https://shared.bandcamp.com/album/overlap", "title": "Shared Album", "artist": "Shared Artist", "license": 1, "tags": [10], "bc_id": 9002},
                ],
                "expected_ccbc_inserted": 2,
                "mb_zero_rels": [{"release": {"id": "mb-shared"}}, {"release": {"id": "mb-new-1"}}],
                "mb_by_rels": [{"release": {"id": "mb-new-2"}}],
                "mb_url_map": {
                    "mb-shared": "https://shared.bandcamp.com/album/overlap",
                    "mb-new-1": "https://mb1.bandcamp.com/album/mb-one",
                    "mb-new-2": "https://mb2.bandcamp.com/album/mb-two",
                },
                "mb_htmls": [
                    _make_bandcamp_html(
                        title="MB One",
                        artist="MB Artist 1",
                        license_url="https://creativecommons.org/publicdomain/zero/1.0/",
                        tags=["ambient"],
                        embed_id="1001",
                    ),
                    _make_bandcamp_html(
                        title="MB Two",
                        artist="MB Artist 2",
                        license_url="https://creativecommons.org/licenses/by-sa/4.0/",
                        tags=["folk"],
                        embed_id="1002",
                    ),
                ],
                "expected_mb_inserted": 2,
                "dup_url": "https://mb1.bandcamp.com/album/mb-one",
                "direct_url": "https://direct1.bandcamp.com/track/solo",
                "direct_html": _make_bandcamp_html(
                    title="Direct Solo",
                    artist="Direct Artist",
                    license_url="https://creativecommons.org/licenses/by/4.0/",
                    tags=["acoustic"],
                    embed_id="2001",
                ),
                "expected_total": 5,
            },
            {
                "ccbc_urls": [
                    {"url": "https://ccbc1.bandcamp.com/album/one", "title": "CCBC One", "artist": "CCBC Artist", "license": 1, "tags": [10], "bc_id": 9001},
                    {"url": "https://ccbc2.bandcamp.com/album/two", "title": "CCBC Two", "artist": "CCBC Artist 2", "license": 1, "tags": [10], "bc_id": 9003},
                ],
                "expected_ccbc_inserted": 1,
                "mb_zero_rels": [{"release": {"id": "mb-new-1"}}, {"release": {"id": "mb-new-3"}}],
                "mb_by_rels": [],
                "mb_url_map": {
                    "mb-new-1": "https://mb1.bandcamp.com/album/mb-one",
                    "mb-new-3": "https://mb3.bandcamp.com/album/mb-three",
                },
                "mb_htmls": [
                    _make_bandcamp_html(
                        title="MB Three",
                        artist="MB Artist 3",
                        license_url="https://creativecommons.org/publicdomain/zero/1.0/",
                        tags=["folk"],
                        embed_id="1003",
                    ),
                ],
                "expected_mb_inserted": 1,
                "dup_url": "https://direct1.bandcamp.com/track/solo",
                "direct_url": "https://direct2.bandcamp.com/track/duo",
                "direct_html": _make_bandcamp_html(
                    title="Direct Duo",
                    artist="Direct Artist 2",
                    license_url="https://creativecommons.org/licenses/by-sa/4.0/",
                    tags=["acoustic"],
                    embed_id="2002",
                ),
                "expected_total": 8,
            },
        ]

        for cfg in rounds:
            def fake_ccbc_get(url, timeout=30, _urls=cfg["ccbc_urls"]):
                r = MagicMock(status_code=200)
                if url.endswith("licenses.json"):
                    r.json.return_value = licenses_payload
                elif url.endswith("tags.json"):
                    r.json.return_value = tags_payload
                elif url.endswith("urls.json"):
                    r.json.return_value = _urls
                return r

            with patch.object(s.session, "get", side_effect=fake_ccbc_get):
                ccbc_inserted = s.seed_from_ccbc(limit=10)
            self.assertEqual(ccbc_inserted, cfg["expected_ccbc_inserted"])

            def fake_mb_get(url, params, headers, max_retries=3, _cfg=cfg):
                resp = MagicMock(status_code=200)
                if url.endswith("/ws/2/url"):
                    res_url = params.get("resource", "")
                    if "zero/1.0" in res_url:
                        resp.json.return_value = {"relations": _cfg["mb_zero_rels"]}
                    elif "by/4.0" in res_url:
                        resp.json.return_value = {"relations": _cfg["mb_by_rels"]}
                    else:
                        resp.json.return_value = {"relations": []}
                    return resp

                mbid = url.rsplit("/", 1)[-1]
                resp.json.return_value = {
                    "relations": [{"url": {"resource": _cfg["mb_url_map"][mbid]}}],
                    "tags": [],
                }
                return resp

            with patch.object(s, "_mb_get", side_effect=fake_mb_get), \
                 patch.object(s, "fetch_with_stealth", side_effect=[
                     MagicMock(status_code=200, text=h) for h in cfg["mb_htmls"]
                 ]), \
                 patch("scraper.time.sleep"):
                mb_inserted = s.seed_from_musicbrainz(limit=10)
            self.assertEqual(mb_inserted, cfg["expected_mb_inserted"])

            with patch.object(s, "fetch_with_stealth", return_value=MagicMock(status_code=200, text=cfg["direct_html"])), \
                 patch("scraper.time.sleep"):
                dup = s.process_release_url(cfg["dup_url"])
                direct = s.process_release_url(cfg["direct_url"])

            self.assertIsNotNone(dup)
            self.assertIsNotNone(direct)
            self.assertEqual(len(sc.get_all_albums(self.db_path)), cfg["expected_total"])

        # Verify all 8 records in DB and exported catalog.json
        all_albums = sc.get_all_albums(self.db_path)
        self.assertEqual(len(all_albums), 8)
        by_url = {a["album_url"]: a for a in all_albums}
        self.assertEqual(
            set(by_url.keys()),
            {
                "https://ccbc1.bandcamp.com/album/one",
                "https://ccbc2.bandcamp.com/album/two",
                "https://shared.bandcamp.com/album/overlap",
                "https://mb1.bandcamp.com/album/mb-one",
                "https://mb2.bandcamp.com/album/mb-two",
                "https://mb3.bandcamp.com/album/mb-three",
                "https://direct1.bandcamp.com/track/solo",
                "https://direct2.bandcamp.com/track/duo",
            },
        )

        for album in all_albums:
            for required in ("album_url", "title", "artist", "license_type", "license_url", "scraped_at"):
                self.assertTrue(album.get(required), f"Missing {required} on {album.get('album_url')}")
            self.assertIsInstance(album["tags"], list)

        for scraped_url in (
            "https://mb1.bandcamp.com/album/mb-one",
            "https://mb2.bandcamp.com/album/mb-two",
            "https://mb3.bandcamp.com/album/mb-three",
            "https://direct1.bandcamp.com/track/solo",
            "https://direct2.bandcamp.com/track/duo",
        ):
            rec = by_url[scraped_url]
            self.assertTrue(rec["embed_id"])
            self.assertTrue(rec["cover_url"])
            self.assertGreaterEqual(len(rec["tracks"]), 1)

        exported = sc.export_catalog_json(db_path=self.db_path, data_dir=self.repo_data)
        self.assertEqual(exported, 8)
        with open(os.path.join(self.repo_data, "catalog.json"), "r", encoding="utf-8") as cf:
            cat_rows = json.load(cf)
        self.assertEqual(len(cat_rows), 8)

    def test_enrich_missing_metadata_updates_ccbc_rows_only(self):
        s = sc.BandcampScraper(db_path=self.db_path, delay=0.2, target_licenses=["CC BY"])
        # 1. Seed 1 unenriched row via cc-bc (cover_url='', release_date='')
        licenses_payload = [{"bc_id": 1, "name": "by", "url": "https://creativecommons.org/licenses/by/4.0/"}]
        tags_payload = [{"tag_id": 10, "name": "folk"}]
        urls_payload = [
            {"url": "https://ccbc-enrich.bandcamp.com/album/raw", "title": "Raw Title", "artist": "Raw Artist", "license": 1, "tags": [10]},
        ]

        def fake_ccbc_get(url, timeout=30):
            r = MagicMock(status_code=200)
            if url.endswith("licenses.json"):
                r.json.return_value = licenses_payload
            elif url.endswith("tags.json"):
                r.json.return_value = tags_payload
            elif url.endswith("urls.json"):
                r.json.return_value = urls_payload
            return r

        with patch.object(s.session, "get", side_effect=fake_ccbc_get):
            self.assertEqual(s.seed_from_ccbc(limit=None), 1)

        raw_alb = sc.get_all_albums(self.db_path)[0]
        self.assertEqual(raw_alb["source"], "cc-bc")
        self.assertFalse(raw_alb["enriched"])

        # 2. Enrich missing metadata from Bandcamp HTML
        enriched_html = _make_bandcamp_html(
            title="Enriched Title",
            artist="Enriched Artist",
            license_url="https://creativecommons.org/licenses/by/4.0/",
            tags=["folk"],
            embed_id="7777",
        )
        with patch.object(s, "fetch_with_stealth", return_value=MagicMock(status_code=200, text=enriched_html)), \
             patch("scraper.time.sleep"):
            enriched_count = s.enrich_missing_metadata(limit=10)
            second_count = s.enrich_missing_metadata(limit=10)

        self.assertEqual(enriched_count, 1)
        self.assertEqual(second_count, 0)
        alb = sc.get_all_albums(self.db_path)[0]
        self.assertEqual(alb["title"], "Enriched Title")
        self.assertEqual(alb["source"], "cc-bc")
        self.assertTrue(alb["enriched"])
        self.assertTrue(alb["cover_url"])
        self.assertEqual(alb["tracks"][0]["duration"], 120.0)

    def test_chunked_export_and_bootstrap_roundtrip(self):
        s = sc.BandcampScraper(db_path=self.db_path, delay=0.2)
        for i in range(5):
            s._save_album({
                "album_url": f"https://chunk{i}.bandcamp.com/album/a{i}",
                "title": f"Album {i}",
                "artist": f"Artist {i}",
                "embed_id": str(1000 + i),
                "cover_url": "",
                "tags": ["folk"],
                "minimum_price": 0.0,
                "release_date": "",
                "scraped_at": f"2026-11-15T19:00:0{i}Z",
                "tracks": [{"title": f"Track {i}", "track_url": f"https://chunk{i}.bandcamp.com/album/a{i}", "duration": 0.0}],
                "license_type": "CC BY",
                "license_version": "4.0",
                "license_url": "https://creativecommons.org/licenses/by/4.0/",
                "custom_credit_note": "",
            })
        # Unplayable row (no embed_id) should be excluded from export
        s._save_album({
            "album_url": "https://noembed.bandcamp.com/album/skip",
            "title": "No Embed",
            "artist": "Skip",
            "embed_id": "",
            "cover_url": "",
            "tags": [],
            "minimum_price": 0.0,
            "release_date": "",
            "scraped_at": "2026-11-15T19:00:09Z",
            "tracks": [],
            "license_type": "CC0",
            "license_version": "1.0",
            "license_url": "https://creativecommons.org/publicdomain/zero/1.0/",
            "custom_credit_note": "",
        })

        exported = sc.export_catalog_json(db_path=self.db_path, data_dir=self.repo_data, chunk_size=2)
        self.assertEqual(exported, 5)
        with open(os.path.join(self.repo_data, "catalog_manifest.json"), "r", encoding="utf-8") as mf:
            manifest = json.load(mf)
        self.assertEqual(manifest["total_albums"], 5)
        self.assertEqual(manifest["chunks"], ["catalog_001.json", "catalog_002.json", "catalog_003.json"])

        self._bootstrap_patch.stop()
        try:
            fresh_db = os.path.join(self.tmpdir.name, "fresh_chunked.db")
            sc.init_db(fresh_db)
            bootstrapped = sc.get_all_albums(fresh_db)
        finally:
            self._bootstrap_patch.start()
        self.assertEqual(len(bootstrapped), 5)

    def test_seed_from_musicbrainz_caches_seen_mbids_across_runs(self):
        s = sc.BandcampScraper(db_path=self.db_path, delay=0.2, target_licenses=["CC BY"])
        release_calls = []

        def fake_mb_get(url, params=None, headers=None, timeout=15):
            resp = MagicMock()
            resp.status_code = 200
            if url.endswith("/ws/2/url"):
                res_url = (params or {}).get("resource", "")
                if res_url == "https://creativecommons.org/licenses/by/4.0/":
                    resp.json.return_value = {
                        "relations": [
                            {"release": {"id": "mbid-nobc"}},
                            {"release": {"id": "mbid-ambient"}},
                            {"release": {"id": "mbid-folk"}},
                        ]
                    }
                else:
                    resp.json.return_value = {"relations": []}
                return resp

            mbid = url.rsplit("/", 1)[-1]
            release_calls.append(mbid)
            if mbid == "mbid-nobc":
                resp.json.return_value = {"relations": [], "tags": []}
            elif mbid == "mbid-ambient":
                resp.json.return_value = {
                    "relations": [{"url": {"resource": "https://amb.bandcamp.com/album/drone"}}],
                    "tags": [{"name": "ambient"}],
                }
            else:
                resp.json.return_value = {
                    "relations": [{"url": {"resource": "https://flk.bandcamp.com/album/acoustic"}}],
                    "tags": [{"name": "folk"}],
                }
            return resp

        amb_html = _make_bandcamp_html(
            title="Drone",
            artist="Amb",
            license_url="https://creativecommons.org/licenses/by/4.0/",
            tags=["ambient"],
            embed_id="501",
        )
        flk_html = _make_bandcamp_html(
            title="Acoustic",
            artist="Flk",
            license_url="https://creativecommons.org/licenses/by/4.0/",
            tags=["folk"],
            embed_id="502",
        )

        def fake_fetch(url):
            return MagicMock(status_code=200, text=amb_html if "amb.bandcamp.com" in url else flk_html)

        # Run 1: filter=folk -> mbid-nobc (no_bandcamp), mbid-ambient (tag_mismatch), mbid-folk (saved)
        with patch.object(s, "_mb_get", side_effect=fake_mb_get), \
             patch.object(s, "fetch_with_stealth", side_effect=fake_fetch), \
             patch("scraper.time.sleep"):
            inserted1 = s.seed_from_musicbrainz(limit=10, tags=["folk"])
        self.assertEqual(inserted1, 1)
        self.assertEqual(release_calls, ["mbid-nobc", "mbid-ambient", "mbid-folk"])

        # Run 2: zero /ws/2/release/ calls because all 3 MBIDs are cached in seen_mbids
        release_calls.clear()
        with patch.object(s, "_mb_get", side_effect=fake_mb_get), \
             patch("scraper.time.sleep"):
            inserted2 = s.seed_from_musicbrainz(limit=10, tags=["folk"])
        self.assertEqual(inserted2, 0)
        self.assertEqual(release_calls, [])

        by_url = {a["album_url"]: a for a in sc.get_all_albums(self.db_path)}
        self.assertEqual(by_url["https://flk.bandcamp.com/album/acoustic"]["source"], "musicbrainz")

    def test_detect_license_royalty_free_and_dmca_safe(self):
        soup = BeautifulSoup("<html></html>", "html.parser")
        self.assertEqual(
            sc.detect_license(soup, {}, ["dmca-safe", "lofi"], ""),
            ("Royalty-Free", "1.0", ""),
        )
        self.assertEqual(
            sc.detect_license(
                soup,
                {"publisher": {"description": "100% copyright-free music safe for Twitch and YouTube."}},
                ["chill"],
                "",
            ),
            ("Royalty-Free", "1.0", ""),
        )
        self.assertIsNone(sc.detect_license(soup, {}, ["electronic"], "All rights reserved."))

    def test_seed_from_musicbrainz_queries_royalty_free_tags(self):
        s = sc.BandcampScraper(db_path=self.db_path, delay=0.2, target_licenses=["Royalty-Free"])

        def fake_mb_get(url, params=None, headers=None, timeout=15):
            resp = MagicMock()
            resp.status_code = 200
            if url.endswith("/ws/2/release"):
                resp.json.return_value = {"releases": [{"id": "rf-mbid-1"}]}
                return resp
            resp.json.return_value = {
                "relations": [{"url": {"resource": "https://rfband.bandcamp.com/album/stream-safe"}}],
                "tags": [{"name": "royalty-free"}],
            }
            return resp

        rf_html = _make_bandcamp_html(
            title="Stream Safe",
            artist="RF Band",
            license_url="",
            tags=["royalty-free"],
            embed_id="601",
        )
        # _make_bandcamp_html defaults to CC BY if license_url="", so let's ensure no CC link in HTML:
        rf_html = rf_html.replace("https://creativecommons.org/licenses/by/4.0/", "")

        with patch.object(s, "_mb_get", side_effect=fake_mb_get), \
             patch.object(s, "fetch_with_stealth", return_value=MagicMock(status_code=200, text=rf_html)), \
             patch("scraper.time.sleep"):
            inserted = s.seed_from_musicbrainz(limit=5)
        self.assertEqual(inserted, 1)
        by_url = {a["album_url"]: a for a in sc.get_all_albums(self.db_path)}
        self.assertEqual(by_url["https://rfband.bandcamp.com/album/stream-safe"]["license_type"], "Royalty-Free")

    def test_negative_tag_exclusions_in_scraper(self):
        inc, exc = sc.parse_tag_filter(["folk", "acoustic", "-metal", " -noise "])
        self.assertEqual(inc, {"folk", "acoustic"})
        self.assertEqual(exc, {"metal", "noise"})
        self.assertTrue(sc.matches_tag_filter({"folk", "indie"}, inc, exc))
        self.assertFalse(sc.matches_tag_filter({"folk", "metal"}, inc, exc))
        self.assertTrue(sc.matches_tag_filter({"jazz"}, set(), exc))
        self.assertFalse(sc.matches_tag_filter({"noise"}, set(), exc))


if __name__ == "__main__":
    unittest.main()
