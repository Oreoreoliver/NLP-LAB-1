import hashlib
import json
import shlex
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from zipfile import ZipFile

from handoff.module4.package import package


class ModuleFourPackageTests(unittest.TestCase):
    def test_unpacked_pilot_rebuilds_from_archived_inputs_only(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            output = root / "pilot.zip"
            package(output, run=None, module3=root)
            with ZipFile(output) as archive:
                archive.extractall(root)
            manifest = json.loads((root / "manifest.json").read_text(encoding="utf-8"))
            self.assertTrue(manifest["pilot"])
            impact = json.loads((root / "report/coverage.json").read_text(encoding="utf-8"))["ecosystem_impact"]
            self.assertEqual((impact["record_count"], impact["excluded_count"]), (0, 2))
            report = (root / "report/report.html").read_text(encoding="utf-8")
            ecosystem = json.loads((root / "report/evidence.json").read_text(encoding="utf-8"))["ecosystem"]
            self.assertEqual(len(ecosystem), 2)
            for entry in ecosystem:
                self.assertTrue(entry["pilot_preview"])
                self.assertIn(entry["allowed_conclusion"], report)
                self.assertIn(f'dashboard/index.html?evidence={entry["ecosystem_evidence_id"]}&amp;target=W2882101086', report)
            for name, digest in manifest["sha256"].items():
                self.assertEqual(hashlib.sha256((root / name).read_bytes()).hexdigest(), digest, name)
            command = shlex.split(manifest["commands"][1])
            subprocess.run([sys.executable, "-B", *command[1:]], cwd=root, check=True, stdout=subprocess.DEVNULL)
            for path in (root / "report").rglob("*"):
                if path.is_file():
                    replay = root / "reproduced" / path.relative_to(root)
                    self.assertEqual(hashlib.sha256(path.read_bytes()).digest(),
                                     hashlib.sha256(replay.read_bytes()).digest(), path.name)
            with self.assertRaises(FileExistsError):
                package(output, run=None, module3=root)

    def test_run_archive_preserves_raw_decisions_and_rejects_unexplained_corrections(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            run = root / "run"
            result = run / "result"
            result.mkdir(parents=True)
            (run / "status.json").write_text('{"status":"complete"}', encoding="utf-8")
            data = {
                "input.json": {"citation_screening": {"pool_limit": 10}, "citation_limit": 1},
                "01_identity.json": {"identity": {"display_name": "Test scholar"}},
                "04_selected_works.json": {"works": [{"openalex_id": "W1", "title": "Test work"}]},
                "05_citing_candidates.json": [{"target_work_id": "W1", "source": "OpenAlex",
                    "retrieved_at": "2026-12-11", "matched_count": 1, "pool_count": 1, "unique_count": 1,
                    "candidates": [{"citing_work_id": "W2"}], "fulltext_handoff": [{"citing_work_id": "W2"}]}],
                "06_decisions.json": [{"action": "select_representatives"}],
                "unrelated.json": {"note": "outside the run contract"},
            }
            for name, content in data.items():
                (result / name).write_text(json.dumps(content), encoding="utf-8")
            source = root / "citation_evidence.jsonl"
            review = {"target_work_id": "W1", "citing_work_id": "W2", "fulltext": {"status": "unavailable"},
                      "manual_corrections": [{"field": "fulltext.status"}]}
            source.write_text(json.dumps(review), encoding="utf-8")
            output = root / "result.zip"
            with self.assertRaisesRegex(ValueError, "人工修正缺少理由"):
                package(output, run=run, module3=root)
            self.assertFalse(output.exists())
            review["manual_corrections"][0]["reason"] = "No accessible PDF"
            source.write_text(json.dumps(review), encoding="utf-8")
            package(output, run=run, module3=root)
            with ZipFile(output) as archive:
                self.assertNotIn("dsh/run/result/unrelated.json", archive.namelist())
                self.assertEqual(archive.read("inputs/citation_evidence.jsonl"), source.read_bytes())
                self.assertEqual(archive.read("dsh/run/result/06_decisions.json"), (result / "06_decisions.json").read_bytes())
                evidence = json.loads(archive.read("report/evidence.json"))
                self.assertEqual(evidence["run_id"], "run")
                self.assertEqual(evidence["papers"][0]["manual_corrections"], review["manual_corrections"])
