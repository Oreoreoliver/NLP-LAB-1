import unittest

from bs4 import BeautifulSoup

from evidence_followup import institutional_candidates, publisher_identity_evidence, verify_announcement


class EvidenceFollowupTests(unittest.TestCase):
    def test_publisher_evidence_requires_same_author_in_same_lab(self):
        def record(doi, orcid, affiliation):
            return {"DOI": doi, "author": [{"given": "Lu", "family": "Chen", "ORCID": orcid,
                                           "affiliation": [{"name": affiliation}]}]}

        evidence = publisher_identity_evidence([
            record("10.1/ONE", "0000-0001-8687-4806", "X-LANCE Lab, Shanghai Jiao Tong University"),
            record("10.1/TWO", "https://orcid.org/0000-0001-8687-4806",
                   "X-LANCE Lab, Shanghai Jiao Tong University"),
            record("10.1/OTHER", "0000-0002-5685-7017", "Shanghai Jiao Tong University"),
        ], "Lu Chen", "Shanghai Jiao Tong University", "X-LANCE")

        self.assertEqual(list(evidence), ["0000-0001-8687-4806"])
        self.assertEqual(list(evidence["0000-0001-8687-4806"]), ["10.1/one", "10.1/two"])

    def test_announcement_ignores_homonym_at_another_institution(self):
        source = {"institution_id": "I10", "honor": "ACM Fellow", "award_year": 2014,
                  "url": "https://example.org/award"}
        page = BeautifulSoup("<h1>Michael Example and Another Person named 2014 ACM Fellows</h1>",
                             "html.parser")

        def row(author_id, institution):
            return {"author": {"id": author_id, "name": "Michael Example",
                               "institutions": [{"id": institution}]}}

        candidates = institutional_candidates([row("A1", "I10"), row("A2", "I20")], "I10")
        awards = verify_announcement(page, source, candidates)
        self.assertEqual([award["openalex_id"] for award in awards], ["A1"])
        self.assertEqual(verify_announcement(page, {**source, "award_year": 2015}, candidates), [])
        unresolved = institutional_candidates([row("A1", "I10"), row("A3", "I10")], "I10")
        self.assertEqual(verify_announcement(page, source, unresolved), [])
