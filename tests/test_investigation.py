from unittest import TestCase
from unittest.mock import patch
from staged_retrieval import StagedRun, author_screening_coverage
from claim_scope import selected_proves
from evidence_followup import normalized
from fetch_citing_works import fetch_candidates, rank_candidate_pool
from investigation import build_leads, relations, validate_handoff
from publication_discovery import faculty_address, author_proof
from citation_screening import load_citation_scoring, honor_category


class InvestigationTests(TestCase):
    def test_directory_name_alone_is_insufficient(self):
        page = "<div>Jane Author Email: jane@lab.edu</div><footer>info@lab.edu</footer>"
        email = faculty_address(page, "https://cs.lab.edu/jane", "Jane Author")
        self.assertEqual(email, "jane@lab.edu")
        front = "Jane Author, Lab University {joe, jane}@lab.edu Abstract"
        self.assertTrue(author_proof(front, "Jane Author", "Lab University", email))
        self.assertFalse(author_proof(front.replace("jane", "mjane"), "Jane Author", "Lab University", email))
        self.assertFalse(author_proof(front, "Jane Author", "Other University", email))

    def test_announcement_headline_alone_is_not_enough(self):
        excerpts = ["Three elected Society Fellows", "Jane Author receives the distinction"]
        self.assertFalse(selected_proves(excerpts[:1], excerpts, normalized))
        self.assertTrue(selected_proves(excerpts, excerpts, normalized))

    def test_handoff_union_and_time_flags(self):
        works = [{"openalex_id": "W1", "year": 2024, "authors": [{"openalex_id": "A3"}]}]
        papers = [{"citing_work_id": "W" + str(i), "title": t, "doi": None, "type": "article",
                   "abstract": "", "cited_by_count": 0, "publication_year": 2022,
                   "authors": [{"id": "A" + str(i), "name": "Example"}], "locations": []}
                  for i, t in [(2, "Topic"), (3, "Other")]]
        honor = {"openalex_id": "A3", "honor": "Science Fellow", "award_year": 2024, "source_url": "https://lab.edu"}
        queue = dict(target_work_id="https://openalex.org/W1", **rank_candidate_pool(
            papers, {"title": "Topic"}, [honor], 1, scoring=load_citation_scoring({})))
        self.assertEqual(validate_handoff(works, [queue]), 2)
        flags = relations(works, [queue], {"openalex_id": "A2"})
        self.assertTrue(flags[0]["target_author_present"])
        self.assertTrue(flags[1]["original_coauthor_present"])
        self.assertTrue(flags[1]["needs_version_check"])
        queue["fulltext_handoff"][0]["extra"] = True
        with self.assertRaises(ValueError):
            validate_handoff(works, [queue])

    def test_budget_charges_failed_read_once_and_not_each_claim(self):
        events = [{"action": a, "source_url": "https://lab.edu/news" + suffix}
                  for a, suffix in (("read_citing_author_source", ""),
                                    ("verify_discovered_honor", "#one"),
                                    ("verify_discovered_honor", "#two"))]
        events.append({"action": "read_citing_author_source", "outcome": "http_error",
                       "source_url": "https://lab.edu/other"})
        self.assertEqual(len(StagedRun.used_sources(events)), 2)

    def test_viewing_and_planning_are_not_searches(self):
        registry = {"authors": [{"identifiers": ["a1", "orcid1"], "profiles": []},
                                {"identifiers": ["a2"], "profiles": []}]}
        events = [{"action": "review_investigation_leads", "visible_author_ids": ["a1", "a2"]},
                  {"action": "plan_author_search", "author_id": "a2"},
                  {"action": "read_citing_author_source", "author_id": "orcid1", "outcome": "readable"}]
        stats = author_screening_coverage(registry, events)
        self.assertEqual([stats[k] for k in ("authors_viewed", "authors_searched", "authors_verified")], [2, 1, 0])

    def test_book_article_require_exact_author_team_and_year(self):
        from citation_screening import group_versions
        book = {"type": "book", "citing_work_id": "W1", "doi": None, "publication_year": 2018,
                "authors": [{"id": "A1"}, {"id": "A2"}], "title": "Sample title", "locations": []}
        article = dict(book, type="article", citing_work_id="W2")
        other = dict(article, authors=[{"id": "A1"}, {"id": "A3"}], citing_work_id="W3")
        groups, merges = group_versions([book, article, other])
        self.assertEqual(len(groups), 2)
        self.assertEqual(merges[0]["merged_work_id"], "W2")

    def test_pagination_keeps_top_k_separate(self):
        def lookup(url, params):
            start = 100 * (params.get("page", 1) - 1)
            return {"meta": {"count": 120}, "results": [{"id": f"W{i}"} for i in range(start, min(start+100, 120))]}, url
        with patch("fetch_citing_works.openalex_json", side_effect=lookup):
            result = fetch_candidates("W2", 10, pool_limit=120, target_metadata={"title": "Example"})
        self.assertEqual((result["matched_count"], result["pool_count"], result["returned_count"]), (120, 120, 10))

    def test_repeated_authors_distinct_citing_papers_and_no_fixed_cap(self):
        authors = [{"name": str(i), "profiles": [{"summary_stats": {"h_index": i}}],
                    "identity_conflict": False,
                    "targets": {f"W{k}": {"author_ids": [f"a{i}"], "citing_work_ids": [f"C{k}"],
                                         "max_relevance": .1} for k in range(2 if i == 1 else 1)}}
                   for i in range(61)]
        leads = list(build_leads({"authors": authors}, []))
        self.assertEqual(leads[0]["author_id"], "a1")
        self.assertIn("a60", [l["author_id"] for l in leads[:4]])
        self.assertEqual(len({l["author_id"] for l in leads}), 61)
        self.assertNotEqual(honor_category("ABC Fellow"), honor_category("ABC Fellow Award"))
