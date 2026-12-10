import io
import unittest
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
