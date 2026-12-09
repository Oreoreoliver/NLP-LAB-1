import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from fetch_citing_works import rank_candidate_pool
from staged_retrieval import StagedRun, possible_honor_entries


def write_json(path, data):
    path.write_text(json.dumps(data), encoding="utf-8")


class StagedRetrievalTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        directory = Path(temp.name) / "run"
        self.run = StagedRun(directory, Path(temp.name), Path(temp.name), write_json)
        self.run.result.mkdir(parents=True)
        self.state = {
            "seed_honors": [], "honor_sources": [
                {"institution_id": "I10", "honor": "Fellow", "award_year": 2014},
                {"institution_id": "I20", "honor": "Fellow", "award_year": 2018},
            ], "honor_page_limit": 1, "reviewed_sources": {},
        }
        write_json(self.run.result / "input.json", {
            "representative_limit": 1, "citation_screening": {},
        })

    def test_only_shortlisted_works_can_be_selected_and_reason_is_preserved(self):
        self.run.transition(self.state, "representative_choice")
        write_json(self.run.result / "representative_candidates.json", {
            "works": [{"openalex_id": "W10", "title": "One"}], "eligible_count": 1, "coverage": [],
        })

        with self.assertRaises(ValueError):
            self.run.select([{"work_id": "W20", "reason": "off-list"}])
        with self.assertRaises(ValueError):
            self.run.select([{"work_id": "W10", "reason": "one"}, {"work_id": "W10", "reason": "two"}])
        result = self.run.select([{"work_id": "W10", "reason": "covers dialogue management"}])
        self.assertEqual(result["stage"], "representatives_selected")
        event = json.loads(self.run.events_path.read_text())[0]
        self.assertEqual(event["choices"][0]["reason"], "covers dialogue management")

    def test_selected_metadata_can_pass_directly_to_citation_search(self):
        self.run.transition(self.state, "representatives_selected")
        write_json(self.run.result / "01_identity.json", {
            "identity": {"openalex_id": "A1", "orcid": None},
        })
        write_json(self.run.result / "04_selected_works.json", {
            "works": [{"openalex_id": "W10", "title": "One", "abstract": "Graph dialogue",
                       "model_selection_reason": "matches the investigation focus"}],
        })
        with patch.object(StagedRun, "query", return_value={
            "target_work_id": "https://openalex.org/W10", "target_title": "One",
        }) as query:
            result = self.run.search()

        self.assertEqual(query.call_args.args[1:], ("W10", "One", "Graph dialogue", "A1"))
        self.assertEqual(result["stage"], "citation_review")

    def test_honor_source_options_require_matching_institution_and_respect_budget(self):
        self.run.transition(self.state, "citation_review")
        target = "https://openalex.org/W10"
        write_json(self.run.result / "05_citing_candidates.json", [{
            "target_work_id": target, "target_title": "One", "authors_needing_review": [
                {"author": {"id": "A1", "name": "One Author", "institutions": [{"id": "I10"}]},
                 "citing_work_ids": ["W21"], "max_relevance": .7},
                {"author": {"id": "A2", "name": "Two Author", "institutions": [{"id": "I20"}]},
                 "citing_work_ids": ["W22"], "max_relevance": .3},
            ],
        }])
        pending = self.run.citation_view(self.state)["queues"][0]["review_options"]
        self.assertEqual([(x["author_id"], x["sources"][0]["source_id"]) for x in pending],
                         [("a1", "announcement-1"), ("a2", "announcement-2")])
        self.run.log(stage="citing_author_honor", target_work_id=target, author_id="a1",
                     source_id="announcement-1")
        self.assertEqual(self.run.citation_view(self.state)["queues"][0]["review_options"], [])
        with self.assertRaises(ValueError):
            self.run.verify_honor(target, "a2", "announcement-2", "not within page budget")

    def test_rank_projection_is_conditional_on_an_earlier_award(self):
        def work(key, rank, score):
            return {"citing_work_id": key, "title": key, "publication_year": 2023, "cited_by_count": 0,
                    "screening": {"rank": rank, "priority_score": score, "honor_before_publication": False}}

        queue = {"requested_limit": 1, "candidates": [work("W1", 1, .30)],
                 "outside_budget": [work("W2", 2, .20)]}
        self.assertEqual(possible_honor_entries(queue, ["W2"], 2022), [
            {"title": "W2", "rank_before": 2, "rank_if_confirmed": 1},
        ])
        self.assertEqual(possible_honor_entries(queue, ["W2"], 2023), [])
        self.assertEqual(queue["outside_budget"][0]["screening"]["priority_score"], .20)


    def test_discovers_honor_for_work_outside_fulltext_queue_without_promoting_it(self):
        target = "https://openalex.org/W10"
        author = {"id": "https://openalex.org/A2", "name": "Jane Author",
                  "institutions": [{"id": "https://openalex.org/I20"}]}

        def work(key, title, authors=()):
            return {"citing_work_id": key, "title": title, "authors": authors, "abstract": "",
                    "publication_year": 2024, "cited_by_count": 0, "locations": [], "doi": None,
                    "type": "article", "venue": None}

        records = [work("W11", "Graph Dialogue Policy"), work("W12", "Scheduling Systems", [author])]
        metadata = {"title": "Graph Dialogue Policy"}
        ranking = rank_candidate_pool(records, metadata, [], 1, honor_weight=0)
        self.state.update(separate_impact_evidence=True, honor_sources=[])
        self.run.transition(self.state, "citation_review")
        write_json(self.run.result / "pool_W10.json", {"records": records, "target_metadata": metadata})
        write_json(self.run.result / "05_citing_candidates.json", [{
            "target_work_id": target, "target_title": metadata["title"], "requested_limit": 1, **ranking,
        }])
        authors = self.run.list_citing_authors(target, 0)["authors"]
        self.assertEqual(authors[0]["citing_works"][0]["rank"], 2)

        url = "https://cs.university.edu/news/award"
        http = SimpleNamespace(
            get_json=lambda *_args, **_kwargs: {"homepage_url": "https://www.university.edu"},
            get=lambda *_args, **_kwargs: SimpleNamespace(
                url=url, text="<h1>Department News</h1><h2>Jane Author named a 2022 ACM Fellow</h2>",
            ),
        )
        ctx = SimpleNamespace(http=http, http_error=RuntimeError, openalex=SimpleNamespace(
            BASE_URL="https://api.openalex.org", _params=lambda params: params,
        ))
        with patch("staged_retrieval.open_context", return_value=ctx):
            rejected = self.run.verify_discovered_honor(
                target, "a2", "https://university.edu.example/news/award",
                "ACM Fellow", 2022, "Jane Author ACM Fellow", "source is outside the university",
            )
            verified = self.run.verify_discovered_honor(
                target, "a2", url, "ACM Fellow", 2022,
                "Jane Author ACM Fellow", "an author of a real retrieved citing work",
            )
        self.assertEqual(rejected["outcome"], "no_verified_match")
        self.assertEqual(verified["outcome"], "verified")
        row = json.loads((self.run.result / "05_citing_candidates.json").read_text())[0]
        self.assertEqual(row["candidates"][0]["citing_work_id"], "W11")
        self.assertEqual(row["important_scholar_citations"][0]["citing_work_id"], "W12")
        self.assertEqual(row["honor_rank_changes"], [])
        self.assertEqual(row["fulltext_handoff"], [
            {"citing_work_id": "W11", "fulltext_priority": True, "important_scholar_citation": False},
            {"citing_work_id": "W12", "fulltext_priority": False, "important_scholar_citation": True},
        ])
        self.assertEqual(row["important_scholar_citations"][0]["honors"][0]["timing"], "before_publication")
        self.assertEqual(row["important_scholar_citations"][0]["screening"]["citation_context_status"],
                         "requires_full_text")

    def test_finishing_ambiguous_identity_records_stopping_decision(self):
        self.run.transition(self.state, "identity_review")
        self.assertEqual(self.run.finish("evidence insufficient"), "identity_needs_review")
        self.assertEqual(self.run.finish("retry finish"), "identity_needs_review")
        events = json.loads(self.run.events_path.read_text())
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["model_reason"], "evidence insufficient")
