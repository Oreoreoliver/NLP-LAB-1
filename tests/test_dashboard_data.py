import json
import tempfile
import unittest
from pathlib import Path

from dashboard.build_dashboard_data import DATA_GLOBAL, pack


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
            self.assertIsNone(payload["source"]["ecosystem_file"])
            self.assertEqual(first.read_text(encoding="utf-8"), second.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
