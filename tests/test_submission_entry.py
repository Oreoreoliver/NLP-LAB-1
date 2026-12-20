"""Offline checks for the release entry points. No external service or user cache."""

import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

from scripts import replay_submission as replay
from scripts import run_chen_10x20 as launcher


class SubmissionTests(unittest.TestCase):
    def test_public_config_is_a_fresh_run(self):
        cfg = launcher.load(launcher.CONFIG)
        self.assertEqual(
            (cfg["representative_limit"], cfg["citation_limit"], cfg["min_citation_candidates"]),
            (10, 20, 10),
        )
        self.assertEqual(
            cfg["citation_screening"],
            {"pool_limit": 40, "discovery_limit": 200, "honor_verification_limit": 60},
        )
        for key in ("honors_file", "honor_announcements_file"):
            self.assertNotIn(key, cfg)

    def test_new_and_resume_prompts(self):
        name = "runs/chen10x20/fresh/input.json"
        key = "a" * 32
        start = launcher.render_prompt(name)
        resume = launcher.render_prompt(name, key)
        self.assertIn(name, start)
        self.assertNotIn(name, resume)
        self.assertIn(key, resume)
        for prompt in (start, resume):
            self.assertIn("adaptive=false", prompt)
            self.assertIn("finish_fulltext_review", prompt)
            self.assertIn("build_report.py", prompt)
            self.assertNotIn("{input_config}", prompt)
            self.assertNotIn("{run_id}", prompt)

    def test_status_never_starts_a_model(self):
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.object(launcher, "JOBS", Path(tmp)),
            patch.object(launcher.sys, "argv", ["launcher", "--status"]),
            patch.object(launcher, "dispatch_bin") as start,
            patch.object(launcher.os, "chdir"),
            redirect_stdout(io.StringIO()),
        ):
            launcher.main()
            start.assert_not_called()

    def test_manifest_cannot_escape_records(self):
        with tempfile.TemporaryDirectory() as tmp, self.assertRaises(ValueError):
            replay.within(Path(tmp), "../other-file")

    def test_replay_rejects_modified_records(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            run_id = "a" * 32
            run = base / "runs" / "dsh" / run_id
            run.mkdir(parents=True)
            (run / "record").write_bytes(b"edited")
            manifest = {
                "run_id": run_id,
                "final_export": "b" * 32,
                "files": [{"path": "record", "stored": "record", "sha256": "0" * 64, "size": 6}],
            }
            (base / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "Damaged record"):
                replay.verify(base)
