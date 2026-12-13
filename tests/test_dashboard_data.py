import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from dashboard.build_dashboard_data import DATA_GLOBAL, pack


ROOT = Path(__file__).resolve().parents[1]


class DashboardDataTests(unittest.TestCase):
    def _prepare(self, root: Path, ecosystem: str | None = None) -> Path:
        data_dir = root / "out"
        data_dir.mkdir()
        row = {
            "target_work_id": "W-target",
            "citing_work_id": "W-citing",
            "source_kind": "formal",
            "occurrences": [{"evidence_id": "E-1", "excerpt": "uses </script><!--", "labels": []}],
        }
        (data_dir / "ledger.jsonl").write_text(json.dumps(row, ensure_ascii=False) + "\n", encoding="utf-8")
        (data_dir / "coverage.json").write_text(json.dumps({"scope": "formal_records_only"}), encoding="utf-8")
        if ecosystem is not None:
            (data_dir / "ecosystem_evidence.jsonl").write_text(ecosystem, encoding="utf-8")
        return data_dir

    def test_pack_keeps_backend_values_and_escapes_script_terminators(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            data_dir = self._prepare(root, ecosystem=json.dumps({"target_work_id": "W-target"}) + "\n")
            output = root / "data.js"

            payload = pack(data_dir, output)
            text = output.read_text(encoding="utf-8")

        self.assertEqual(payload["ledger"][0]["occurrences"][0]["evidence_id"], "E-1")
        self.assertEqual(payload["coverage"], {"scope": "formal_records_only"})
        self.assertEqual(len(payload["ecosystem"]), 1)
        self.assertTrue(text.startswith(f"window.{DATA_GLOBAL} = "))
        self.assertNotIn("</script>", text)
        self.assertNotIn("<!--", text)
        self.assertIn("<\\/script>", text)

    def test_pack_is_deterministic_and_tolerates_missing_ecosystem_file(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            data_dir = self._prepare(root)
            first = root / "first.js"
            second = root / "second.js"

            payload = pack(data_dir, first)
            pack(data_dir, second)

            self.assertEqual(payload["ecosystem"], [])
            self.assertEqual(payload["graph_candidates"], [])
            self.assertIsNone(payload["source"]["ecosystem_file"])
            self.assertEqual(first.read_text(encoding="utf-8"), second.read_text(encoding="utf-8"))

    def test_pack_formal_retrieval_deduplicates_pairs_and_preserves_sourced_honors(self):
        honor = {
            "name": "First Author", "honor": "Fellow", "source_url": "https://example.org/fellow",
            "award_year": 2024, "timing": "after_publication", "status": "source_verified",
        }
        other_honor = {
            "author": {"name": "Second Author", "id": "https://openalex.org/A1"},
            "honor": "Research Medal", "source_url": "https://example.org/medal",
            "award_year": None, "timing": "unknown", "status": "source_verified",
        }
        candidate = {
            "citing_work_id": "https://openalex.org/W201",
            "title": "Citing paper", "doi": "https://doi.org/10.1000/example", "publication_year": 2023,
            "screening": {"priority_score": 0.61, "score_contributions": {"relevance": 0.49, "prestige": 0.12}},
            "honors": [
                honor, {**honor, "source_url": None}, {**honor, "honor": ""},
                {**honor, "source_url": "javascript:alert(1)"}, {**honor, "source_url": "https://["},
                {**honor, "status": "needs_review"},
            ],
        }
        groups = [
            {
                "target_work_id": "https://openalex.org/W101", "target_title": "Target paper",
                "candidates": [candidate],
                "outside_budget": [{"citing_work_id": "W202", "screening": {"priority_score": 0}}],
                "important_scholar_citations": [
                    {**candidate, "citing_work_id": "W201", "honors": [honor, other_honor]},
                    {"citing_work_id": "https://openalex.org/W202", "honors": [honor]},
                    {"citing_work_id": "W203", "honors": [honor], "screening": {"priority_score": "0.5"}},
                ],
                "fulltext_handoff": [{"citing_work_id": "w201", "important_scholar_citation": False}],
            },
            {
                "target_work_id": "W101", "candidates": [{"citing_work_id": "W201"}],
                "fulltext_handoff": [{"citing_work_id": "https://api.openalex.org/works/W203"}],
            },
            {"target_work_id": "W102", "candidates": [{"citing_work_id": "W201"}]},
        ]
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            data_dir = self._prepare(root)
            output = root / "data.js"
            retrieval = root / "05_citing_candidates.json"
            retrieval.write_text(json.dumps(groups), encoding="utf-8")

            baseline = pack(data_dir, output)
            payload = pack(data_dir, output, retrieval_input=retrieval)
            text = output.read_text(encoding="utf-8")
            graph_text = text.split('"graph_candidates": ', 1)[1]
            packed_graph, _ = json.JSONDecoder().raw_decode(graph_text)

        self.assertEqual(packed_graph, payload["graph_candidates"])
        self.assertEqual(payload, {**baseline, "graph_candidates": payload["graph_candidates"]})
        first, outside, important, distinct_target = payload["graph_candidates"]
        self.assertEqual(first, {
            "target_work_id": "https://openalex.org/W101", "target_title": "Target paper",
            "citing_work_id": "https://openalex.org/W201", "citing_title": "Citing paper",
            "priority_score": 0.61, "publication_year": 2023, "source_kind": "formal",
            "honors": [honor, {**other_honor, "name": "Second Author"}],
            "citing_doi": "https://doi.org/10.1000/example",
            "score_contributions": {"relevance": 0.49, "prestige": 0.12},
            "screening_status": "selected", "important_scholar_citation": True, "in_fulltext_handoff": True,
        })
        self.assertEqual((outside["citing_work_id"], outside["priority_score"], outside["honors"]),
                         ("W202", 0, [honor]))
        self.assertEqual((outside["screening_status"], outside["important_scholar_citation"],
                          outside["in_fulltext_handoff"]), ("outside_budget", True, False))
        self.assertEqual((important["citing_work_id"], important["priority_score"], important["honors"]),
                         ("W203", None, [honor]))
        self.assertEqual((important["screening_status"], important["important_scholar_citation"],
                          important["in_fulltext_handoff"]), (None, True, True))
        self.assertEqual((distinct_target["target_work_id"], distinct_target["citing_work_id"],
                          distinct_target["priority_score"]), ("W102", "W201", None))
        self.assertEqual((distinct_target["screening_status"], distinct_target["important_scholar_citation"],
                          distinct_target["in_fulltext_handoff"]), ("selected", None, None))

    def test_explicit_screening_status_takes_precedence_and_empty_lists_mean_false(self):
        groups = [
            {"target_work_id": "W101", "candidates": [{"citing_work_id": "W201"}]},
            {
                "target_work_id": "https://openalex.org/W101",
                "candidates": [{
                    "citing_work_id": "https://openalex.org/W201",
                    "screening": {"status": "outside_budget"},
                    "honors": [{"name": "Author", "honor": "Fellow", "source_url": "https://example.org/honor"}],
                }],
                "important_scholar_citations": [],
                "fulltext_handoff": [],
            },
        ]
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            retrieval = root / "05_citing_candidates.json"
            retrieval.write_text(json.dumps(groups), encoding="utf-8")
            candidate, = pack(self._prepare(root), root / "data.js", retrieval_input=retrieval)["graph_candidates"]

        self.assertEqual(candidate["screening_status"], "outside_budget")
        self.assertIs(candidate["important_scholar_citation"], False)
        self.assertIs(candidate["in_fulltext_handoff"], False)

    def test_pack_reads_repository_pilot_retrieval(self):
        retrieval = ROOT / "handoff" / "pilot" / "openalex_retrieval.json"
        group = json.loads(retrieval.read_text(encoding="utf-8"))
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            payload = pack(self._prepare(root), root / "data.js", pilot_retrieval_input=retrieval)

        graph = payload["graph_candidates"]
        self.assertEqual(len(graph), group["unique_count"])
        article = next(row for row in graph if row["citing_work_id"].endswith("W4280522036"))
        self.assertEqual(article["merged_work_ids"], ["W4307593450"])
        self.assertEqual({row["source_kind"] for row in graph}, {"pilot"})
        self.assertEqual({row["target_work_id"] for row in graph}, {group["target_work_id"]})
        self.assertEqual(graph[0]["citing_work_id"], group["candidates"][0]["citing_work_id"])
        self.assertEqual(graph[0]["citing_authors"], [a["name"] for a in group["candidates"][0]["authors"]])
        self.assertEqual(graph[0]["priority_score"], group["candidates"][0]["screening"]["priority_score"])
        self.assertEqual(graph[0]["screening_status"], "selected")
        self.assertEqual({row["important_scholar_citation"] for row in graph}, {None})
        self.assertEqual({row["in_fulltext_handoff"] for row in graph}, {None})

    def test_retrieval_options_are_mutually_exclusive_in_pack_and_cli(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            data_dir = self._prepare(root)
            output = root / "data.js"
            formal = root / "05_citing_candidates.json"
            pilot = root / "openalex_retrieval.json"
            group = {"target_work_id": "W101", "candidates": [{"citing_work_id": "W201"}]}
            formal.write_text(json.dumps([group]), encoding="utf-8")
            pilot.write_text(json.dumps(group), encoding="utf-8")
            command = [sys.executable, "-B", str(ROOT / "dashboard" / "build_dashboard_data.py"),
                       "--data-dir", str(data_dir), "--output", str(output)]

            with self.assertRaisesRegex(ValueError, "mutually exclusive"):
                pack(data_dir, output, retrieval_input=formal, pilot_retrieval_input=pilot)
            conflict = subprocess.run(command + ["--retrieval-input", str(formal),
                                                 "--pilot-retrieval-input", str(pilot)], capture_output=True, text=True)
            self.assertEqual(conflict.returncode, 2)
            self.assertIn("not allowed with argument", conflict.stderr)
            self.assertFalse(output.exists())

            for flag, path, source_kind in (("--retrieval-input", formal, "formal"),
                                            ("--pilot-retrieval-input", pilot, "pilot")):
                with self.subTest(flag=flag):
                    subprocess.run(command + [flag, str(path)], check=True, capture_output=True, text=True)
                    self.assertIn(f'"source_kind": "{source_kind}"', output.read_text(encoding="utf-8").split(
                        '"graph_candidates":', 1)[1])


if __name__ == "__main__":
    unittest.main()
