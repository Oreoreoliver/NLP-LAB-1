"""No live URLs, author whitelists or fixture-specific search limits."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from citation_screening import load_citation_scoring
from fetch_citing_works import rank_candidate_pool
from investigation import build_leads, investigation_progress, relations, validate_handoff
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
            papers = [paper(1, "A2", "A4"), paper(2, "A1", "A2", "A4"), paper(3, "A3"), paper(4, "A5")]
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

    def repeated(self):
        # The author appears only on papers with shared authorship, across both targets.
        self.registry["authors"][0]["targets"]["W2"] = dict(
            author_ids=["a2"], citing_work_ids=["C2"], max_relevance=.7)
        self.run.write(self.d / "07_author_screening.json", self.registry)
        self.run.write(self.d / "09_author_investigation.json", {
            "leads": list(build_leads(self.registry, self.flags)), "plans": []})

    def test_overlap_cannot_change_order_or_live_options(self):
        self.repeated()
        external = [dict(row, target_author_present=False, original_coauthor_present=False)
                    for row in self.flags]
        def ordering(flags):
            return [(lead["author_id"], lead["channel"]) for lead in build_leads(self.registry, flags)]
        self.assertEqual(ordering(self.flags), ordering(external))
        self.assertEqual(ordering(self.flags)[0], ("a2", "cross_work"))
        before, after = [investigation_progress(self.registry, flags, self.queues, [])
                         for flags in (self.flags, external)]
        for key in ("next_leads", "unsearched_options_by_target", "priority_reviews"):
            self.assertEqual(before[key], after[key])
        self.assertEqual(before["unsearched_options_by_target"], {"W1": 3, "W2": 2})
        self.assertEqual([x["author_id"] for x in before["priority_reviews"]], ["a2"])
        self.assertIn("a2", {x["author_id"] for x in before["next_leads"]})

    def test_a_single_paper_citing_multiple_works_is_not_repeated_evidence(self):
        self.repeated()
        self.registry["authors"][0]["targets"]["W2"]["citing_work_ids"] = ["C1"]
        result = investigation_progress(self.registry, self.flags, self.queues, [])
        self.assertFalse(result["priority_reviews"])
        self.assertIn("a2", {lead["author_id"] for lead in result["next_leads"]})

    def test_no_fixed_number_of_priority_authors_and_no_promotions_after_search(self):
        self.repeated()
        extra = candidate("a6", "W1", "C2", 5)
        extra["targets"]["W2"] = dict(author_ids=["a6"], citing_work_ids=["C3"], max_relevance=.8)
        self.registry["authors"].append(extra)
        third = candidate("a7", "W1", "C2", 10)
        third["targets"]["W2"] = dict(author_ids=["a7"], citing_work_ids=["C3", "C4"], max_relevance=.1)
        self.registry["authors"].append(third)
        def pending(events):
            return {row["author_id"] for row in investigation_progress(
                self.registry, self.flags, self.queues, events)["priority_reviews"]}
        self.assertEqual(pending([]), {"a7"})
        self.assertFalse(pending([dict(action="verify_discovered_honor", author_id="orcid-a7",
                                      outcome="verified")]))
        third["targets"]["W2"]["citing_work_ids"] = ["C3"]
        self.assertEqual(pending([]), {"a2", "a6", "a7"})

    def test_reviewing_a_page_or_planning_does_not_authorize_skipping_a_priority_author(self):
        self.repeated()
        page = self.run.investigation_leads()
        self.assertTrue(page["priority_reviews"])
        self.assertNotIn("nonoverlap_targets", page["leads"][0])
        self.run.log(action="plan_author_search", author_id="a2", outcome="planned")
        for basis in ("auto", "diminishing_returns", "blocked"):
            result = self.run.finish("All papers covered", basis)
            self.assertEqual(result["status"], "review_needed")
            self.assertEqual(result["priority_reviews"][0]["status"], "needs_search")
        self.run.log(action="read_citing_author_source", author_id="orcid-a2",
                     source_url="https://example.edu/author", outcome="readable")
        result = self.run.finish("We opened the page", "diminishing_returns")
        self.assertEqual(result["priority_reviews"][0]["status"], "needs_judgment")
        self.run.record_author_search("W1", "a2", "a2 institutional profile", "no_reliable_source",
                                      "The profile lists no awards.")
        self.assertFalse(self.run.investigation_leads()["priority_reviews"])
        self.assertEqual(self.run.finish("Reviewed", "blocked")["status"], "review_needed")
        self.assertEqual(self.run.finish("No further reliable sources", "blocked"), "complete")
        result = self.data_progress()
        self.assertEqual(result["nonoverlap_verified_pairs"], 0)

    def data_progress(self):
        return json.loads((self.d / "09_author_investigation.json").read_text(encoding="utf8"))["progress"]

    def test_last_url_is_reserved_and_read_does_not_equal_verification(self):
        self.repeated()
        self.state["honor_verification_limit"] = 1
        self.run.transition(self.state, "citation_review")
        blocked = self.run.read_author_source("W1", "a3", "https://example.org/other", "other")
        self.assertEqual(blocked["status"], "review_needed")
        self.assertEqual(blocked["priority_reviews"][0]["author_id"], "a2")
        self.assertEqual(self.run.investigation_leads()["source_pages_left"], 1)
        from unittest.mock import patch
        with patch("staged_retrieval.open_context"), patch("staged_retrieval.preview_honor_source",
                return_value={"reason": "readable", "readable": True, "blocks": []}):
            read = self.run.read_author_source("W2", "a2", "https://example.org/person", "person")
        self.assertTrue(read["readable"])
        self.assertEqual(self.run.investigation_leads()["source_pages_left"], 0)
        self.assertEqual(self.run.finish("Quota reached")["status"], "review_needed")
        self.run.log(action="verify_discovered_honor", author_id="a2",
                     source_url="https://example.org/person", outcome="no_verified_match")
        self.assertEqual(self.run.finish("Quota reached"), "complete")
        self.assertFalse(self.data_progress()["priority_reviews"])

    def test_no_external_gap_is_needed_for_a_team_only_followup(self):
        self.repeated()
        for q in self.queues:
            q["important_scholar_citations"] = [paper(3, "A3")]
        result = investigation_progress(self.registry, self.flags, self.queues, [])
        self.assertEqual(result["without_nonoverlap_evidence"], [])
        self.assertEqual([row["author_id"] for row in result["priority_reviews"]], ["a2"])
        self.assertIn("a2", {row["author_id"] for row in result["next_leads"]})

    def test_single_work_overlap_only_candidates_still_get_stop_review(self):
        self.registry["authors"] = self.registry["authors"][:1]
        self.run.write(self.d / "07_author_screening.json", self.registry)
        result = self.run.finish("No external citations")
        self.assertEqual(result["status"], "review_needed")
        self.assertEqual([p["author_id"] for p in result["next_leads"]], ["a2"])

    def test_priority_does_not_depend_on_the_scoring_switch(self):
        self.repeated()
        self.state["overlap_aware"] = False
        self.run.transition(self.state, "citation_review")
        result = self.run.finish("No overlap penalty")
        self.assertEqual(result["status"], "review_needed")
        self.assertEqual(result["priority_reviews"][0]["author_id"], "a2")

    def test_budget_zero_does_not_force_search_or_create_fake_success(self):
        self.repeated()
        self.state["honor_verification_limit"] = 0
        self.run.transition(self.state, "citation_review")
        self.assertEqual(self.run.finish("No URL budget"), "complete")
        self.assertEqual(self.data_progress()["priority_reviews"][0]["status"], "needs_search")
        self.assertEqual(self.data_progress()["nonoverlap_verified_pairs"], 0)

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
        self.assertIn("a2", {r["author_id"] for r in result["next_leads"]})
        self.assertNotIn("a5", {r["author_id"] for r in result["next_leads"]})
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
                self.assertIn("a2", {p["author_id"] for p in response["next_leads"]})
                self.assertEqual(response["source_pages_left"], 4)
                self.run.log(action="read_citing_author_source", author_id="a2",
                             outcome="readable", source_url="https://example.org/profile")
                refreshed = await api.list_investigation_leads(args["run_id"])
                self.assertIn("a3", {p["author_id"] for p in refreshed["next_leads"]})
                self.assertEqual(refreshed["source_pages_left"], 3)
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
