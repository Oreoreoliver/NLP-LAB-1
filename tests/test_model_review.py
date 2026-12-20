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

    def pair(self, original=None, alternate=None):
        self.pages = {
            "https://test.edu/person/local": original or (
                '<h1>李明</h1><p>morgan.lee [AT] test [DOT] edu</p>'
                '<a href="./bio">[English]</a><p>研究学会会士</p>'),
            "https://test.edu/person/bio": alternate or (
                '<h1>Morgan Lee</h1><p>morgan.lee@test.edu</p>'),
        }
        def get(url, **kwargs):
            body = self.pages[url]
            return SimpleNamespace(text=body, body=body.encode(), url=url, headers={})
        self.ctx.http.get = get
        self.url = next(iter(self.pages))
        self.read()

    def submit_translation(self, ids=None, alias="李明"):
        alt = self.run.read_author_source(self.target, "a1", "https://test.edu/person/bio", "profile")
        return self.submit(judgment(recipient_quote="李明", honor_quote="研究学会会士",
                           identity_block_ids=[b["id"] for b in alt["blocks"]] if ids is None else ids),
                           None, author_alias=alias, identity_source_ref=alt["source_ref"])

    def test_language_hints_are_local_and_do_not_spend_budget(self):
        self.html = ('<link rel="alternate" hreflang="fr" href="/fr">'
                     '<a href="/en#bio">[English]</a><a href="/en">English</a>'
                     '<a href="//other.edu/en">English</a><a href="javascript:void(0)">English</a>'
                     '<a href="http://test.edu/unsafe">English</a><a href="#header">[中文]</a>'
                     '<a href="/students">Students</a><h1>李明</h1><p>研究学会会士</p>'
                     + '<li>Coauthors: Morgan Lee and others, 2020</li>' * 25)
        self.read()
        self.assertEqual(set(self.page["language_links"]), {"https://test.edu/en", "https://test.edu/fr"})
        self.assertEqual(self.page["remaining_source_pages"], 3)
        self.assertTrue(any("研究学会会士" in x["text"] for x in self.page["blocks"]))
        self.assertLessEqual(len(self.page["blocks"]), 18)
        result = self.submit(judgment(recipient_quote="李明", honor_quote="研究学会会士"), None)
        self.assertEqual(result["source_check"]["reason"], "identity_unconfirmed")
        self.assertEqual(result["fallback"]["language_links"], self.page["language_links"])
        self.assertIn("read_citing_author_source", result["fallback"]["next_action"])
        self.assertFalse(self.data("05_citing_candidates.json")[0]["important_scholar_citations"])

    def test_same_author_language_switch_requires_link_and_shared_contact(self):
        self.pair()
        self.assertEqual(self.submit(judgment(recipient_quote="李明", honor_quote="研究学会会士"),
                                     None)["outcome"], "no_verified_match")
        result = self.submit_translation()
        self.assertEqual(result["outcome"], "verified")
        self.assertEqual(result["evidence"][0]["identity_basis"]["match"], "linked_language_profiles")
        self.assertIsNone(result["evidence"][0]["award_year"])
        audit = self.data("10_identity_evidence.json")[-1]
        self.assertEqual(audit["source_check"]["identity_source_ref"],
                         self.data("08_citing_source_reads.json")[-1]["source_ref"])
        self.assertTrue(audit["source_check"]["identity_digest"])
        self.assertEqual(len(self.run.used_sources(self.data("06_decisions.json"))), 2)
        self.assertEqual(validate_handoff(self.data("04_selected_works.json")["works"],
                                        self.data("05_citing_candidates.json")), 1)

    def test_missing_identity_blocks_has_specific_guidance_and_can_be_corrected(self):
        self.pair()
        failure = self.submit_translation(ids=[])
        self.assertFalse(failure["evidence"])
        self.assertIn("identity_block_ids", failure["fallback"]["next_action"])
        self.assertTrue(failure["fallback"]["identity_source_ref"])
        self.assertEqual(self.submit_translation()["outcome"], "verified")

    def test_unlinked_shared_contact_is_not_identity_evidence(self):
        self.pair(original='<h1>李明</h1><p>morgan.lee@test.edu</p><p>研究学会会士</p>')
        self.assertFalse(self.submit_translation()["evidence"])

    def test_language_link_with_different_contact_is_not_identity_evidence(self):
        self.pair(alternate='<h1>Morgan Lee</h1><p>other@test.edu</p>')
        self.assertFalse(self.submit_translation()["evidence"])

    def test_bilingual_heading_binds_alias_but_coauthor_list_does_not(self):
        self.pair(original='<h1>李明</h1><p>研究学会会士</p>',
                  alternate='<h1>李明</h1><li>Paper by Morgan Lee, Taylor Green</li>')
        self.assertFalse(self.submit_translation()["evidence"])
        self.pages["https://test.edu/person/bilingual"] = '<h1>Morgan Lee（李明）</h1>'
        alt = self.run.read_author_source(self.target, "a1", "https://test.edu/person/bilingual", "alias")
        result = self.submit(judgment(recipient_quote="李明", honor_quote="研究学会会士",
                             identity_block_ids=["b1"]), None, author_alias="李明",
                             identity_source_ref=alt["source_ref"])
        self.assertEqual(result["outcome"], "verified")

    def test_secondary_profile_conflict_beats_matching_contacts(self):
        self.pair(alternate='<h1>Morgan Lee</h1><p>morgan.lee@test.edu</p>'
                  '<a href="https://orcid.org/0000-0000-1234-1234">ORCID</a>')
        self.assertEqual(self.submit_translation()["source_check"]["reason"], "identity_conflict")

    def test_language_link_does_not_override_ambiguous_identity(self):
        pool = self.data("pool_W10.json")
        pool["initial_ranking"]["authors_needing_review"].append(
            {"author": dict(self.author, id="A2", orcid=None)})
        write(self.d / "pool_W10.json", pool)
        self.pair()
        self.assertEqual(self.submit_translation()["source_check"]["reason"], "ambiguous_identity")

    def test_correcting_author_alias_is_a_new_submission(self):
        self.pair()
        self.assertFalse(self.submit_translation(alias="")["evidence"])
        self.assertEqual(self.submit_translation()["outcome"], "verified")
        with self.assertRaisesRegex(ValueError, "already checked"):
            self.submit_translation()

    def submit_roster(self, line, *, other=False, registry=None):
        pool = self.data("pool_W10.json")
        org = {"id": "I20", "ror": "https://ror.org/012345678", "display_name": "Test University"}
        pool["initial_ranking"]["authors_needing_review"][0]["author"]["institutions"] = [org]
        if other:
            pool["initial_ranking"]["authors_needing_review"].append(
                {"author": dict(self.author, id="A2", orcid=None, institutions=[org])})
        write(self.d / "pool_W10.json", pool)
        self.url = "https://society.org/awards"
        self.html = f"<h1>Fellow of the Computing Society (2022)</h1><p>{line}</p>"
        def get_json(url, **kwargs):
            if url == "https://api.ror.org/v2/organizations/012345678":
                if registry is not None:
                    return registry
                return {"id": org["ror"], "status": "active",
                        "names": [{"value": "TU", "types": ["acronym"]},
                                  {"value": "Université de Test", "types": ["label"]}]}
            return {"homepage_url": "https://test.edu"}
        self.ctx.http.get_json = get_json
        with patch("evidence_followup.organization_domains", return_value=[("I55", "society.org")]):
            self.page = self.run.read_author_source(self.target, "a1", self.url, "honor list",
                                                   awarding_organization="Computing Society")
            self.ids = [b["id"] for b in self.page["blocks"]]
            return self.submit(judgment(recipient_quote="Morgan Lee"))

    def test_roster_uses_full_registered_name_of_paper_institution(self):
        result = self.submit_roster("Morgan Lee Université de Test (TU)")
        self.assertEqual(result["outcome"], "verified")
        match = result["source_check"]["registered_affiliation"]
        self.assertEqual(match["ror"], "https://ror.org/012345678")
        self.assertEqual(match["block_id"], "b2")

    def test_roster_acronym_alone_does_not_prove_affiliation(self):
        self.assertFalse(self.submit_roster("Morgan Lee, TU")["evidence"])

    def test_roster_registration_for_another_institution_is_rejected(self):
        result = self.submit_roster("Morgan Lee, Université de Test", registry={
            "id": "https://ror.org/087654321", "status": "active",
            "names": [{"value": "Université de Test", "types": ["label"]}]})
        self.assertFalse(result["evidence"])

    def test_registered_name_must_not_be_part_of_a_different_university(self):
        self.assertFalse(self.submit_roster("Morgan Lee, Nouvelle Université de Test")["evidence"])

    def test_registered_affiliation_cannot_resolve_homonyms(self):
        result = self.submit_roster("Morgan Lee, Université de Test", other=True)
        self.assertEqual(result["source_check"]["reason"], "ambiguous_identity")

    def test_contact_and_link_without_a_personal_name_are_not_enough(self):
        self.pair(alternate='<p>morgan.lee@test.edu</p><li>Morgan Lee and coauthors</li>')
        self.assertFalse(self.submit_translation()["evidence"])

    def test_same_page_bilingual_heading_and_no_extra_read(self):
        self.html = "<h1>李明 (Morgan Lee)</h1><p>研究学会会士</p>"
        self.read()
        result = self.submit(judgment(recipient_quote="李明", honor_quote="研究学会会士"),
                             None, author_alias="李明")
        self.assertEqual(result["outcome"], "verified")
        self.assertEqual(len(self.data("08_citing_source_reads.json")), 1)

    def test_alternate_link_cannot_bypass_budget(self):
        state = self.run.state()
        state["honor_verification_limit"] = 1
        self.run.transition(state, "citation_review")
        self.pair()
        result = self.submit(judgment(recipient_quote="李明", honor_quote="研究学会会士"), None)
        self.assertIn("No new URLs", result["fallback"]["next_action"])
        self.assertEqual(result["fallback"]["remaining_source_pages"], 0)
        with self.assertRaisesRegex(ValueError, "limit exhausted"):
            self.submit_translation()

    def test_profile_link_must_be_in_snapshot_not_just_editable_preview(self):
        self.pair(original='<h1>李明</h1><p>morgan.lee@test.edu</p><p>研究学会会士</p>')
        records = self.data("08_citing_source_reads.json")
        records[0]["language_links"] = ["https://test.edu/person/bio"]
        write(self.d / "08_citing_source_reads.json", records)
        self.assertFalse(self.submit_translation()["evidence"])

    def test_contact_is_not_enough_with_a_changed_alternate_document(self):
        self.pair()
        alt = self.run.read_author_source(self.target, "a1", "https://test.edu/person/bio", "profile")
        self.pages[alt["source_url"]] += "<p>changed</p>"
        self.assertFalse(self.submit_translation()["evidence"])

    def test_registration_is_not_a_prefix_match(self):
        self.assertFalse(self.submit_roster("Morgan Lee, Université de Test West Campus")["evidence"])

    def test_unavailable_registry_leaves_affiliation_unconfirmed(self):
        self.assertFalse(self.submit_roster("Morgan Lee, Université de Test", registry={})["evidence"])

    def test_literal_conflicting_orcid_is_not_ignored(self):
        self.pair(alternate='<h1>Morgan Lee</h1><p>morgan.lee@test.edu ORCID: 0000-0000-1234-1234</p>')
        self.assertEqual(self.submit_translation()["source_check"]["reason"], "identity_conflict")

    def test_alternate_profile_can_bind_alias_to_published_orcid(self):
        self.pair(alternate='<h1>李明 ORCID: 0000-0000-1234-5678</h1>')
        self.assertEqual(self.submit_translation()["outcome"], "verified")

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
