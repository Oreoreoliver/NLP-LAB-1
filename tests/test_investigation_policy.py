"""No live URLs, author whitelists or fixture-specific search limits."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from citation_screening import load_citation_scoring
from fetch_citing_works import rank_candidate_pool
from investigation import investigation_progress, relations, validate_handoff
from semantic_review import author_forms
from staged_retrieval import StagedRun


def paper(i, *authors):
    return {"citing_work_id": f"C{i}", "title": f"Related work {i}", "publication_year": 2020,
            "authors": [{"id": a, "name": a} for a in authors], "abstract": "",
            "doi": None, "type": "article", "locations": [], "cited_by_count": 1}


def candidate(i, t, c, h):
    return dict(name=i, identifiers=[i, "orcid-" + i], profiles=[{"summary_stats": {"h_index": h}}],
                targets={t: dict(author_ids=[i], citing_work_ids=[c], max_relevance=.5)}, identity_conflict=False)


class InvestigationPolicyTests(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        def write(path, data):
            path.write_text(json.dumps(data), encoding="utf8")
        self.run = StagedRun(root / "stage", root, write)
        self.d = self.run.result
        self.d.mkdir(parents=True)
        self.works = [{"openalex_id": "W1", "authors": [{"id": "A1"}, {"id": "A2"}]},
                      {"openalex_id": "W2", "authors": [{"id": "A1"}]}]
        self.registry = {"authors": [candidate("a2", "W1", "C1", 120), candidate("a3", "W1", "C3", 30),
                                     candidate("a4", "W2", "C1", 40), candidate("a5", "W1", "C4", 80)]}
        self.state = dict(stage="citation_review", overlap_aware=True, seed_honors=[], honor_sources=[],
                          reviewed_sources={}, honor_page_limit=0, honor_verification_limit=5,
                          citation_scoring=load_citation_scoring({}))
        self.run.transition(self.state, "citation_review")
        self.queues = []
        for w in self.works:
            t = w["openalex_id"]
            papers = [paper(1, "A2", "A4"), paper(2, "A1", "A4"), paper(3, "A3"), paper(4, "A5")]
            meta = {"title": "Related"}
            initial = rank_candidate_pool(papers, meta, [], 1, scoring=self.state["citation_scoring"])
            write(self.d / f"pool_{t}.json", {"records": papers, "target_metadata": meta, "initial_ranking": initial})
            self.queues.append(dict(initial, target_work_id=t, requested_limit=1))
        self.flags = relations(self.works, self.queues, {"openalex_id": "A1"})
        for f, data in [("input", {"citation_screening": {}}), ("04_selected_works", {"works": self.works}),
                        ("05_citing_candidates", self.queues), ("06_decisions", []),
                        ("07_author_screening", self.registry), ("09_author_investigation", {"plans": [], "leads": []}),
                        ("11_citation_relations", self.flags)]:
            write(self.d / (f + ".json"), data)

    def test_reordering_keeps_components_intact(self):
        forms = author_forms({"name": "Wei‐Ling Wu"})
        self.assertIn("wu wei ling", forms)
        self.assertNotIn("wu ling wei", forms)
        self.assertNotIn("ling wu wei", forms)
        self.assertIn("wu wei ling", author_forms({"name": "Wei Ling Wu"}))
        self.assertIn("wei ling wu", author_forms({"name": "Wu Wei-Ling"}))
        self.assertIn("wang ana maria",
                      author_forms({"name": "Ána-María Wang"}))

    def test_overlap_is_pair_specific_and_never_removes_evidence(self):
        evidence = [{"openalex_id": "A4", "honor": "Society Fellow", "award_year": 2018,
                     "source_url": "https://example.edu/list"}]
        self.run.record_honors(self.run.settings(self.state), self.queues, evidence)
        self.assertEqual(validate_handoff(self.works, self.queues), 4)
        for q, expected in zip(self.queues, (0, .15)):
            citations = {r["citing_work_id"]:r for r in q["important_scholar_citations"]}
            self.assertEqual(set(citations), {"C1","C2"})
            self.assertEqual(citations["C1"]["screening"]["score_contributions"]["prestige"], expected)
            self.assertEqual(citations["C2"]["screening"]["author_prestige"], 0)
            self.assertTrue(citations["C2"]["honors"])
            self.assertEqual(len(q["candidates"]), 1)

    def test_search_or_team_honor_does_not_fill_external_gap(self):
        self.queues[0]["important_scholar_citations"] = [paper(1, "A2")]
        self.queues[1]["important_scholar_citations"] = [paper(1, "A4")]
        events = [dict(action="read_citing_author_source", author_id="orcid-a5", outcome="http_error")]
        result = investigation_progress(self.registry, self.flags, self.queues, events)
        self.assertEqual(result["without_nonoverlap_evidence"], ["W1"])
        self.assertEqual(result["without_nonoverlap_search"], ["W2"])
        self.assertEqual({r["author_id"] for r in result["next_leads"]}, {"a3"})
        self.assertEqual(result["nonoverlap_verified_pairs"], 1)

    def test_stop_review_with_budget_remaining_and_unsearched_leads(self):
        self.run.log(action="read_citing_author_source", author_id="a2", outcome="http_error", source_url="https://example.org")
        result = self.run.finish("Enough coverage")
        self.assertEqual(result["status"], "review_needed")
        self.assertEqual(self.run.state()["stage"], "citation_review")
        self.assertEqual(result["source_pages_left"], 4)
        self.assertTrue(result["next_leads"])
        self.assertEqual(self.run.finish("All remaining publishers inaccessible", "blocked"), "complete")
        audit = json.loads((self.d / "09_author_investigation.json").read_text(encoding="utf8"))
        self.assertEqual(audit["stop_basis"], "blocked")
        self.assertEqual(audit["progress"]["nonoverlap_verified_pairs"], 0)

    def test_mcp_stop_review_and_live_lead_refresh(self):
        import asyncio
        from unittest.mock import patch
        from integrations import dsh_mcp as api
        async def check():
            with patch.object(api, "staged_run", return_value=self.run):
                args = {"run_id": "a"*32, "reason": "Consider whether to stop"}
                result = await api.finish_scholar_retrieval(**args)
                self.assertEqual(result["status"], "review_needed")
                self.run.log(action="read_citing_author_source", author_id="a5",
                             outcome="http_error", source_url="https://example.org")
                response = await api.list_investigation_leads(args["run_id"])
                self.assertNotIn("a5", {p["author_id"] for p in response["next_leads"]})
                self.assertIn("a3", {p["author_id"] for p in response["next_leads"]})
                self.assertEqual(response["source_pages_left"], 4)
                self.assertEqual((await api.finish_scholar_retrieval(**args))["status"], "review_needed")
        asyncio.run(check())

    def test_budget_exhaustion_and_duplicate_urls(self):
        for i in range(5):
            for suffix in ["#a","#b"]:
                self.run.log(action="read_citing_author_source", author_id="a2", outcome="http_error",
                             source_url=f"https://example.org/{i}{suffix}")
        self.assertEqual(self.run.finish("Budget exhausted"), "complete")

    def test_no_eligible_leads_and_user_limited_run(self):
        result = investigation_progress({"authors":[]}, self.flags, self.queues, [])
        self.assertFalse(result["next_leads"])
        self.assertEqual(self.run.finish("User requested only preliminary ranking", "user_scope"), "complete")
