"""Offline integration tests for the model's evidence judgment and the old 04/05 reader."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from citation_screening import load_citation_scoring
from fetch_citing_works import rank_candidate_pool
from investigation import validate_handoff
from staged_retrieval import StagedRun


def write(path, data):
    path.write_text(json.dumps(data), encoding="utf-8")


def judgment(**changes):
    return dict({
        "verdict": "supported", "recipient_quote": "LEE Morgan",
        "honor_quote": "Fellow of the Computing Society",
        "identity_reason": "The department profile reverses the same two name components.",
        "year_reason": "The list dates the fellowship, separate from the employment date.",
        "honor_category": "distinction",
    }, **changes)


class ReviewTests(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.run = StagedRun(root / "new", root, write)
        self.d = self.run.result
        self.d.mkdir(parents=True)
        self.target = "https://openalex.org/W10"
        self.author = {"id": "A1", "name": "Morgan Lee", "orcid": "0000-0000-1234-5678",
                       "institutions": [{"id": "I20", "display_name": "Test University"}]}
        work = {"citing_work_id": "https://openalex.org/W11", "title": "Dialogue",
                "publication_year": 2023, "authors": [self.author], "abstract": "", "doi": None,
                "type": "article", "locations": [], "cited_by_count": 5}
        state = dict(seed_honors=[], honor_sources=[], honor_page_limit=0, reviewed_sources={},
                     semantic_review=True, citation_scoring=load_citation_scoring({}),
                     separate_impact_evidence=True, honor_verification_limit=4)
        self.run.transition(state, "citation_review")
        write(self.d / "input.json", {"citation_screening": {}})
        write(self.d / "04_selected_works.json", {"works": [{"openalex_id": "W10"}]})
        meta = {"title": "Dialogue"}
        ranking = rank_candidate_pool([work], meta, [], 1, scoring=state["citation_scoring"])
        write(self.d / "05_citing_candidates.json", [dict(target_work_id=self.target,
              target_title="Dialogue", requested_limit=1, **ranking)])
        write(self.d / "pool_W10.json", {"records": [work], "target_metadata": meta,
                                        "initial_ranking": ranking})
        self.html = ("<h2>Prof. LEE Morgan</h2><p>Joined in 2001.</p>"
                     "<p>She is a Fellow of the Computing Society (2022).</p>")
        self.url = "https://test.edu/faculty"
        def get(url, **kwargs):
            return SimpleNamespace(text=self.html, body=self.html.encode(), url=url, headers={})
        self.ctx = SimpleNamespace(http=SimpleNamespace(get=get, get_json=lambda *a, **kw:
                                   {"homepage_url": "https://test.edu"}),
                                   http_error=RuntimeError, openalex=SimpleNamespace(
                                   BASE_URL="https://api.openalex.org", _params=lambda p:p))
        mock = patch("staged_retrieval.open_context", return_value=self.ctx)
        mock.start()
        self.addCleanup(mock.stop)

    def read(self):
        self.page = self.run.read_author_source(self.target, "a1", self.url, "faculty news")
        self.ids = [b["id"] for b in self.page["blocks"]]

    def submit(self, j, year=2022, honor="Computing Society Fellow", **kwargs):
        return self.run.verify_author_evidence(self.page["source_ref"], self.ids, honor, year,
                       "The official biography assigns this honor to its subject.", judgment=j, **kwargs)

    def data(self, filename):
        return json.loads((self.d / filename).read_text(encoding="utf-8"))

    def test_model_binds_reordered_names_and_preserves_handoff(self):
        self.read()
        with patch("staged_retrieval.inspect_official_honor", side_effect=AssertionError("old rule invoked")):
            accepted = self.submit(judgment())
        self.assertEqual(accepted["outcome"], "verified")
        q = self.data("05_citing_candidates.json")
        self.assertEqual(validate_handoff(self.data("04_selected_works.json")["works"], q), 1)
        self.assertEqual(q[0]["candidates"][0]["honors"][0]["timing"], "before_publication")
        self.assertTrue(q[0]["fulltext_handoff"][0]["important_scholar_citation"])
        self.assertEqual(self.data("10_identity_evidence.json")[0]["model_judgment"], judgment())

    def test_uncertainty_and_rejection_never_change_results(self):
        for verdict in ("insufficient", "contradicted"):
            self.url = "https://test.edu/" + verdict
            self.html = "<h1>LEE Morgan</h1><p>Her advisor is a Fellow of the Computing Society.</p>"
            self.read()
            result = self.submit(judgment(verdict=verdict), None)
            self.assertEqual(result["source_check"]["reason"], "model_" + verdict)
            self.assertFalse(result["evidence"])
        self.assertFalse(self.data("05_citing_candidates.json")[0]["important_scholar_citations"])

    def test_absent_source_spans_year_and_different_person_are_rejected(self):
        for n, (j, year, reason) in enumerate([
            (judgment(honor_quote="National Academy Member"), 2022, "honor_quote_not_found"),
            (judgment(), 1990, "year_not_in_selected_blocks"),
            (judgment(recipient_quote="Test Visitor"), 2022, "recipient_quote_not_found"),
            (judgment(recipient_quote="Computing Society"), 2022, "identity_unconfirmed")
        ]):
            self.url = f"https://test.edu/p{n}"
            self.read()
            result = self.submit(j, year)
            self.assertEqual(result["source_check"]["reason"], reason)
            self.assertFalse(result["evidence"])

    def test_changed_document_and_tampering(self):
        self.read()
        self.html += "<footer>Changed</footer>"
        self.assertEqual(self.submit(judgment())["source_check"]["reason"], "document_changed")
        self.url += "/two"
        self.read()
        stored = self.data("08_citing_source_reads.json")
        stored[-1]["blocks"][0]["text"] += " Extra content."
        write(self.d / "08_citing_source_reads.json", stored)
        self.assertEqual(self.submit(judgment())["source_check"]["reason"], "block_mismatch")

    def test_conflicting_orcid_blocks_an_otherwise_plausible_claim(self):
        self.html += '<a href="https://orcid.org/0000-0000-1234-1234">ORCID</a>'
        self.read()
        self.assertEqual(self.submit(judgment())["source_check"]["reason"], "identity_conflict")

    def test_cannot_skip_structured_judgment(self):
        self.read()
        with self.assertRaisesRegex(ValueError, "judgment"):
            self.run.verify_discovered_honor(self.target,"a1",self.url,"Society Fellow",2022,
                                              "Morgan Lee","unstructured")

    def test_unknown_year_is_not_inferred_from_the_document(self):
        self.read()
        result = self.submit(judgment(year_reason="The year is ambiguous."), None)
        self.assertIsNone(result["evidence"][0]["award_year"])

    def test_compound_given_name_on_an_official_roster(self):
        pool = self.data("pool_W10.json")
        author = pool["initial_ranking"]["authors_needing_review"][0]["author"]
        author.update(name="Marie‐Claire Lee", raw_author_name="Marie-Claire Lee")
        write(self.d / "pool_W10.json", pool)
        self.html = ("<h1>Fellow of the Computing Society (2022)</h1>" + "<p>Fellow of another society</p>" * 20
                     + "<p>Lee Marie Claire</p><p>She is a Fellow of the Computing Society (2022).</p>")
        self.read()
        result = self.submit(judgment(recipient_quote="Lee Marie Claire"))
        self.assertEqual(result["outcome"], "verified")

    def test_cross_page_cv(self):
        self.html = "%PDF-1.7 test"
        with patch("evidence_followup.pdf_pages", return_value=[
                (1, "Prof. Morgan Lee\nTest University"), (2, "Academic honors\nCS Fellow (2020)")]):
            self.read()
            result = self.submit(judgment(recipient_quote="Morgan Lee", honor_quote="CS Fellow"), 2020,
                                 "CS Fellow")
        self.assertEqual(result["outcome"], "verified")
        self.assertEqual(result["evidence"][0]["page_number"], 2)

    def test_roster_and_institution_must_both_be_selected(self):
        for org, expected in (("Test University", "verified"), ("Other University", "affiliation_not_in_selected_blocks")):
            self.url = "https://society.org/" + org.split()[0]
            self.html = (f"<h1>CS announces newly elected Fellows for 2022</h1>"
                         f"<p>Morgan Lee - {org} - https://example.org/ - For new results</p>")
            with patch("evidence_followup.organization_domains", return_value=[("I55","society.org")]):
                self.page = self.run.read_author_source(self.target,"a1",self.url,"new fellows",
                                                        awarding_organization="Computing Society")
                self.ids = [b["id"] for b in self.page["blocks"]]
                result = self.submit(judgment(recipient_quote="Morgan Lee",
                                     honor_quote="CS announces newly elected Fellows"))
                self.assertEqual(result["source_check"]["reason"], expected)

    def test_homonym_at_same_institution_is_not_silently_accepted(self):
        path = self.d / "pool_W10.json"
        pool = self.data(path.name)
        pool["initial_ranking"]["authors_needing_review"].append(
            {"author": dict(self.author,id="A2",orcid=None)})
        write(path, pool)
        self.read()
        self.assertEqual(self.submit(judgment())["source_check"]["reason"], "ambiguous_identity")

    def test_disallow_foreign_refs_and_unselected_claims(self):
        self.read()
        with self.assertRaisesRegex(ValueError, "read a usable"):
            self.run.verify_author_evidence("other-run",self.ids,"CS Fellow",2022,"detail",judgment=judgment())
        self.ids = [b["id"] for b in self.page["blocks"] if b["kind"] == "h2"]
        self.assertEqual(self.submit(judgment())["source_check"]["reason"], "honor_quote_not_found")

    def test_mcp_exposes_and_forwards_the_judgment(self):
        import asyncio
        from integrations import dsh_mcp as api
        async def check():
            tool = next(t for t in await api.MCP.list_tools() if t.name == "verify_citing_author_evidence")
            self.assertIn("judgment",tool.inputSchema["required"])
            args = {"run_id":"a"*32, "source_ref":self.page["source_ref"], "block_ids":self.ids,
                    "honor":"Computing Society Fellow","award_year":2022,
                    "reason":"The professor's own profile lists the honor.", "judgment":judgment()}
            with patch.object(api, "staged_run", return_value=self.run):
                await api.MCP.call_tool(tool.name, args)
        self.read()
        asyncio.run(check())
        row = self.data("10_identity_evidence.json")[0]
        self.assertEqual(row["outcome"], "verified")
        self.assertEqual(row["model_judgment"]["recipient_quote"], "LEE Morgan")
