import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from bs4 import BeautifulSoup

from citation_screening import load_citation_scoring
from evidence_followup import announcement_recipient, verify_official_honor
from fetch_citing_works import rank_candidate_pool
from staged_retrieval import StagedRun, possible_honor_entries


def write_json(path, data):
    path.write_text(json.dumps(data), encoding="utf-8")


class StagedRetrievalTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        directory = Path(temp.name) / "run"
        self.run = StagedRun(directory, Path(temp.name), write_json)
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

    def test_verified_and_selectable_counts_survive_reloading_a_shortlist(self):
        self.run.transition(self.state, "representative_choice")
        write_json(self.run.result / "representative_candidates.json", {
            "eligible_count": 3,
            "coverage": [{"eligible": True}, {"eligible": False}, {"eligible": False}],
            "works": [{"openalex_id": "W10", "title": "One", "abstract": "", "year": 2021, "venue": "ACL",
                       "selection_score": 1, "selection_reasons": [], "cited_by_count": 100}],
        })
        result = self.run.list_representative_candidates()
        self.assertEqual((result["eligible_count"], result["selectable_count"]), (3, 1))
        self.run.select([{"work_id": "W10", "reason": "meets the minimum"}])
        saved = json.loads((self.run.result / "04_selected_works.json").read_text(encoding="utf-8"))
        self.assertEqual(saved["eligible_after_candidate_minimum"], 1)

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
                  "institutions": [{"id": "https://openalex.org/I20", "display_name": "Example University"}]}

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
        first_url = "https://press.university.edu/awards"

        class WebError(RuntimeError):
            status = 503

        def get_page(page_url, **kwargs):
            if page_url == first_url:
                raise WebError("source offline")
            return SimpleNamespace(
                url=page_url, text="<h1>Department News</h1><h2>Jane Author named a 2022 ACM Fellow</h2>",
            )

        http = SimpleNamespace(
            get_json=lambda *_args, **_kwargs: {"homepage_url": "https://www.university.edu"},
            get=get_page,
        )
        ctx = SimpleNamespace(http=http, http_error=RuntimeError, openalex=SimpleNamespace(
            BASE_URL="https://api.openalex.org", _params=lambda params: params,
        ))
        with patch("staged_retrieval.open_context", return_value=ctx):
            self.state["honor_verification_limit"] = 0
            self.run.transition(self.state, "citation_review")
            with self.assertRaisesRegex(ValueError, "honor_verification_limit"):
                self.run.verify_discovered_honor(
                    target, "a2", url, "ACM Fellow", 2022, "Jane Author ACM Fellow", "test configured ceiling",
                )
            self.state["honor_verification_limit"] = None
            self.run.transition(self.state, "citation_review")
            for checked in range(5):
                rejected = self.run.verify_discovered_honor(
                    target, "a2", f"https://university.edu.example/news/{checked}",
                    "ACM Fellow", 2022, "Jane Author ACM Fellow", "source is outside the university",
                )
                self.assertEqual(rejected["outcome"], "no_verified_match")
            unavailable = self.run.verify_discovered_honor(
                target, "a2", first_url, "ACM Fellow", 2022,
                "Jane Author ACM Fellow", "first official page",
            )
            self.assertEqual(unavailable["outcome"], "source_unavailable")
            self.assertEqual(unavailable["failure"]["http_status"], 503)
            fallback = unavailable["fallback"]
            self.assertEqual(fallback["attempted_urls"][-1], first_url)
            self.assertIn('"Example University" -site:press.university.edu',
                          fallback["search_routes"][0]["queries"][0])
            verified = self.run.verify_discovered_honor(
                target, "a2", url, "ACM Fellow", 2022,
                "Jane Author ACM Fellow", "an author of a real retrieved citing work",
            )
        self.assertEqual(verified["outcome"], "verified")
        attempts = json.loads(self.run.events_path.read_text(encoding="utf-8"))
        self.assertEqual([event["outcome"] for event in attempts[-2:]], ["source_unavailable", "verified"])
        self.assertEqual(attempts[-2]["fallback"], unavailable["fallback"])
        self.assertIsNone(verified["fallback"])
        self.assertIsNone(verified["review"]["remaining_discovered_checks"])
        self.assertEqual(verified["review"]["dynamic_honor_coverage"],
                         {"authors_checked": 1, "authors_verified": 1, "pages_checked": 7})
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

    def test_prestige_has_graded_timing_uses_max_and_preserves_outside_evidence(self):
        authors = [{"id": f"A{i}", "name": f"Author {i}"} for i in range(1, 5)]
        work = {"citing_work_id": "W1", "title": "Graph Dialogue",
                "publication_year": 2023, "publication_date": "2023-08-20",
                "cited_by_count": 0, "locations": [], "abstract": "", "doi": None,
                "type": "article", "authors": authors}
        records = [{"openalex_id": f"A{i}", "honor": f"Research award {i}",
                    "award_year": year, "award_date": date, "source_url": "https://university.edu/award"}
                   for i, year, date in [(1, 2024, None), (2, 2023, None), (3, 2023, "2023-01-01"), (4, None, None)]]
        policy = load_citation_scoring({})
        def ranked(records):
            return rank_candidate_pool([work], {"title": "Graph Dialogue"}, records, 1,
                                       scoring=policy)["candidates"][0]
        self.assertEqual(ranked(records[:1])["screening"]["score_contributions"]["prestige"], .12)
        self.assertEqual(ranked(records[:2])["screening"]["score_contributions"]["prestige"], .135)
        self.assertEqual(ranked(records)["screening"]["score_contributions"]["prestige"], .15)
        self.assertEqual(ranked(records)["honors"][2]["timing"], "before_publication")
        self.assertEqual(ranked(records)["honors"][3]["timing"], "unknown")
        self.assertEqual(ranked([])["screening"]["author_prestige_status"], "no_verified_evidence")
        with self.assertRaises(ValueError):
            load_citation_scoring({"weights": {"prestige": .75}})

    def test_author_registry_groups_matching_orcids_across_papers(self):
        self.state["citation_scoring"] = load_citation_scoring({})
        self.run.transition(self.state, "citation_review")
        rows = [{"target_work_id": "https://openalex.org/W10", "target_title": "One", "candidates": [],
                 "authors_needing_review": [
            {"author": {"id": key, "orcid": "0000-0000-0000-0001", "name": "Jane Author"},
             "citing_work_ids": [citing], "max_relevance": .1}
            for key, citing in [("A1", "W1"), ("A2", "W2")]
        ]}]
        write_json(self.run.result / "05_citing_candidates.json", rows)
        profiles = [{"id": "A1", "summary_stats": {"h_index": 8}},
                    {"id": "A2", "summary_stats": {"h_index": 12}}]
        context = SimpleNamespace(http=SimpleNamespace(get_json=lambda *args, **kwargs: {"results": profiles}),
                                  openalex=SimpleNamespace(BASE_URL="https://api.openalex.org",
                                                            _params=lambda params: params), http_error=RuntimeError)
        with patch("staged_retrieval.open_context", return_value=context):
            self.run.build_author_registry(self.run.settings(self.state), rows)
        self.run.record_author_search("https://openalex.org/W10", "a2", "Jane Author awards",
                                      "no_reliable_source", "record a completed search")
        authors = self.run.list_citing_authors("https://openalex.org/W10", 0, "academic_record")
        self.assertEqual(authors["total"], 1)
        self.assertEqual(authors["authors"][0]["author_ids"], ["a1", "a2"])
        self.assertEqual(authors["authors"][0]["review_status"], "no_reliable_source")
        overview = self.run.author_review_overview()
        self.assertEqual(overview["targets"][0]["leads"][0]["academic_record_rank"], 1)
        self.assertEqual(overview["targets"][0]["leads"][0]["relevance_rank"], 1)
        events = json.loads(self.run.events_path.read_text(encoding="utf-8"))
        self.assertEqual([row["order"] for row in events if row["action"] == "review_citing_author_page"],
                         ["academic_record", "relevance"])


    def test_accepts_live_directory_publisher_and_separates_award_from_news_date(self):
        author = {"name": "Sam Researcher", "id": "A1", "orcid": "0000-0000-0000-0001"}
        url = "https://new-society.org/winners"
        org = {"id": "I20", "display_name": "New Scientific Society", "homepage_url": "https://new-society.org"}
        page = SimpleNamespace(url=url, text=(
            '<meta property="article:published_time" content="2025-01-01T12:00:00Z">'
            "<h1>Sam Researcher named Example Distinguished Fellow 2024</h1>"
            '<a href="https://orcid.org/0000-0000-0000-0001">ORCID</a>'
        ))
        http = SimpleNamespace(get_json=lambda *args, **kwargs: {"results": [org]},
                               get=lambda *args, **kwargs: page)
        ctx = SimpleNamespace(http=http, openalex=SimpleNamespace(BASE_URL="https://api.openalex.org",
                                                                 _params=lambda params: params))
        records = verify_official_honor(ctx, [{"author": author}], author, url,
                                        "Example Distinguished Fellow", 2024, awarding_organization=org["display_name"])
        self.assertEqual(records[0]["award_year"], 2024)
        self.assertEqual(records[0]["announcement_date"], "2025-01-01")
        self.assertEqual(records[0]["identity_basis"]["match"], "official_source_orcid")
        self.assertEqual(verify_official_honor(
            ctx, [{"author": author}], author, url, "Example Distinguished Fellow", 2025,
            awarding_organization=org["display_name"],
        ), [])

    def test_award_roster_requires_recipient_affiliation_when_orcid_is_absent(self):
        author = {"name": "Sam M. Researcher", "id": "A1",
                  "institutions": [{"id": "I10", "display_name": "Example University"}]}
        org_name = "Research Society"
        url = "https://new-society.org/winners"
        page = SimpleNamespace(
            url=url, text="<h1>Distinguished Research Fellows 2024</h1>"
                          "<ul><li>Sam Researcher, Example University</li></ul>",
        )

        def lookup(url, **kwargs):
            if url.endswith("/I10"):
                return {"homepage_url": "https://example.edu"}
            if "api.ror.org" in url:
                return {"items": [{"id": "https://ror.org/test", "names": [{"value": org_name}],
                                   "domains": ["new-society.org"]}]}
            return {"results": []}

        ctx = SimpleNamespace(
            http=SimpleNamespace(get_json=lookup, get=lambda *args, **kwargs: page),
            openalex=SimpleNamespace(BASE_URL="https://api.openalex.org", _params=lambda params: params),
        )
        def verify():
            return verify_official_honor(ctx, [{"author": author}], author, url,
                                         "Distinguished Research Fellow", 2024, awarding_organization=org_name)
        self.assertEqual(verify()[0]["identity_basis"]["match"], "award_roster_name_and_affiliation")
        page.text = page.text.replace("Example University", "Another Institution")
        self.assertEqual(verify(), [])
        page.text = page.text.replace("Another Institution", "Example University").replace("2024", "2024 finalists")
        self.assertEqual(verify(), [])

    def test_cohort_honor_connects_headline_recipient_and_award_year(self):
        html = """<article><h1>Two researchers named Example Society Fellows</h1>
            <time datetime="2022-12-07">December 7, 2022</time>
            <p>Robin Author and Taylor Example join a list of select members of the society.</p>
            <p>View a complete list of fellows in the class of 2023.</p></article>"""
        page = BeautifulSoup(html, "html.parser")
        excerpts, year = announcement_recipient(page, {"taylor example"}, "Example Society Fellow", 2023)
        self.assertEqual(year, 2023)
        self.assertEqual(len(excerpts), 3)
        self.assertIn("Taylor Example", excerpts[1])
        self.assertEqual(announcement_recipient(page, {"taylor example"}, "Example Society Fellow", 2022),
                         ([], None))
        self.assertEqual(announcement_recipient(page, {"taylor example"}, "Example Society Fellow", None)[1],
                         2023)

    def test_cohort_honor_ignores_attendees_and_unrelated_article_years(self):
        html = """<main><article><h1>Two researchers elected Example Society Fellows for 2026</h1>
            <p>Sam Author, Professor in Computing, receives the distinction.</p>
            <p>Alex Guest congratulated the honorees.</p>
            <p>Taylor Example was elected chair of the department.</p></article>
            <article><h1>Previous cohorts</h1><p>Alex Guest is a fellow from the class of 2018.</p></article></main>"""
        page = BeautifulSoup(html, "html.parser")
        self.assertEqual(announcement_recipient(page, {"sam author"}, "Example Society Fellow", 2026)[1], 2026)
        for person in ("alex guest", "taylor example"):
            self.assertEqual(announcement_recipient(page, {person}, "Example Society Fellow", 2026), ([], None))
        page.h1.string = "Two researchers nominated as Example Society Fellows for 2026"
        self.assertEqual(announcement_recipient(page, {"sam author"}, "Example Society Fellow", 2026),
                         ([], None))

    def test_verified_author_can_submit_a_different_dated_honor(self):
        target = "https://openalex.org/W10"
        author = {"id": "A1", "name": "Taylor Example", "institutions": [{"id": "I20"}]}
        work = {"citing_work_id": "W11", "title": "Learning Speech", "publication_year": 2024,
                "authors": [author], "abstract": "", "locations": [], "doi": None,
                "type": "article", "cited_by_count": 0}
        self.state["citation_scoring"] = load_citation_scoring({})
        self.run.transition(self.state, "citation_review")
        metadata = {"title": "Learning Speech"}
        ranking = rank_candidate_pool([work], metadata, [], 1, scoring=self.state["citation_scoring"])
        write_json(self.run.result / "05_citing_candidates.json", [
            {"target_work_id": target, "target_title": metadata["title"], "requested_limit": 1, **ranking},
        ])
        write_json(self.run.result / "pool_W10.json", {
            "records": [work], "target_metadata": metadata, "initial_ranking": ranking,
        })

        def page(url, **_kwargs):
            return SimpleNamespace(url=url, text="<h1>Taylor Example named Example Society Fellow</h1>"
                                    "<h2>Taylor Example awarded 2022 Research Medal</h2>")

        ctx = SimpleNamespace(http=SimpleNamespace(
            get=page, get_json=lambda *_args, **_kwargs: {"homepage_url": "https://example.edu"},
        ), http_error=RuntimeError, openalex=SimpleNamespace(
            BASE_URL="https://api.openalex.org", _params=lambda params: params,
        ))
        url = "https://example.edu/honors"
        with patch("staged_retrieval.open_context", return_value=ctx):
            first = self.run.verify_discovered_honor(target, "a1", url, "Example Society Fellow", None,
                                                      "Taylor Example society fellow", "a profile reported the honor")
            self.assertEqual(first["outcome"], "verified")
            self.assertEqual(first["review"]["queues"][0]["unverified_author_count"], 0)
            second = self.run.verify_discovered_honor(target, "a1", url, "Research Medal", 2022,
                                                       "Taylor Example medal", "a dated claim appeared separately")
            self.assertEqual(second["outcome"], "verified")
            with self.assertRaisesRegex(ValueError, "already checked"):
                self.run.verify_discovered_honor(target, "a1", url, "Research Medal", 2022,
                                                   "Taylor Example medal", "the same claim")
        queue = json.loads((self.run.result / "05_citing_candidates.json").read_text())[0]
        self.assertEqual(len(queue["candidates"][0]["honors"]), 2)
        self.assertEqual(queue["candidates"][0]["screening"]["score_contributions"]["prestige"], .15)
        self.assertEqual(second["review"]["dynamic_honor_coverage"]["authors_verified"], 1)

    def test_read_then_verify_requires_the_original_evidence_block(self):
        target = "https://openalex.org/W10"
        author = {"id": "A1", "name": "Taylor Example", "institutions": [{"id": "I20"}]}
        work = {"citing_work_id": "W11", "title": "Learning Speech", "publication_year": 2024,
                "authors": [author], "abstract": "", "locations": [], "doi": None,
                "type": "article", "cited_by_count": 0}
        self.state["citation_scoring"] = load_citation_scoring({})
        self.run.transition(self.state, "citation_review")
        metadata = {"title": "Learning Speech"}
        ranking = rank_candidate_pool([work], metadata, [], 1, scoring=self.state["citation_scoring"])
        write_json(self.run.result / "05_citing_candidates.json", [
            {"target_work_id": target, "target_title": metadata["title"], "requested_limit": 1, **ranking},
        ])
        write_json(self.run.result / "pool_W10.json", {
            "records": [work], "target_metadata": metadata, "initial_ranking": ranking,
        })
        html = ("<article><h1>Taylor Example awarded 2022 Research Medal</h1>"
                "<p>Another Author received a different award for novel research.</p></article>")
        ctx = SimpleNamespace(http=SimpleNamespace(
            get=lambda url, **kwargs: SimpleNamespace(url=url, text=html),
            get_json=lambda *_args, **_kwargs: {"homepage_url": "https://example.edu"},
        ), http_error=RuntimeError, openalex=SimpleNamespace(
            BASE_URL="https://api.openalex.org", _params=lambda params: params,
        ))
        with patch("staged_retrieval.open_context", return_value=ctx):
            read = self.run.read_author_source(target, "a1", "https://example.edu/award", "Taylor medal")
            self.assertEqual(read["reason"], "readable")
            self.assertEqual(read["next_action"], "select_original_evidence_or_find_identity_profile")
            with self.assertRaisesRegex(ValueError, "original block"):
                self.run.verify_author_evidence(read["source_ref"], ["made_up"], "Research Medal", 2022, "test")
            blocks = {b["kind"]: b["id"] for b in read["blocks"]}
            refused = self.run.verify_author_evidence(read["source_ref"], [blocks["p"]],
                                                       "Research Medal", 2022, "incorrect claim block")
            self.assertEqual(refused["source_check"]["reason"], "selected_blocks_not_supporting_claim")
            accepted = self.run.verify_author_evidence(read["source_ref"], [blocks["h1"]],
                                                       "Research Medal", 2022, "explicit award headline")
            self.assertEqual(accepted["outcome"], "verified")
        self.assertEqual(accepted["evidence"][0]["award_year"], 2022)
        self.assertEqual(accepted["review"]["dynamic_honor_coverage"]["authors_verified"], 1)
        log = json.loads(self.run.events_path.read_text(encoding="utf-8"))
        self.assertEqual(log[0]["source_ref"], log[-1]["source_ref"])
        self.assertEqual(log[-1]["selected_block_ids"], [blocks["h1"]])

    def test_finishing_ambiguous_identity_records_stopping_decision(self):
        self.run.transition(self.state, "identity_review")
        self.assertEqual(self.run.finish("evidence insufficient"), "identity_needs_review")
        self.assertEqual(self.run.finish("retry finish"), "identity_needs_review")
        events = json.loads(self.run.events_path.read_text())
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["model_reason"], "evidence insufficient")
