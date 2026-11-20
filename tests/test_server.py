#!/usr/bin/env python3
"""Offline unit tests for open-camp server.py (Studio Server API)."""

import os
import tempfile
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

import scraper as sc
import server as srv


class TestStudioServer(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self.tmpdir.name, "test_opencamp.db")
        self._data_dir_patch = patch.object(sc, "DEFAULT_DATA_DIR", self.tmpdir.name)
        self._repo_data_patch = patch.object(sc, "REPO_DATA_DIR", self.tmpdir.name)
        self._bootstrap_patch = patch.object(sc, "bootstrap_db_from_catalog", return_value=0)
        self._data_dir_patch.start()
        self._repo_data_patch.start()
        self._bootstrap_patch.start()
        sc.init_db(self.db_path)
        self.client = TestClient(srv.app)

    def tearDown(self):
        self._bootstrap_patch.stop()
        self._repo_data_patch.stop()
        self._data_dir_patch.stop()
        self.tmpdir.cleanup()

    def test_health_and_subpath_routing_and_cache_headers(self):
        r1 = self.client.get("/api/health")
        self.assertEqual(r1.status_code, 200)
        self.assertEqual(r1.json()["mode"], "studio")

        r2 = self.client.get("/open-camp/api/health")
        self.assertEqual(r2.status_code, 200)
        self.assertTrue(r2.json()["ok"])

        r_idx = self.client.get("/open-camp/")
        self.assertEqual(r_idx.status_code, 200)
        self.assertEqual(r_idx.headers.get("cache-control"), "no-cache")

    def test_playlists_merge_preserves_existing_cut_state(self):
        # First merge creates a custom playlist and item with usedInCut=True, note="keep me"
        payload1 = {
            "playlists": [
                {
                    "id": "pl_vlog",
                    "name": "Oregon Coast",
                    "tracks": [
                        {
                            "itemType": "track",
                            "albumUrl": "https://artist.bandcamp.com/album/pine",
                            "albumTitle": "Pine",
                            "trackTitle": "Mist",
                            "artist": "Artist",
                            "licenseType": "CC BY",
                            "licenseVersion": "4.0",
                            "licenseUrl": "https://creativecommons.org/licenses/by/4.0/",
                            "note": "keep me",
                            "usedInCut": True,
                            "timestamp": "0:45",
                        }
                    ],
                }
            ]
        }
        res1 = self.client.post("/api/playlists/merge", json=payload1)
        self.assertEqual(res1.status_code, 200)
        self.assertTrue(res1.json()["ok"])

        # Second merge (case-insensitive name match) tries to overwrite note/usedInCut;
        # existing SQLite values must be preserved.
        payload2 = {
            "playlists": [
                {
                    "id": "pl_other_client",
                    "name": "oregon coast",
                    "tracks": [
                        {
                            "itemType": "track",
                            "albumUrl": "https://artist.bandcamp.com/album/pine",
                            "albumTitle": "Pine",
                            "trackTitle": "Mist",
                            "artist": "Artist",
                            "note": "overwrite attempt",
                            "usedInCut": False,
                            "timestamp": "",
                        },
                        {
                            "itemType": "track",
                            "albumUrl": "https://artist.bandcamp.com/album/pine",
                            "albumTitle": "Pine",
                            "trackTitle": "Rain",
                            "artist": "Artist",
                            "note": "second track",
                            "usedInCut": False,
                        },
                    ],
                }
            ]
        }
        res2 = self.client.post("/api/playlists/merge", json=payload2)
        self.assertEqual(res2.status_code, 200)
        playlists = res2.json()["playlists"]
        oregon = next(p for p in playlists if p["name"] == "Oregon Coast")
        self.assertEqual(len(oregon["tracks"]), 2)
        mist = next(t for t in oregon["tracks"] if t["trackTitle"] == "Mist")
        self.assertTrue(mist["usedInCut"])
        self.assertEqual(mist["note"], "keep me")
        self.assertEqual(mist["timestamp"], "0:45")

    def test_scraper_config_and_status_and_sync_page(self):
        r_cfg = self.client.post(
            "/api/scraper/config",
            json={"priority_tags": ["folk", "ambient"], "limit": 42, "schedule_enabled": True},
        )
        self.assertEqual(r_cfg.status_code, 200)
        self.assertEqual(r_cfg.json()["limit"], 42)
        self.assertEqual(r_cfg.json()["priority_tags"], ["folk", "ambient"])

        r_get = self.client.get("/api/scraper/config")
        self.assertEqual(r_get.status_code, 200)
        self.assertEqual(r_get.json()["limit"], 42)

        r_st = self.client.get("/api/scraper/status")
        self.assertEqual(r_st.status_code, 200)
        self.assertFalse(r_st.json()["running"])
        self.assertTrue(r_st.json()["next_run_at"])

        r_sync = self.client.get("/sync?return=https://example.com")
        self.assertEqual(r_sync.status_code, 200)
        self.assertIn("api/playlists/merge", r_sync.text)

    def test_scraper_jobs_crud_and_run(self):
        from unittest.mock import patch

        r_list = self.client.get("/api/scraper/jobs")
        self.assertEqual(r_list.status_code, 200)
        initial_jobs = r_list.json()["jobs"]
        self.assertGreaterEqual(len(initial_jobs), 1)

        r_create = self.client.post(
            "/api/scraper/jobs",
            json={
                "name": "Enrich Nightly",
                "source": "enrich",
                "tags": ["ambient"],
                "limit": 100,
                "interval_hours": 12,
                "schedule_time": "04:00",
                "enabled": True,
                "auto_push_github": False,
            },
        )
        self.assertEqual(r_create.status_code, 200)
        job = r_create.json()["job"]
        job_id = job["id"]
        self.assertEqual(job["name"], "Enrich Nightly")
        self.assertEqual(job["source"], "enrich")

        r_update = self.client.put(
            f"/api/scraper/jobs/{job_id}",
            json={
                "name": "Enrich Nightly v2",
                "source": "enrich",
                "tags": ["ambient", "folk"],
                "limit": 150,
                "interval_hours": 24,
                "schedule_time": "05:00",
                "enabled": False,
                "auto_push_github": True,
            },
        )
        self.assertEqual(r_update.status_code, 200)
        updated = r_update.json()["job"]
        self.assertEqual(updated["name"], "Enrich Nightly v2")
        self.assertFalse(updated["enabled"])
        self.assertTrue(updated["auto_push_github"])

        with patch("server.start_background_scrape", return_value=True) as mock_run:
            r_run = self.client.post(f"/api/scraper/jobs/{job_id}/run")
            self.assertEqual(r_run.status_code, 200)
            self.assertEqual(r_run.json()["job_id"], job_id)
            mock_run.assert_called_once()

        r_del = self.client.delete(f"/api/scraper/jobs/{job_id}")
        self.assertEqual(r_del.status_code, 200)
        remaining_ids = [j["id"] for j in r_del.json()["jobs"]]
        self.assertNotIn(job_id, remaining_ids)


if __name__ == "__main__":
    unittest.main()
