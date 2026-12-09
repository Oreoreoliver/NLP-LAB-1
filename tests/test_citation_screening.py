import unittest
from unittest.mock import patch

from citation_screening import group_versions, honor_matches, rank_candidates
from fetch_citing_works import fetch_candidates


def work(work_id, title, *, author=None, doi=None, kind="article", citations=0, locations=()):
    return {
        "citing_work_id": work_id, "title": title, "abstract": "", "doi": doi,
        "publication_year": 2023, "type": kind, "cited_by_count": citations,
        "authors": [author] if author else [], "locations": list(locations),
    }


class CitationScreeningTests(unittest.TestCase):
    def test_only_corroborated_versions_are_merged(self):
        first = {"id": "A123"}
        published = work("W1", "Dialogue Policy", author=first, doi="10.1/final")
        preprint = work("W2", "Dialogue Policy", author=first, kind="preprint")
        homonym = work("W3", "Dialogue Policy", author={"id": "A456"}, kind="preprint")
        repeated = work("W4", "Alternate title", doi="https://doi.org/10.1/FINAL")
        groups, merges = group_versions([preprint, homonym, published, repeated])

        self.assertEqual([row["citing_work_id"] for row in groups[0]], ["W1", "W4", "W2"])
        self.assertEqual([row["reason"] for row in merges],
                         ["same_doi", "preprint_and_publication_match"])
        self.assertEqual(len(groups), 2)

    def test_honors_match_identity_and_record_award_timing(self):
        known = {"name": "Kai Yu", "id": "A123", "orcid": "https://orcid.org/0000-0001-0000-0001"}
        homonym = {**known, "orcid": "0000-0001-0000-0002"}
        awards = [{"openalex_id": "A123", "orcid": known["orcid"], "honor": "Fellow",
                   "award_year": 2026, "source_url": "https://example.org/award"}]

        self.assertEqual(honor_matches([homonym], awards, 2023, None), [])
        self.assertEqual(honor_matches([known], awards, 2023, "a123"), [])
        self.assertEqual(honor_matches([known], awards, 2023, None)[0]["timing"], "after_publication")
        ranked, _, _ = rank_candidates([work("W1", "Dialogue Policy", author=known)],
                                       {"title": "Dialogue Policy"}, awards, 1)
        self.assertFalse(ranked[0]["screening"]["honor_before_publication"])
        self.assertEqual(ranked[0]["screening"]["priority_score"], 0.7)

    def test_relevance_outweighs_raw_citation_count_and_leaves_audit(self):
        unrelated = work("W1", "Container scheduling", citations=10000, author={"id": "A1"})
        relevant = work("W2", "Structured Dialogue Policy", citations=1, author={"id": "A2"})
        ranked, _, pending = rank_candidates(
            [unrelated, relevant], {"title": "Structured Dialogue Policy"}, [], 1
        )

        self.assertEqual([item["citing_work_id"] for item in ranked], ["W2", "W1"])
        self.assertEqual(ranked[1]["screening"]["status"], "outside_budget")
        self.assertEqual(pending[0]["author"]["id"], "A2")

    def test_fetch_reserves_recent_slots_and_applies_scope(self):
        def response(url, params):
            ids = [9, 1] if params["sort"] == "publication_date:desc" else list(range(1, 7))
            return ({"meta": {"count": 20}, "results": [
                {"id": f"W{num}", "display_name": f"Paper {num}"} for num in ids
            ]}, url)
        with patch("fetch_citing_works.openalex_json", side_effect=response) as fetch:
            result = fetch_candidates("W10", 2, pool_limit=6, from_year=2020, to_year=2024,
                                      work_types=["article"], target_metadata={"title": "Paper"})

        self.assertEqual(result["pool_count"], 6)
        ranked = result["candidates"] + result["outside_budget"]
        self.assertIn("W9", {candidate["citing_work_id"] for candidate in ranked})
        self.assertEqual(
            fetch.call_args_list[0].args[1]["filter"],
            "referenced_works:W10,from_publication_date:2020-01-01,to_publication_date:2024-12-31,type:article",
        )
