"""Run the in-repository providers and staged 1x1 handoff with only network responses mocked."""
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase
from unittest.mock import patch

from handoff.module3 import pipeline
from integrations import dsh_mcp as api
from investigation import validate_handoff
from run_retrieval import open_context
from scholar_profile_v2.http_client import CachedHttpClient


class LocalRetrievalTest(IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.author = {"id": "https://openalex.org/A123", "display_name": "Example Researcher",
                       "orcid": "https://orcid.org/0000-0000-0000-0001"}
        self.work = {"id": "https://openalex.org/W123", "title": "Testing dialogue systems",
                     "display_name": "Testing dialogue systems", "publication_year": 2020,
                     "doi": "https://doi.org/10.1234/example", "cited_by_count": 2,
                     "authorships": [{"author": self.author}]}

    def provider_json(self, url, **kwargs):
        if url.endswith("/authors/A123"):
            return self.author
        if url.startswith("https://pub.orcid.org/"):
            return {"group": [{"work-summary": [{"external-ids": {"external-id": [
                {"external-id-type": "doi", "external-id-value": "10.1234/example",
                 "external-id-relationship": "self"}]}}]}]}
        if url.endswith("/works"):
            return {"results": [self.work]}
        if url.endswith("/authors") and "filter" in kwargs["params"]:
            return {"results": [{"id": "https://openalex.org/A234", "display_name": "Another Author"}]}
        raise AssertionError(url)

    def test_local_providers_and_sqlite(self):
        ctx = open_context(SimpleNamespace(output_dir=self.root/"out", cache_dir=self.root/"cache"))
        self.assertTrue((self.root/"cache"/"state.sqlite3").is_file())
        xml = b"""<dblpperson name="Example Researcher"><r><article key="test/123">
          <author>Example Researcher</author><title>Testing dialogue systems</title>
          <year>2020</year><ee>https://doi.org/10.1234/example</ee>
          </article></r></dblpperson>"""
        with patch.object(ctx.http, "get", return_value=SimpleNamespace(body=xml)):
            person = ctx.resolver.dblp.get_person("01/123")
        catalog = ctx.merge_catalog([*person.works, ctx.openalex._work(self.work)])
        self.assertEqual(len(catalog), 1)
        self.assertEqual(catalog[0].openalex_id, "W123")
        self.assertEqual(catalog[0].dblp_key, "test/123")
        self.assertEqual(len(ctx.score_works(catalog, ["dialogue"])), 1)

    async def test_staged_handoff_without_external_checkout(self):
        cfg = {"name": self.author["display_name"], "hints": {"openalex_id": "A123"},
               "representative_limit": 1, "citation_limit": 1, "min_citation_candidates": 1,
               "citation_screening": {"pool_limit": 1, "honor_verification_limit": 0}}
        (self.root/"input.json").write_text(json.dumps(cfg), encoding="utf8")
        citer = {"id": "https://openalex.org/W234", "display_name": "New dialogue systems",
                 "publication_year": 2022, "authorships": [{"author": {
                     "id": "https://openalex.org/A234", "display_name": "Another Author"}}]}
        with (patch.object(api, "ROOT", self.root), patch.object(api, "RUNS", self.root/"runs"),
              # Avoid clearing native empty environment values on Windows between tests.
              patch.object(os, "environ", {**os.environ, "NLP_RETRIEVAL_CACHE": str(self.root/"cache")}),
              patch.object(CachedHttpClient, "get_json", side_effect=self.provider_json),
              patch.object(CachedHttpClient, "get", side_effect=AssertionError("unexpected HTTP")),
              patch("fetch_citing_works.openalex_json", return_value=(
                  {"results": [citer], "meta": {"count": 1}}, "https://example.org/works"))):
            identity = await api.resolve_identity(input_config="input.json")
            rid = identity["run_id"]
            shortlist = await api.list_representative_candidates(rid)
            work = shortlist["candidates"][0]
            self.assertEqual(work["work_id"], "W123")
            choice = api.RepresentativeChoice(work_id=work["work_id"], reason="Matches the topic")
            await api.select_representatives(rid, [choice])
            await api.search_citing_works(rid)
            result = await api.finish_scholar_retrieval(rid, "One-pair test only")
            self.assertEqual(result["status"], "complete")
            dest = api.RUNS / rid / "result"
            selected = api.read_json(dest / "04_selected_works.json")
            groups = api.read_json(dest / "05_citing_candidates.json")
            self.assertEqual(validate_handoff(selected["works"], groups), 1)
            self.assertEqual(groups[0]["fulltext_handoff"][0]["citing_work_id"], citer["id"])

            # 使用本轮真正写出的 01、05 和 11 验证离线交接，不依赖外部 PDF。
            output = self.root / "offline"
            with (patch("sys.argv", ["pipeline", "--dsh-run", str(dest.parent), "--output-dir", str(output)]),
                  patch("builtins.print")):
                pipeline.main()
            row = api.read_json(output / "module3/citation_evidence.jsonl")
            self.assertEqual(row["run_id"], rid)
            self.assertEqual(row["citation_relation"]["citing_work_id"], citer["id"])
            self.assertFalse(row["citation_relation"]["target_author_present"])
            self.assertEqual(row["fulltext"]["status"], "unavailable")
            self.assertTrue((output / "report/dashboard/index.html").is_file())
