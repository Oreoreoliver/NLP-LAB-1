import unittest
from types import SimpleNamespace

from run_retrieval import orcid_dois, verify_catalog


class AttributionTests(unittest.TestCase):
    def test_shared_author_profile_does_not_make_both_works_eligible(self):
        confirmed = SimpleNamespace(
            work_id="openalex:W2946824041", title="AgentGraph", doi="10.1109/taslp.2019.2919872",
            openalex_author_id="A5100605093", openalex_id="W2946824041",
        )
        uncertain = SimpleNamespace(
            work_id="openalex:W2011198146", title="Port scheduling", doi="10.1016/j.ejor.2006.06.033",
            openalex_author_id=confirmed.openalex_author_id, openalex_id="W2011198146",
        )
        orcid = {confirmed.doi: [{"provider": "orcid", "put_code": 220369473}]}
        verified, audit = verify_catalog([uncertain, confirmed], orcid, lambda work: [])

        self.assertEqual(verified, [confirmed])
        self.assertEqual([row["status"] for row in audit], ["needs_review", "verified"])
        self.assertEqual(audit[1]["evidence"], orcid[confirmed.doi])

    def test_reviewed_source_matches_only_the_exact_work_id(self):
        reviewed = SimpleNamespace(work_id="openalex:W1", openalex_id="W1", doi=None, title="Same title")
        other = SimpleNamespace(work_id="openalex:W2", openalex_id="W2", doi=None, title="Same title")
        evidence = {"url": "https://example.org/paper", "basis": "author affiliation"}
        verified, audit = verify_catalog([reviewed, other], {}, lambda work: [], {"W1": evidence})

        self.assertEqual(verified, [reviewed])
        self.assertEqual(audit[0]["evidence"], [{**evidence, "provider": "manual_review"}])
        self.assertEqual(audit[1]["status"], "needs_review")

    def test_orcid_only_accepts_self_dois(self):
        payload = {"group": [{"work-summary": [{
            "put-code": 123,
            "external-ids": {"external-id": [
                {"external-id-type": "doi", "external-id-value": "10.1/WORK",
                 "external-id-relationship": "self"},
                {"external-id-type": "doi", "external-id-value": "10.1/CONTAINER",
                 "external-id-relationship": "part-of"},
            ]},
        }]}]}
        records = orcid_dois(payload, "https://pub.orcid.org/example", str.lower)

        self.assertEqual(list(records), ["10.1/work"])
        self.assertEqual(records["10.1/work"][0]["put_code"], 123)
