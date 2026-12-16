import io
import unittest
from unittest.mock import patch
from types import SimpleNamespace

from evidence_followup import inspect_official_honor


class HttpError(RuntimeError):
    status = 403


class HonorSourceRegressionTests(unittest.TestCase):
    def setUp(self):
        self.author = {"id": "A1", "name": "Ming Zhang", "orcid": "0000-0001-1234-1234",
                       "institutions": [{"id": "I10", "display_name": "Example University"}]}
        self.url = "https://example.edu/honors"
        self.responses = {}
        self.ctx = SimpleNamespace(
            http=SimpleNamespace(get=self.get, get_json=self.get_json),
            openalex=SimpleNamespace(BASE_URL="https://api.openalex.org", _params=lambda params: params),
            http_error=HttpError,
        )

    def get(self, url, **kwargs):
        body, status, final_url, media_type = self.responses[url]
        if isinstance(body, Exception):
            raise body
        return SimpleNamespace(body=body, text=body.decode("utf-8", errors="replace"), status=status,
                               url=final_url or url, headers={"content-type": media_type})

    def get_json(self, url, **kwargs):
        if url.endswith("/I10"):
            return {"homepage_url": "https://example.edu/"}
        return {"results": [], "items": []}

    def check(self, honor="Example Research Fellow", year=None, **kwargs):
        return inspect_official_honor(self.ctx, [{"author": self.author}], self.author,
                                      self.url, honor, year, **kwargs)

    def test_profile_is_not_a_blanket_endorsement(self):
        for claim in (
            "His former advisor Alice Carter was elected an Example Research Fellow in 2021.",
            "Ming Zhang congratulated Jordan Green, who was named an Example Research Fellow in 2021.",
            "Ming Zhang has never been an Example Research Fellow in 2021.",
            "Ming Zhang was nominated for Example Research Fellow in 2021.",
            "Alice Carter was named an Example Research Fellow in 2021.",
        ):
            with self.subTest(claim=claim):
                self.responses[self.url] = (f"<h1>Ming Zhang</h1><p>{claim}</p>".encode(), 200, None, "text/html")
                self.assertFalse(self.check(year=2021)["evidence"])

    def test_year_belongs_to_the_honor_and_not_the_job(self):
        self.responses[self.url] = (b"<h1>Ming Zhang</h1><p>Ming Zhang joined in 2011 and was named "
                                    b"an Example Research Fellow in 2021.</p>", 200, None, "text/html")
        self.assertFalse(self.check(year=2011)["evidence"])
        self.assertEqual(self.check()["evidence"][0]["award_year"], 2021)

    def test_long_bilingual_profile_and_multiple_honors(self):
        body = "<h3>Ming Zhang (张明)</h3><p>" + "Research interests. " * 55
        body += "He was named an ACM Fellow in 2018 and an IEEE Fellow in 2021.</p>"
        self.responses[self.url] = (body.encode(), 200, None, "text/html")
        self.assertFalse(self.check("IEEE Fellow", 2018)["evidence"])
        self.assertEqual(self.check("IEEE Fellow")["evidence"][0]["award_year"], 2021)

    def test_appositive_on_single_subject_profile(self):
        for sentence, expected in [
            ("A scientist, IEEE Fellow, and editor, he serves on the board.", True),
            ("A scientist, IEEE Fellow, and editor, Jane Doe serves on the board.", False),
            ("His mentor, an IEEE Fellow, also serves on the board.", False),
        ]:
            self.responses[self.url] = (f"<h1>Ming Zhang</h1><p>{sentence}</p>".encode(), 200, None, "text/html")
            self.assertEqual(bool(self.check("IEEE Fellow")["evidence"]), expected)

    @patch("evidence_followup.pdf_pages")
    def test_cohort_can_span_roster_pages_but_cannot_cross_sections(self, pages):
        from evidence_followup import preview_honor_source
        self.responses[self.url] = (b"%PDF-1.7 test", 200, None, "application/pdf")
        self.author["institutions"][0]["display_name"] = "Example University (United States)"
        first = (1, "2021 Example Research Fellows\nAnn Smith\nAny College\nFor contributions to databases")
        middle = (2, "Max Wong\nOther College\nFor contributions to graph theory")
        last = (3, "Ming Zhang\nExample University\nFor contributions to learning")
        pages.return_value = [first, middle, last]
        self.assertEqual(self.check(year=2021)["evidence"][0]["page_number"], 3)
        preview = preview_honor_source(self.ctx, self.author, self.url)
        self.assertTrue(any("Ming Zhang | Example University" in b["text"] for b in preview["blocks"]))
        for bad in ["Other honors", "Nominees", "2022 Example Research Fellows", "About the organization"]:
            pages.return_value = [first, (2, bad), last]
            self.assertFalse(self.check(year=2021)["evidence"])

    def test_speaker_biography_requires_a_scoped_subject(self):
        for phrase, expected in [
            ("Ming Zhang is a researcher at Example University. He develops algorithms. He is an IEEE Fellow.", True),
            ("Ming Zhang met a colleague at Example University. He is an IEEE Fellow.", False),
            ("Ming Zhang is a researcher at Example University. Her advisor Jane Lee is an IEEE Fellow.", False),
            ("Ming Zhang is an author at Example University. Jane Lee joined him. She is an IEEE Fellow.", False),
        ]:
            self.responses[self.url] = (f"<h1>Conference program</h1><p>{phrase}</p>".encode(), 200, None, "text/html")
            self.assertEqual(bool(self.check("IEEE Fellow")["evidence"]), expected)

    def test_named_roster_paragraph_needs_matching_organization_and_scope(self):
        self.author["institutions"][0]["display_name"] = "Example University (United States)"
        for title, org, ok in [("Example Research Fellows 2024", "Example University", True),
                               ("Example Research Fellows 2024", "Other University", False),
                               ("Example Research Fellows 2024 Nominees", "Example University", False)]:
            html = f"<h1>{title}</h1><p>Ming Zhang – {org} – For contributions to computing.</p>"
            self.responses[self.url] = (html.encode(), 200, None, "text/html")
            self.assertEqual(bool(self.check(year=2024)["evidence"]), ok)

    def test_job_and_fellow_award_are_not_election_to_fellow(self):
        self.responses[self.url] = (
            b"<h1>Ming Zhang</h1><p>Ming Zhang is a Professor of Engineering.</p>"
            b"<p>He received an IEEE Fellow Award in 2022.</p>", 200, None, "text/html")
        self.assertFalse(self.check("Professor of Engineering")["evidence"])
        self.assertFalse(self.check("IEEE Fellow")["evidence"])

    def test_plain_http_link_is_upgraded_before_request(self):
        official = self.url
        self.responses[official] = (b"<h1>Ming Zhang named Example Research Fellow</h1>", 200, None, "text/html")
        self.url = official.replace("https:", "http:")
        self.assertEqual(self.check()["evidence"][0]["source_url"], official)

    def test_sibling_department_needs_directory_confirmation(self):
        self.url = "https://cs.example.edu/fellows"
        self.responses[self.url] = (b"<h1>Ming Zhang elected Example Research Fellow</h1>", 200, None, "text/html")

        def lookup(url, **kwargs):
            if url.endswith("/I10"):
                return {"homepage_url": "https://web.example.edu/"}
            if "api.ror.org" in url:
                return {"items": items}
            return {"results": []}

        self.ctx.http.get_json = lookup
        items = [{"id": "R1", "names": [{"value": "Unrelated College"}], "domains": ["example.edu"]}]
        self.assertEqual(self.check()["reason"], "publisher_unconfirmed")
        items[0]["names"][0]["value"] = "Example University"
        self.assertEqual(self.check()["evidence"][0]["publisher_domain"], "example.edu")

    def test_surname_requires_unique_person_in_affiliated_news_headline(self):
        for title, allowed in [("School names Ming Zhang its next chair", True),
                               ("Ming Zhang and Alice Zhang in the news", False),
                               ("Alice Zhang joins the faculty", False)]:
            html = (f"<h1>{title}</h1><p>Zhang was named a rising star in 2005 and an ACM Fellow in 2020.</p>")
            self.responses[self.url] = (html.encode(), 200, None, "text/html")
            self.assertEqual(bool(self.check("ACM Fellow", 2020)["evidence"]), allowed)
            self.assertFalse(self.check("ACM Fellow", 2005)["evidence"])

    def test_transport_403_and_empty_202_are_not_honor_misses(self):
        self.responses[self.url] = (HttpError(), 403, None, "text/html")
        denied = self.check()
        self.assertEqual(denied["reason"], "http_error")
        self.assertEqual(denied["http_status"], 403)
        self.responses[self.url] = (b"", 202, None, "text/html")
        empty = self.check()
        self.assertEqual(empty["reason"], "empty_document")
        self.assertEqual(empty["http_status"], 202)

    def test_directory_redirect_is_not_a_readable_author_bio(self):
        self.responses[self.url] = (b"<h1>People directory</h1>", 200, "https://example.edu/people", "text/html")
        result = self.check()
        self.assertEqual(result["reason"], "redirect_not_evidence")
        self.assertEqual(result["final_url"], "https://example.edu/people")

    def test_pdf_viewer_is_reported_separately(self):
        viewer = b'<title>list.pdf</title><div id="viewerContainer"></div>'
        self.responses[self.url] = (viewer, 200, None, "text/html")
        self.assertEqual(self.check()["reason"], "pdf_preview_without_document")

    def test_affiliation_publisher_can_report_another_organizations_award(self):
        self.responses[self.url] = (b"<h1>Ming Zhang named 2023 Example Research Fellow</h1>", 200, None, "text/html")
        result = self.check(awarding_organization="Example Research Society")
        self.assertEqual(result["evidence"][0]["award_year"], 2023)
        self.assertEqual(result["evidence"][0]["awarding_organization"], "Example Research Society")
        self.assertEqual(result["evidence"][0]["publisher_domain"], "example.edu")

    def test_resolves_expanded_fellow_title_against_official_acronym(self):
        self.responses[self.url] = (
            b"<article><h1>Two professors elected EXS Fellows for 2026</h1>"
            b"<p>Ming Zhang, Professor of Computing, receives the distinction.</p></article>",
            200, None, "text/html",
        )
        result = self.check("Fellow of the Example Society (EXS)", 2026)
        self.assertEqual(result["evidence"][0]["award_year"], 2026)

    def test_official_link_delegates_a_pdf_and_retains_its_page(self):
        from pypdf import PdfWriter
        from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

        def name(value):
            return NameObject(value)

        writer = PdfWriter()
        page = writer.add_blank_page(width=612, height=792)
        font = DictionaryObject({name("/Type"): name("/Font"), name("/Subtype"): name("/Type1"),
                                 name("/BaseFont"): name("/Helvetica")})
        page[name("/Resources")] = DictionaryObject({name("/Font"): DictionaryObject({name("/F1"): font})})
        stream = DecodedStreamObject()
        stream.set_data(b"BT /F1 12 Tf 48 720 Td (2023 Example Research Fellows) Tj 0 -24 Td (Ming Zhang - Example University) Tj ET")
        page[name("/Contents")] = stream
        output = io.BytesIO()
        writer.write(output)
        self.url = "https://cdn.example.net/awards.pdf"
        parent = "https://example.edu/official-awards"
        self.responses[self.url] = (output.getvalue(), 200, None, "application/pdf")
        self.responses[parent] = (
            b'<h1>Example University News</h1><a href="https://cdn.example.net/awards.pdf">Official Example Research Fellows roster</a>',
            200, None, "text/html",
        )
        self.assertEqual(self.check()["reason"], "publisher_unconfirmed")
        self.assertEqual(self.check(official_linking_url=parent)["evidence"][0]["page_number"], 1)

    def test_table_uses_linked_native_name_and_separate_award_year_cell(self):
        profile = "https://example.edu/ming-zhang"
        self.responses[profile] = (
            "<h1>Ming Zhang（张明）</h1><a href='https://orcid.org/0000-0001-1234-1234'>ORCID</a>".encode(),
            200, None, "text/html",
        )
        self.responses[self.url] = (
            ("<h1>获奖项目一览表</h1><table><tr><th>获奖人</th><th>奖项</th><th>获奖年度</th><th>获奖等级</th></tr>"
             "<tr><td>张明、陈安</td><td>省科技奖</td><td>2021</td><td>三等奖</td></tr>"
             "<tr><td>王京</td><td>省科技奖</td><td>2023</td><td>一等奖</td></tr></table>").encode(),
            200, None, "text/html",
        )
        self.assertEqual(self.check("省科技奖")["reason"], "identity_unconfirmed")
        result = self.check("省科技奖（三等奖）", author_alias="张明", identity_source_url=profile)
        self.assertEqual(result["evidence"][0]["award_year"], 2021)
        self.assertEqual(result["evidence"][0]["award_role"], "三等奖")
        self.assertFalse(self.check("省科技奖（一等奖）", author_alias="张明",
                                    identity_source_url=profile)["evidence"])

    def test_reachability_does_not_confirm_an_unrelated_recipient(self):
        self.responses[self.url] = (b"<h1>Another Person named 2023 Example Research Fellow</h1>", 200, None,
                                    "text/html")
        self.assertEqual(self.check()["reason"], "identity_unconfirmed")
