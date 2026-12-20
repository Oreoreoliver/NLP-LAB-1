"""Offline coverage of quota handling, same-run resumption, and concurrent MCP calls."""
import asyncio
from contextlib import closing, redirect_stdout
from io import BytesIO, StringIO
import json
import os
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import threading
import unittest
from unittest.mock import patch
from urllib.error import HTTPError

import requests

from fetch_citing_works import openalex_json
from integrations import configure_openalex as config, dsh_mcp as api
from handoff.module3.mcp_review import dispatch
from scholar_profile_v2.config import PipelineConfig
from scholar_profile_v2.http_client import CachedHttpClient, HttpError
from scholar_profile_v2.openalex_limits import OpenAlexPause
from scholar_profile_v2.store import StateStore
from staged_retrieval import StagedRun

RID = "f" * 32
URL = "https://api.openalex.org/authors"
TEST_KEY = "unit-test-only"
DAILY = {"reason": "daily_budget"}


def response(status, payload, headers=None):
    result = requests.Response()
    result.status_code = status
    result.url = URL + "?api_key=" + TEST_KEY
    result._content = json.dumps(payload).encode()
    result._content_consumed = True
    result.headers.update(headers or {})
    return result


class TestQuota(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        cfg = PipelineConfig.from_env(self.root, self.root)
        self.client = CachedHttpClient(cfg, StateStore(self.root / "state.sqlite3"))

    def test_daily_pause_releases_host_and_does_not_retry(self):
        limited = response(429, DAILY, {"Retry-After": "79993"})
        with (patch("requests.Session.get", return_value=limited) as get,
              patch("scholar_profile_v2.http_client.time.sleep") as sleep):
            with self.assertRaises(OpenAlexPause) as caught:
                self.client.get_json(URL, params={"api_key": TEST_KEY})
            get.assert_called_once()
            sleep.assert_not_called()
            self.assertEqual(caught.exception.reason, "daily_budget")
            self.assertNotIn(TEST_KEY, str(caught.exception))
        with self.client.store.connection() as db:
            self.assertEqual(db.execute("select count(*) from host_leases").fetchone()[0], 0)

    def test_forward_citations_pause_before_generic_url_error(self):
        error = HTTPError(URL, 429, "", {"X-RateLimit-Reset": "70000"}, BytesIO(json.dumps(DAILY).encode()))
        with patch("fetch_citing_works.urlopen", side_effect=error) as get:
            with self.assertRaisesRegex(OpenAlexPause, "daily_budget"):
                openalex_json(URL)
            get.assert_called_once()

    def test_short_throttle_retries_and_public_cache_survives_new_key(self):
        short = response(429, {"reason": "requests_per_second"}, {"Retry-After": "0"})
        with patch("requests.Session.get", side_effect=[short, response(200, {"results": []})]) as get:
            self.client.get_json(URL, params={"select": "id"})
            hit = self.client.get(URL, params={"api_key": TEST_KEY, "select": "id"})
            self.assertTrue(hit.from_cache)
            self.assertNotIn(TEST_KEY, hit.url)
            self.assertEqual(get.call_count, 2)

    def test_key_rejected_and_transport_errors_are_safe(self):
        with patch("requests.Session.get", return_value=response(401, {})) as get:
            with self.assertRaisesRegex(OpenAlexPause, "authentication_failed"):
                self.client.get_json(URL, params={"api_key": TEST_KEY})
            get.assert_called_once()
        self.client.config.request_retries = 0
        with patch("requests.Session.get", side_effect=requests.ConnectionError("query=" + TEST_KEY)):
            with self.assertRaises(HttpError) as raised:
                self.client.get_json(URL, params={"api_key": TEST_KEY})
            self.assertNotIn(TEST_KEY, str(raised.exception))

    def test_only_verified_key_saved_and_loaded_by_server(self):
        env = self.root / ".env"
        env.write_text("OTHER=keep\n", encoding="utf8")
        with (patch.object(config, "ENV_FILE", env), patch.object(os, "environ", {**os.environ, config.NAME: TEST_KEY}),
              patch("sys.argv", ["configure_openalex", "--from-env"]),
              patch("requests.get") as get, redirect_stdout(StringIO()) as output):
            get.return_value = response(401, {"message": TEST_KEY})
            with self.assertRaises(SystemExit):
                config.main()
            self.assertEqual(env.read_text(encoding="utf8"), "OTHER=keep\n")
            get.return_value = response(200, {"api_key": TEST_KEY, "rate_limit": {"daily_remaining_usd": .9}})
            config.main()
            self.assertIn("OTHER=keep", env.read_text(encoding="utf8"))
            del os.environ[config.NAME]
            api.load_mcp_key()
            self.assertEqual(os.environ[config.NAME], TEST_KEY)
            self.assertNotIn(TEST_KEY, output.getvalue())


class TestRun(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        self.enterContext(patch.object(api, "ROOT", root))
        self.enterContext(patch.object(api, "RUNS", root / "runs"))
        self.enterContext(patch.object(os, "environ", {
            **os.environ, "NLP_RETRIEVAL_CACHE": str(root / "cache"), "OPENALEX_API_KEY": ""}))
        self.run_dir = api.RUNS / RID
        self.run_dir.mkdir(parents=True)
        self.run_state = api.staged_run(RID)
        self.run_state.result.mkdir()
        self.run_state.transition({"stage": "representatives_selected"}, "representatives_selected")

    async def test_cancelled_caller_cannot_duplicate_worker_or_hold_sqlite(self):
        started, release = threading.Event(), threading.Event()

        def slow_worker():
            started.set()
            if not release.wait(10):
                raise RuntimeError("test worker timed out")
            return {"stage": "citation_review"}

        with patch.object(StagedRun, "search", side_effect=slow_worker) as search:
            task = asyncio.create_task(api.search_citing_works(RID))
            try:
                self.assertTrue(await asyncio.to_thread(started.wait, 3))
                task.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await task
                with closing(sqlite3.connect(self.run_dir / "stages.sqlite3", timeout=0)) as db:
                    db.execute("begin immediate")
                self.assertEqual((await api.search_citing_works(RID))["status"], "in_progress")
                self.assertEqual((await api.get_retrieval_summary(RID))["status"], "in_progress")
                self.assertEqual(dispatch(api.RUNS, RID, "tasks")["status"], "in_progress")
                search.assert_called_once()
            finally:
                release.set()
                await asyncio.gather(*api._PENDING)
            self.assertEqual((await api.get_retrieval_summary(RID))["status"], "representatives_selected")

    async def test_first_identity_pause_preserves_run_id(self):
        self.enterContext(patch("scholar_profile_v2.identity.IdentityResolver._dblp_candidates", return_value=[]))
        cfg = {"name": "Test Person", "hints": {"openalex_id": "A123"}}
        api.write_run_json(api.ROOT / "input.json", cfg)
        with patch("requests.Session.get", return_value=response(429, DAILY, {"Retry-After": "600"})):
            paused = await api.resolve_identity(input_config="input.json")
        self.assertEqual(paused["status"], "paused")
        self.assertEqual(paused["stage"], "identity_pending")
        os.environ["OPENALEX_API_KEY"] = TEST_KEY
        with patch("requests.Session.get", return_value=response(200, {
                "id": "https://openalex.org/A123", "display_name": "Test Person"})) as get:
            resumed = await api.resolve_identity(run_id=paused["run_id"])
        self.assertEqual(resumed["run_id"], paused["run_id"])
        self.assertEqual(get.call_args.kwargs["params"]["api_key"], TEST_KEY)

    async def test_pause_resume_uses_only_unfinished_author_batch(self):
        run = self.run_state
        queue = {"target_work_id": "https://openalex.org/W1", "authors_needing_review": [
            {"author": {"name": str(i), "id": f"A{i}"}, "citing_work_ids": ["W2"], "max_relevance": .1}
            for i in range(1, 102)]}
        calls = []

        def request(url, *, params, **kw):
            ids = params["filter"].split(":")[1].split("|")
            calls.append(len(ids))
            if len(calls) == 2:
                return response(429, DAILY, {"Retry-After": "40000"})
            return response(200, {"results": [{"id": i.upper()} for i in ids]})

        class Args:
            output_dir = run.result
            cache_dir = run.cache_dir

        def build():
            run.build_author_registry(Args, [queue])
            return {"status": "done"}

        with (patch.object(StagedRun, "search", side_effect=build),
              patch("requests.Session.get", side_effect=request)):
            paused = await api.search_citing_works(RID)
            self.assertEqual(paused["author_progress"]["profiles_loaded"], 100)
            self.assertFalse((run.result / "07_author_screening.json").exists())
            self.assertFalse((await api.get_retrieval_summary(RID))["resumable"])
            self.assertEqual((await api.search_citing_works(RID))["status"], "paused")
            self.assertEqual(calls, [100, 1])
            os.environ["OPENALEX_API_KEY"] = TEST_KEY
            Args.cache_dir = run.cache_dir.parent / "empty-cache"
            self.assertTrue((await api.get_retrieval_summary(RID))["resumable"])
            self.assertEqual((await api.search_citing_works(RID))["status"], "done")
            self.assertEqual(calls, [100, 1, 1])
            self.assertEqual(len(api.read_json(run.result / "07_author_screening.json")["authors"]), 101)
