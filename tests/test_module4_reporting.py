import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from handoff.module4.build_report import build
from handoff.module4.pdf_evidence import check_excerpt, normalized_pages
from staged_retrieval import StagedRun


def record(citing_id, *, fulltext="parsed", context="reviewed", occurrences=None):
    return {
        "target_work_id": "W-target",
        "target_title": "Target work",
        "citing_work_id": citing_id,
        "citing_title": f"Citing {citing_id}",
        "fulltext": {"status": fulltext},
        "reference_match": {"status": "matched" if fulltext == "parsed" else "unavailable"},
        "citation_context": {"status": context},
        "occurrences": occurrences or [],
    }


class ModuleFourReportingTests(unittest.TestCase):
    def test_report_counts_preflight_deferred_pairs_separately_from_review_queue(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            evidence = root / "citation_evidence.jsonl"
            evidence.write_text("", encoding="utf-8")
            retrieval = root / "05_citing_candidates.json"
            retrieval.write_text(json.dumps([{
                "target_work_id": "W1", "target_title": "Target",
                "candidates": [{"citing_work_id": f"W{i}"} for i in range(1, 4)],
                "fulltext_handoff": [{"citing_work_id": "W1"}],
                "preflight_deferred_handoff": [{"citing_work_id": key} for key in ("W2", "W3", "W3")],
            }]), encoding="utf-8")
            coverage = build(evidence, root / "out", retrieval_input=retrieval)
            report = (root / "out/report.html").read_text(encoding="utf-8")

        self.assertEqual(coverage["explicit_queue_size"], 1)
        self.assertEqual(coverage["preflight_deferred"], {"count": 2, "denominator": 3})
        self.assertIn("预检暂缓 / 主队列与暂缓合计", report)

    def test_suspected_versions_are_flagged_without_merging_paper_records(self):
        rows = [
            {**record("W-preprint"), "citation_relation": {
                "needs_version_check": True, "possible_other_versions": ["W-published"]}},
            {**record("W-published"), "citation_relation": {
                "needs_version_check": True, "possible_other_versions": ["W-preprint"]}},
        ]
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source = root / "citation_evidence.jsonl"
            source.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")
            build(source, root / "out")
            report = (root / "out/report.html").read_text(encoding="utf-8")
            ledger = json.loads((root / "out/evidence.json").read_text(encoding="utf-8"))["papers"]
        self.assertEqual(len(ledger), 2)
        self.assertIn("W-published", report)
        self.assertIn("W-preprint", report)
        self.assertIn("未自动合并", report)

    def test_module3_classifications_are_counted_per_passage_without_completing_a_pending_pair(self):
        accepted = {
            "evidence_key": "a", "marker": "[4]", "locator": {"page": 2},
            "excerpt": "We use [4].", "attribution_status": "supported", "labels": ["method_adoption"],
            "classification": {"status": "accepted", "quote": "We use [4]. It is efficient.", "needs_followup": False},
        }
        pending = {
            "evidence_key": "b", "marker": "[4,5]", "locator": {"page": 3},
            "excerpt": "Earlier work [4,5].", "attribution_status": "grouped_attribution_ambiguous",
            "labels": [], "classification": {"status": "needs_review", "proposed_labels": ["extension"]},
        }
        rows = [
            record("W1", occurrences=[accepted]),
            record("W2", context="not_checked", occurrences=[accepted, pending]),
            record("W3", context="not_checked", occurrences=[pending]),
            record("W4", context="not_checked", occurrences=[{**accepted, "labels": ["background_mention"]}, pending]),
        ]
        for status in ("needs_review", "request_failed", "invalid_response"):
            rows.append(record(status, occurrences=[{**accepted, "classification": {"status": status}}]))
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source = root / "citation_evidence.jsonl"
            source.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")
            coverage = build(source, root / "report", with_dashboard=True)
            report = (root / "report/report.html").read_text(encoding="utf-8")
            ledger = {r["citing_work_id"]: r for r in json.loads(
                (root / "report/evidence.json").read_text(encoding="utf-8"))["papers"]}
        self.assertEqual(ledger["W1"]["outcome"], "positive")
        self.assertEqual(ledger["W2"]["citation_context"]["status"], "not_checked")
        self.assertEqual(ledger["W4"]["outcome"], "unknown")
        self.assertEqual(ledger["W4"]["unknown_reason"], "部分已核查")
        self.assertEqual(coverage["unknown_reasons"]["部分已核查"], 1)
        self.assertEqual(coverage["supported_pairs"], {"count": 3, "denominator": len(rows)})
        first, second = ledger["W2"]["occurrences"]
        self.assertEqual(first["excerpt"], "We use [4]. It is efficient.")
        self.assertEqual(first["confirmed_labels"], ["method_adoption"])
        self.assertEqual(second["confirmed_labels"], [])
        self.assertEqual(second["classification"], pending["classification"])
        self.assertIn("仍有引文待核查", report)
        self.assertEqual(coverage["body_context_located"]["count"], len(rows))
        self.assertEqual(coverage["confirmed_labels"]["method_adoption"], {"count": 2, "denominator": len(rows)})
        self.assertEqual(coverage["confirmed_labels"]["extension"]["count"], 0)
        self.assertEqual(coverage["usage_unknown"]["count"], len(rows) - 2)

    def test_upstream_version_merge_counts_once_and_keeps_distinct_passages(self):
        passage = {"evidence_key": "first", "excerpt": "We use it", "locator": "p. 2", "labels": ["method_adoption"]}
        preprint = {**record("https://openalex.org/W12", occurrences=[passage]), "target_work_id": "W1",
                    "author_overlap": ["Alex"]}
        article = {**preprint, "citing_work_id": "W11", "author_overlap": [], "occurrences": [
            passage, {**passage, "evidence_key": "second", "locator": "p. 5"},
        ]}
        group = {
            "target_work_id": "https://openalex.org/W1",
            "version_merges": [{"merged_work_id": "W12", "retained_work_id": "W11"}],
            "candidates": [{"citing_work_id": "W11"}],
            "fulltext_handoff": [{"citing_work_id": "W11"}],
        }
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source = root / "citation_evidence.jsonl"
            retrieval = root / "05_citing_candidates.json"
            decisions = root / "decisions.jsonl"
            retrieval.write_text(json.dumps([group]), encoding="utf-8")
            decisions.write_text(json.dumps({"target_work_id": "W1", "citing_work_id": "W12", "action": "read"}))
            source.write_text(json.dumps(preprint))
            first = build(source, root, retrieval_input=retrieval)
            self.assertEqual(first["entered_review_queue"]["count"], 1)
            rows = [article, preprint, {**preprint, "target_work_id": "W2"}]
            source.write_text("".join(json.dumps(row) + "\n" for row in rows))
            result = build(source, root, retrieval_input=retrieval, decision_input=decisions)
            self.assertEqual(result["outcomes"]["positive"], 2)
            merged, other = json.loads((root / "evidence.json").read_text(encoding="utf-8"))["papers"]
            self.assertEqual(merged["citing_work_id"], "W11")
            self.assertEqual(merged["merged_work_ids"], ["W12"])
            self.assertEqual(merged["author_overlap"], ["Alex"])
            self.assertEqual(merged["decision_trace"], [{"action": "read"}])
            self.assertEqual(len(merged["occurrences"]), 2)
            self.assertEqual(other["citing_work_id"], preprint["citing_work_id"])
            report = (root / "report.html").read_text(encoding="utf-8")
            self.assertIn("W12 → W11", report)
            self.assertIn("有 1 篇记录了作者重合", report)

    def test_dsh_run_previews_all_selected_works_then_accepts_only_matching_reviews(self):
        def write(path, data):
            path.write_text(json.dumps(data), encoding="utf-8")

        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            run = StagedRun(root / "example-run", root, write)
            run.result.mkdir(parents=True)
            write(run.result / "input.json", {
                "representative_limit": 3, "citation_limit": 1, "research_focus": "Dialogue systems",
                "min_citation_candidates": 0,
                "citation_screening": {"pool_limit": 30, "from_year": 2020, "work_types": ["article"]},
            })
            write(run.result / "01_identity.json", {"identity": {"openalex_id": "A1", "display_name": "A & B"}})
            works = [{"openalex_id": key, "title": f"Paper {key}", "abstract": "Dialogue"}
                     for key in ("W10", "W20", "W30")]
            write(run.result / "representative_candidates.json", {"works": works, "eligible_count": 3, "coverage": []})
            run.transition({"seed_honors": [], "honor_sources": [], "honor_page_limit": 1, "reviewed_sources": {},
                            "separate_impact_evidence": True}, "representative_choice")
            run.select([{"work_id": work["openalex_id"], "reason": "Dialogue"} for work in works])
            response = {"id": "https://openalex.org/W100", "display_name": "Dialogue study", "publication_year": 2022}
            with patch("fetch_citing_works.openalex_json", side_effect=[
                ({"meta": {"count": 1}, "results": [response]}, "https://example.org/1"),
                ({"meta": {"count": 0}, "results": []}, "https://example.org/2"),
                TimeoutError(),
            ]):
                run.search()
            self.assertEqual(run.finish("test partial retrieval"), "partial")
            output = root / "report"
            preview = build(None, output, dsh_run=run.directory, with_dashboard=True)
            self.assertEqual(preview["dsh"]["retrieval_status"], "partial")
            self.assertIn("未设引用候选数门槛", preview["selection"]["summary"])
            self.assertEqual(preview["dsh"]["works"]["W10"]["model_selection_reason"], "Dialogue")
            self.assertEqual(preview["dsh"]["works"]["W10"]["handoff_count"], 1)
            self.assertEqual(preview["dsh"]["works"]["W20"]["unique_count"], 0)
            self.assertEqual(preview["dsh"]["works"]["W30"]["error"], "TimeoutError")
            self.assertEqual(preview["entered_review_queue"]["denominator"], 1)
            self.assertEqual(preview["handoff_by_work"], {
                "W10": {"size": 1, "returned": 0, "pending": ["W100"], "outside": []},
                "W20": {"size": 0, "returned": 0, "pending": [], "outside": []},
            })
            self.assertEqual(preview["provenance"]["formal_pair_count"], 0)
            self.assertEqual((output / "ledger.jsonl").read_text(), "")
            offline = root / "offline"
            pipeline = Path(__file__).resolve().parents[1] / "handoff/module3/pipeline.py"
            subprocess.run([sys.executable, "-X", "utf8", "-B", str(pipeline), "--dsh-run",
                            str(run.directory), "--output-dir", str(offline)], check=True, stdout=subprocess.PIPE)
            evidence = json.loads((offline / "module3/citation_evidence.jsonl").read_text(encoding="utf-8"))
            self.assertEqual(evidence["run_id"], run.run_id)
            self.assertEqual(evidence["fulltext"]["status"], "unavailable")
            coverage = json.loads((offline / "report/coverage.json").read_text(encoding="utf-8"))
            self.assertEqual(coverage["outcomes"], {"positive": 0, "filtered": 0, "unknown": 1})
            self.assertTrue((offline / "report/dashboard/index.html").is_file())
            report = (output / "report.html").read_text(encoding="utf-8")
            for text in ("检索预览", "A &amp; B", "候选池上限 30", "2020 至 不限", "引用检索失败",
                         "去重后 0 篇", "dashboard/index.html?target=W20"):
                self.assertIn(text, report)

            source = root / "reviews.jsonl"
            review = {**record("W100"), "target_work_id": "W10", "run_id": run.run_id}
            write(source, review)
            final = build(source, output, dsh_run=run.directory, with_dashboard=True)
            self.assertEqual(final["entered_review_queue"]["count"], 1)
            self.assertEqual(final["handoff_by_work"]["W10"]["pending"], [])
            self.assertNotIn("检索预览", (output / "report.html").read_text(encoding="utf-8"))
            write(source, {**review, "fulltext": {"status": "unavailable"}, "citation_context": {"status": "not_checked"}})
            replayed = build(source, output, dsh_run=run.directory, with_dashboard=True, replay=True)
            self.assertEqual(replayed["preflight_deferred"], {"count": 1, "denominator": 1})
            self.assertEqual(replayed["handoff_by_work"]["W10"]["deferred"], {"W100": "全文不可得"})
            self.assertEqual(replayed["explicit_queue_size"], 0)
            self.assertIn("全文不可得", (output / "report.html").read_text(encoding="utf-8"))
            self.assertEqual(len(json.loads((run.result / "05_citing_candidates.json").read_text(encoding="utf-8"))[0]["fulltext_handoff"]), 1)
            write(source, review)
            trace = root / "decisions.jsonl"
            write(trace, {"target_work_id": "W10", "citing_work_id": "W100", "run_id": "other"})
            with self.assertRaisesRegex(ValueError, "example-run"):
                build(source, output, dsh_run=run.directory, decision_input=trace)
            for conflict in ({"target_work_id": "W99"}, {"run_id": "other"}, {"source_kind": "pilot"},
                             {"decision_trace": [{"run_id": "other"}]}):
                write(source, {**review, **conflict})
                with self.assertRaisesRegex(ValueError, "example-run"):
                    build(source, output, dsh_run=run.directory)

    def test_representative_precheck_counts_failed_queries_separately_from_low_counts(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            result = root / "result"
            result.mkdir()
            inputs = {
                "input.json": {"min_citation_candidates": 2, "citation_limit": 2,
                               "citation_screening": {"pool_limit": 10}},
                "01_identity.json": {"identity": {"display_name": "Example"}},
                "04_selected_works.json": {
                    "eligible_count": 4, "requested_limit": 1,
                    "works": [{"openalex_id": "W1", "title": "Example paper", "selection_score": 0.62,
                               "selection_reasons": ["topic_overlap=0.700", "corresponding_author=true"]}],
                    "candidate_coverage": [{"work_id": f"W{i}", "count": count, "eligible": count == 2}
                                           for i, count in enumerate((2, 2, 0, None), start=1)],
                },
                "05_citing_candidates.json": [{"target_work_id": "W1", "source": "OpenAlex", "retrieved_at": "2026",
                                               "matched_count": 3, "pool_count": 3, "unique_count": 2}],
            }
            for name, data in inputs.items():
                (result / name).write_text(json.dumps(data), encoding="utf-8")
            (root / "status.json").write_text('{"status":"complete"}', encoding="utf-8")
            output = root / "report"
            coverage = build(None, output, dsh_run=root, with_dashboard=True)
            selection = coverage["selection"]
            self.assertEqual(selection["precheck"], {"total": 4, "passed": 2, "below": 1, "failed": 1})
            self.assertEqual(selection["selected"], 1)
            self.assertIn("每篇至少返回 2 篇引用候选", selection["summary"])
            report = (output / "report.html").read_text(encoding="utf-8")
            self.assertIn(selection["summary"], report)
            self.assertIn("选篇参考分 0.62", report)
            self.assertIn("主题相关性 0.700、论文标有通讯作者", report)

    def test_multiple_occurrences_get_stable_ids_and_pair_level_counts(self):
        first = record("W1", occurrences=[
            {"evidence_key": "first", "locator": {"page": 2}, "excerpt": "Method adopted", "labels": ["method_adoption"]},
            {"evidence_key": "second", "location": "Section 3", "excerpt": "Also discussed as background", "attribution": None,
             "labels": ["method_adoption", "background_mention"]},
        ])
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source = root / "citation_evidence.jsonl"
            source.write_text(json.dumps(first) + "\n", encoding="utf-8")
            output = root / "out"
            coverage = build(source, output)
            ledger = [json.loads(line) for line in (output / "ledger.jsonl").read_text(encoding="utf-8").splitlines()]

            self.assertEqual(len(ledger[0]["occurrences"]), 2)
            report = (output / "report.html").read_text(encoding="utf-8")
            first_note, second_note = [item["without_passage"] for item in ledger[0]["occurrences"]]
            self.assertIn("其余证据仍支持方法采用、背景提及", first_note)
            self.assertIn("仍归为「正向影响」", second_note)
            self.assertIn("不足以确认背景提及", second_note)
            self.assertIn("仍支持方法采用", second_note)
            self.assertIn(second_note, report)
            self.assertIn("1 篇采用了原方法", report)
            self.assertIn("<dt>方法采用</dt><dd>1 / 1</dd>", report)
            self.assertNotIn("星图定位", report)
            ids = [item["evidence_id"] for item in ledger[0]["occurrences"]]
            self.assertEqual(ids, list(dict.fromkeys(ids)))
            self.assertEqual(coverage["confirmed_labels"]["method_adoption"], {"count": 1, "denominator": 1})
            self.assertEqual(coverage["confirmed_labels"]["background_mention"], {"count": 1, "denominator": 1})
            self.assertEqual(coverage["retrieval_candidates"]["denominator"], None)

    def test_coverage_and_report_share_confirmation_rules(self):
        occurrence = {
            "excerpt": "Extension described in the paper",
            "locator": {"page": 3},
            "attribution": {"status": "attributed"},
            "labels": ["extension", "unsupported_label"],
        }
        cases = {
            "verified": ({}, {}),
            "unparsed": ({"fulltext": {"status": "unreadable"}}, {}),
            "unmatched": ({"reference_match": {"status": "not_matched"}}, {}),
            "unreviewed": ({"citation_context": {"status": "citation_not_located"}}, {}),
            "grouped": ({"citation_context": {"status": "grouped_attribution_ambiguous"}}, {}),
            "ambiguous": ({}, {"attribution_status": "ambiguous"}),
            "not-attributable": ({}, {"attribution": {"status": "not_attributable"}}),
            "blank-excerpt": ({}, {"excerpt": " \t "}),
            "missing-locator": ({}, {"locator": None}),
            "blank-locator": ({}, {"locator": {"page": None, "section": " \t "}}),
            "pilot": ({"source_kind": "pilot"}, {}),
        }
        rows = [
            {
                **record(name, occurrences=[{**occurrence, **details}]),
                "reference_match": {"status": "found"},
                **statuses,
            }
            for name, (statuses, details) in cases.items()
        ]
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source = root / "citation_evidence.jsonl"
            source.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")
            output = root / "out"
            coverage = build(source, output)
            ledger = [json.loads(line) for line in (output / "ledger.jsonl").read_text(encoding="utf-8").splitlines()]
            report = (output / "report.html").read_text(encoding="utf-8")

        self.assertEqual(coverage["confirmed_labels"]["extension"], {"count": 1, "denominator": 7})
        self.assertNotIn("unsupported_label", coverage["confirmed_labels"])
        self.assertNotIn("unsupported_label", report)
        self.assertEqual(len(ledger), len(cases))
        self.assertEqual(coverage["usage_unknown"], {"count": len(cases) - 2, "denominator": len(cases) - 1})
        for row in ledger:
            with self.subTest(citing_work_id=row["citing_work_id"]):
                item, = row["occurrences"]
                self.assertEqual(item["labels"], occurrence["labels"])
                evidence_header = f"<strong>{item['evidence_id']}</strong>"
                self.assertIn(evidence_header, report)
                entry = report.split(evidence_header, 1)[1].split("</li>", 1)[0]
                if row["citing_work_id"] in ("verified", "pilot"):
                    self.assertIn("<span>extension</span>", entry)
                elif row["citing_work_id"] == "ambiguous":
                    self.assertIn("<span>成组歧义，未确认目标论文贡献</span>", entry)
                else:
                    self.assertIn("<span>用途未确认</span>", entry)

    def test_unknown_and_grouped_attribution_keep_distinct_status_counts(self):
        rows = [
            record("W-unlocated", fulltext="parsed", context="citation_not_located"),
            record("W-ambiguous", context="grouped_attribution_ambiguous", occurrences=[
                {"evidence_key": "grouped", "marker": "[12-15]", "excerpt": "These methods [12-15] are effective.",
                 "locator": {"page": 2}, "attribution_status": "grouped_attribution_ambiguous", "labels": [],
                 "classification": {"status": "needs_review", "group_labels": ["positive_evaluation"],
                                    "model_reason": "同时肯定四项工作。"}},
            ]),
            record("W-background", occurrences=[
                {"evidence_key": "background", "excerpt": "background", "locator": {"page": 3}, "labels": ["background_mention"]},
            ]),
            record("W-mixed", occurrences=[
                {"evidence_key": "grouped-mixed", "marker": "[12, 15]", "excerpt": "These methods [12, 15] are effective.",
                 "locator": {"page": 2}, "attribution_status": "grouped_attribution_ambiguous", "labels": []},
                {"evidence_key": "individual", "marker": "[12]", "excerpt": "We adopt [12].",
                 "locator": {"page": 4}, "attribution_status": "supported", "labels": ["method_adoption"],
                 "classification": {"status": "accepted", "needs_followup": False}},
            ]),
        ]
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source = root / "citation_evidence.jsonl"
            source.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")
            coverage = build(source, root / "out")

            self.assertEqual(coverage["body_context_located"], {"count": 3, "denominator": 4})
            self.assertEqual(coverage["grouped_attribution_ambiguous"], {"count": 2, "denominator": 4})
            self.assertEqual(coverage["grouped_only"], {"count": 1, "denominator": 4})
            self.assertEqual(coverage["grouped_with_individual"], {"count": 1, "denominator": 4})
            self.assertEqual(coverage["usage_unknown"], {"count": 2, "denominator": 4})
            self.assertEqual(coverage["unknown_reasons"], {"正文引用未定位": 1, "仅合引，归因不明": 1})
            self.assertEqual(coverage["confirmed_labels"]["positive_evaluation"]["count"], 0)
            report = (root / "out/report.html").read_text(encoding="utf-8")
            self.assertIn("共同归因 · 明确正面评价（仅限整组）", report)
            self.assertIn("同时肯定四项工作。", report)

    def test_pilot_is_rendered_but_excluded_from_formal_coverage(self):
        pilot_path = Path(__file__).parents[1] / "handoff" / "pilot" / "citation_context_pilot.json"
        with tempfile.TemporaryDirectory() as temp:
            output = Path(temp) / "out"
            coverage = build(pilot_path, output, include_pdfs=True,
                             pilot_retrieval_input=pilot_path.with_name("openalex_retrieval.json"))
            report = (output / "report.html").read_text(encoding="utf-8")
            ledger_row = json.loads((output / "ledger.jsonl").read_text(encoding="utf-8"))
            evidence = json.loads((output / "evidence.json").read_text(encoding="utf-8"))
            self.assertEqual(evidence, {"run_id": None, "papers": [ledger_row], "ecosystem": []})
            self.assertIn('href="evidence.json"', report)

            self.assertEqual(coverage["pilot_records_excluded"], 1)
            self.assertEqual(coverage["pilot_retrieval"]["unique_count"], 33)
            self.assertIsNone(coverage["retrieval_candidates"]["count"])
            self.assertIn("命中 34 条 · 去重后 33 篇", report)
            self.assertEqual(coverage["fulltext_attempted"]["count"], 0)
            self.assertEqual(ledger_row["source_kind"], "pilot")
            pilot = json.loads(pilot_path.read_text(encoding="utf-8"))
            audit = ledger_row["pdf_audit"]
            self.assertFalse(audit["needs_review"])
            self.assertEqual(audit["reference"]["page"], 13)
            self.assertEqual(ledger_row["occurrences"][0]["pdf_check"]["page"], 2)
            self.assertEqual(ledger_row["outcome"], "unknown")
            self.assertEqual(coverage["pdf_excerpt_matches"], {"count": 0, "denominator": 0})
            pdf = f'sources/{pilot["fulltext"]["sha256"]}.pdf'
            self.assertEqual((output / pdf).read_bytes(), (pilot_path.parent / pilot["fulltext"]["local_file"]).read_bytes())
            self.assertIn(f'href="{pdf}#page=2"', report)
            self.assertIn(f'href="{pdf}#page=13"', report)
            self.assertIn("<mark>[19], [20]</mark>", report)
            self.assertIn('href="#paper-0-0-decision_trace"', report)
            self.assertIn('id="paper-0-0-decision_trace"', report)
            self.assertEqual(ledger_row["pilot_id"], pilot["pilot_id"])
            self.assertEqual(ledger_row["decision_trace"], pilot["decision_trace"])
            self.assertEqual(len(ledger_row["decision_trace"]), 2)
            self.assertEqual(ledger_row["occurrences"][0]["evidence_id"], "E-2F2A7F6DC590")
            self.assertIn("仍归为「用途未知」", ledger_row["occurrences"][0]["without_passage"])
            decisions = [json.loads(line) for line in (output / "decision_trace.jsonl").read_text(encoding="utf-8").splitlines()]
            self.assertEqual(decisions, [
                {**step, "target_work_id": pilot["target_work_id"],
                 "citing_work_id": pilot["citing_work_id"], "source_kind": "pilot"}
                for step in pilot["decision_trace"]
            ])
            self.assertEqual(ledger_row["author_overlap"], ["Lu Chen"])
            self.assertEqual(ledger_row["citing_authors"], [])
            self.assertEqual(ledger_row["retrieval_authors"][:2], ["Lu Chen", "Zhi Chen"])
            self.assertIn("引用作者（检索记录）：Lu Chen、Zhi Chen", report)
            self.assertEqual(ledger_row["reference_match"]["citation_marker"], "[20]")
            self.assertEqual(ledger_row["reference_match"]["page"], 13)
            self.assertIn("不计入正式覆盖统计", report)
            self.assertIn(ledger_row["occurrences"][0]["evidence_id"], report)
            self.assertEqual(coverage["ecosystem_impact"], {
                "input_provided": False,
                "record_count": 0,
                "representative_work_count": 0,
                "excluded_count": 0,
            })
            self.assertEqual((output / "ecosystem_evidence.jsonl").read_text(encoding="utf-8"), "")
            self.assertNotIn("论文之外的影响证据", report)

    def test_pdf_ligatures_match_module3_and_original_quotes(self):
        with patch("handoff.module4.pdf_evidence.pdf_pages", return_value=[(1, "eﬃ-\ncient model")]):
            pages = normalized_pages(b"pdf")
        for quote in ("efficient model", "eﬃ-cient model"):
            self.assertEqual(check_excerpt(pages, 1, quote)["status"], "matched")
        self.assertEqual(check_excerpt(pages, 1, "effective model")["status"], "not_found")

    def test_pdf_line_breaks_match_module3_and_legacy_quotes(self):
        pdf = Path(__file__).parents[1] / "handoff/pilot/agentgraph_arxiv_1905.11259v1.pdf"
        pages = normalized_pages(pdf.read_bytes())
        for page, excerpt in [
            (2, "our previous work [19], [20]."),
            (2, "our pre- vious work [19], [20]."),
            (3, "and actorcritic approaches [9]."),
            (3, "and actor-critic approaches [9]."),
        ]:
            with self.subTest(excerpt=excerpt):
                self.assertEqual(check_excerpt(pages, page, excerpt)["status"], "matched")
        wrong_page = check_excerpt(pages, 13, "our previous work [19], [20].")
        self.assertEqual(wrong_page["status"], "not_found")
        self.assertEqual(wrong_page["matching_pages"], [2])
        self.assertEqual(check_excerpt(pages, 2, "from fourfold: 1)")["status"], "not_found")

    def test_pdf_audit_rejects_bad_quotes_individually_and_wrong_references_for_the_pair(self):
        valid = {"excerpt": "…We use [8].…", "locator": {"page": 2}, "labels": ["method_adoption"]}
        review = record("W1", occurrences=[
            valid,
            {**valid, "locator": {"page": 1}, "labels": ["positive_evaluation"]},
            {**valid, "locator": {"page": 0}, "labels": ["extension"]},
            {**valid, "excerpt": "We also reuse the dataset.", "labels": ["resource_reuse"]},
            {**valid, "locator": {"section": "Methods"}},
        ])
        review["fulltext"]["local_file"] = "paper.pdf"
        review["reference_match"].update(locator={"page": "3"}, excerpt="[8] Original.")
        wrong_ref = {**review, "citing_work_id": "W2", "reference_match": {
            "status": "matched", "page": 3, "excerpt": "[8] Different paper."
        }}
        wrong_file = {**review, "citing_work_id": "W3", "fulltext": {**review["fulltext"], "sha256": "0" * 64}}
        missing = {**review, "citing_work_id": "W4", "fulltext": {**review["fulltext"], "local_file": "missing.pdf"}}
        pages = [(1, "Introduction"), (2, "We\nuse [8]."), (3, "[8] Original.")]
        with tempfile.TemporaryDirectory() as temp, patch("handoff.module4.pdf_evidence.pdf_pages", return_value=pages):
            root = Path(temp)
            (root / "paper.pdf").write_bytes(b"test PDF")
            source = root / "evidence.jsonl"
            source.write_text("".join(json.dumps(row) + "\n" for row in (review, wrong_ref, wrong_file, missing)), encoding="utf-8")
            coverage = build(source, root / "out")
            ledger = [json.loads(line) for line in (root / "out/ledger.jsonl").read_text(encoding="utf-8").splitlines()]
            report = (root / "out/report.html").read_text(encoding="utf-8")
            self.assertFalse((root / "out/sources").exists())
        self.assertEqual([item["pdf_check"]["status"] for item in ledger[0]["occurrences"]],
                         ["matched", "not_found", "invalid_page", "not_found", "text_only"])
        self.assertTrue(all(row["pdf_audit"]["needs_review"] for row in ledger))
        self.assertEqual(ledger[0]["occurrences"][1]["labels"], ["positive_evaluation"])
        self.assertEqual(ledger[0]["occurrences"][1]["confirmed_labels"], [])
        self.assertEqual(ledger[0]["occurrences"][1]["pdf_check"]["matching_pages"], [2])
        self.assertEqual(ledger[0]["occurrences"][4]["pdf_check"]["matching_pages"], [2])
        self.assertIn("第 1 页未匹配到短引 · 相同文字见第 2 页", report)
        self.assertNotIn("明确正面评价", ledger[0]["occurrences"][0]["without_passage"])
        self.assertEqual(ledger[1]["pdf_audit"]["reference"]["status"], "not_found")
        self.assertEqual(ledger[2]["pdf_audit"]["status"], "hash_mismatch")
        self.assertEqual(ledger[3]["pdf_audit"]["status"], "missing")
        self.assertEqual(coverage["outcomes"], {"positive": 1, "filtered": 0, "unknown": 3})
        self.assertEqual(coverage["confirmed_labels"]["method_adoption"]["count"], 1)
        self.assertEqual(coverage["confirmed_labels"]["positive_evaluation"]["count"], 0)
        self.assertEqual(coverage["pdf_excerpt_matches"], {"count": 2, "denominator": 20})
        self.assertIn("第 1 页未匹配到短引", report)
        self.assertIn("PDF 与记录的 SHA-256 不符", report)

    def test_report_records_formal_scope_and_dsh_queue_source(self):
        row = record("W1")
        row["fulltext"]["checked_at"] = "2026-12-11"
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source = root / "citation_evidence.jsonl"
            source.write_text(json.dumps(row) + "\n", encoding="utf-8")
            retrieval = root / "05_citing_candidates.json"
            retrieval.write_text(json.dumps([{
                "target_work_id": "W-target",
                "candidates": [{"citing_work_id": "W1"}],
                "fulltext_handoff": [{"citing_work_id": "W1"}],
            }]), encoding="utf-8")
            selected = root / "04_selected_works.json"
            selected.write_text(json.dumps({"works": [{
                "openalex_id": "W-target",
                "selection_reasons": ["career_coverage=mid-career"],
                "model_selection_reason": "Representative method paper",
            }]}), encoding="utf-8")

            coverage = build(source, root / "out", retrieval_input=retrieval, selected_input=selected)
            report = (root / "out" / "report.html").read_text(encoding="utf-8")

        self.assertEqual(coverage["provenance"], {
            "evidence_input": "citation_evidence.jsonl",
            "retrieval_input": "05_citing_candidates.json",
            "selected_works_input": "04_selected_works.json",
            "formal_filter": "source_kind != pilot",
            "formal_pair_count": 1,
            "representative_work_ids": ["W-target"],
            "fulltext_checked_at": ["2026-12-11"],
        })
        self.assertIn("全文检查时间：2026-12-11", report)
        self.assertIn("筛选规则：source_kind != pilot", report)
        self.assertIn("代表作选篇理由：career_coverage=mid-career", report)
        self.assertIn("模型选择理由：Representative method paper", report)

    def test_decision_join_preserves_inline_steps_corrections_and_pair_identity(self):
        inline = {"trigger": "Grouped citation", "action": "Read methods", "result": "Located passage"}
        extra = {"trigger": "Ambiguous passage", "action": "Read supplement",
                 "reason": "Resolve attribution", "result": "Still ambiguous"}
        corrections = [{"field": "labels", "before": ["extension"], "after": [], "reason": "Grouped attribution"}]
        first = {**record("https://openalex.org/W201"), "target_work_id": "https://openalex.org/W100",
                 "decision_trace": [inline], "manual_corrections": corrections}
        second = {**record("W201"), "target_work_id": "W101"}
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source = root / "evidence.jsonl"
            source.write_text("".join(json.dumps(row) + "\n" for row in [first, second]), encoding="utf-8")
            decisions = root / "decisions.jsonl"
            decisions.write_text(json.dumps({**extra, "target_work_id": "W100", "citing_work_id": "W201",
                                              "source_kind": "formal"}) + "\n", encoding="utf-8")
            build(source, root / "out", decision_input=decisions)
            ledger = [json.loads(line) for line in (root / "out" / "ledger.jsonl").read_text(encoding="utf-8").splitlines()]
            emitted = [json.loads(line) for line in (root / "out" / "decision_trace.jsonl").read_text(encoding="utf-8").splitlines()]
        self.assertEqual(ledger[0]["decision_trace"], [inline, extra])
        self.assertEqual(ledger[0]["manual_corrections"], corrections)
        self.assertEqual(ledger[1]["decision_trace"], [])
        self.assertNotIn("manual_corrections", ledger[1])
        self.assertEqual(emitted, [{**step, "target_work_id": first["target_work_id"],
                                   "citing_work_id": first["citing_work_id"], "source_kind": "formal"}
                                  for step in [inline, extra]])

    def test_orphan_and_formal_pilot_conflicts_are_rejected(self):
        formal = {**record("W201"), "target_work_id": "W100"}
        pilot = {**formal, "target_work_id": "https://openalex.org/W100", "source_kind": "pilot"}
        cases = [
            ([formal], {"target_work_id": "W100", "citing_work_id": "W999"}, "Orphan"),
            ([formal], {"target_work_id": "W100", "citing_work_id": "W201", "source_kind": "pilot"}, "Conflicting"),
            ([pilot], {"target_work_id": "W100", "citing_work_id": "W201", "source_kind": "formal"}, "Conflicting"),
            ([formal, pilot], None, "Conflicting"),
        ]
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            for index, (rows, decision, message) in enumerate(cases):
                with self.subTest(index=index):
                    source = root / "evidence.jsonl"
                    source.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")
                    decisions = root / "decisions.jsonl"
                    decisions.write_text(json.dumps(decision) + "\n", encoding="utf-8")
                    output = root / str(index)
                    with self.assertRaisesRegex(ValueError, message):
                        build(source, output, decision_input=decisions if decision else None)
                    self.assertFalse(output.exists())

    def test_course_outcomes_are_distinct_and_link_to_the_matching_evidence(self):
        labels = [
            ["method_adoption", "positive_evaluation"], ["extension"], ["resource_reuse"],
            ["limitation_criticism"], ["background_mention"],
        ]
        rows = [
            record(f"W{index}", occurrences=[{"excerpt": f"Sample {index}", "locator": {"page": index},
                                              "labels": values}])
            for index, values in enumerate(labels, 1)
        ]
        rows.append(record("W6", fulltext="unavailable", context="not_checked"))
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source = root / "evidence.jsonl"
            source.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")
            output = root / "out"
            coverage = build(source, output, with_dashboard=True)
            report = (output / "report.html").read_text(encoding="utf-8")
            ledger = [json.loads(line) for line in (output / "ledger.jsonl").read_text(encoding="utf-8").splitlines()]
            self.assertTrue((output / "dashboard/data/dashboard-data.js").is_file())
            self.assertIn("../report.html", (output / "dashboard/index.html").read_text(encoding="utf-8"))
        self.assertEqual(coverage["outcomes"], {"positive": 3, "filtered": 2, "unknown": 1})
        self.assertEqual([row["outcome"] for row in ledger], ["positive"] * 3 + ["filtered"] * 2 + ["unknown"])
        self.assertIn("已登记正文位置 5 篇", report)
        self.assertIn("本次计入正向影响的 3 篇论文中", report)
        self.assertIn("1 篇复用了数据或资源", report)
        self.assertIn("1 篇给出了明确正面评价", report)
        self.assertIn("数据或资源复用（未确认方法采用或扩展）", report)
        self.assertIn("缺少全文", report)
        self.assertIn("改列为「用途未知」。其余材料不足以确认方法采用、明确正面评价。", report)
        self.assertEqual(report.count("<h2>Target work</h2>"), 1)
        for row in ledger[:5]:
            item, = row["occurrences"]
            evidence_id = item["evidence_id"]
            self.assertEqual(report.count(f'href="#{evidence_id}"'), len(item["confirmed_labels"]))
            self.assertEqual(report.count(f'id="{evidence_id}"'), 1)
            self.assertIn(f'href="dashboard/index.html?evidence={evidence_id}"', report)

    def test_canonical_pool_queue_intersection_and_raw_retrieval_totals(self):
        occurrence = {"evidence_key": "one", "excerpt": "Method adopted", "locator": {"page": 2},
                      "labels": ["method_adoption"]}
        first = {**record("W201", occurrences=[occurrence]), "target_work_id": "W100"}
        rows = [first, {**first, "target_work_id": "https://openalex.org/W100",
                        "citing_work_id": "https://openalex.org/W201"},
                {**record("W202"), "target_work_id": "W100"},
                {**record("W203"), "target_work_id": "W100", "source_kind": "pilot"}]
        group = {
            "target_work_id": "https://openalex.org/W100", "matched_count": 100, "pool_count": 8,
            "candidates": [{"citing_work_id": "https://openalex.org/W201"}],
            "outside_budget": [{"citing_work_id": "W201"}, {"citing_work_id": "W202"}],
            "important_scholar_citations": [{"citing_work_id": "W203"}],
            "fulltext_handoff": [{"citing_work_id": "W201"}, {"citing_work_id": "https://openalex.org/W201"},
                                 {"citing_work_id": "W203"}],
        }
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source = root / "evidence.jsonl"
            source.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")
            retrieval = root / "05_citing_candidates.json"
            retrieval.write_text(json.dumps([group]), encoding="utf-8")
            coverage = build(source, root / "out", retrieval_input=retrieval, with_dashboard=True)
            report = (root / "out/report.html").read_text(encoding="utf-8")
        self.assertEqual(coverage["retrieval_candidates"]["count"], 3)
        self.assertEqual(coverage["handoff_by_work"]["W100"], {
            "size": 2, "returned": 1, "pending": ["W203"], "outside": ["W202"],
        })
        self.assertIn("已回传 1 / 2 篇 · 待回传 1 篇 · 队列外记录 1 篇", report)
        self.assertIn("target=W100&amp;citing=W203&amp;source=formal", report)
        self.assertIn("target=W100&amp;citing=W203&amp;source=pilot", report)
        self.assertIn("target=W100&amp;citing=W202&amp;source=formal", report)
        self.assertEqual(coverage["entered_review_queue"], {"count": 1, "denominator": 2, "source": "05_citing_candidates.json"})
        self.assertEqual(coverage["explicit_queue_size"], 2)
        self.assertEqual(coverage["outside_queue_count"], 1)
        self.assertEqual(coverage["retrieval_totals"], {"matched_count": 100, "pool_count": 8,
                                                       "selected_count": 1, "important_scholar_count": 1})
        self.assertEqual(coverage["fulltext_attempted"], {"count": 2, "denominator": 2})
        self.assertEqual(coverage["confirmed_labels"]["method_adoption"], {"count": 1, "denominator": 2})
        self.assertEqual(coverage["provenance"]["formal_pair_count"], 2)
        self.assertEqual(coverage["outcomes"], {"positive": 1, "filtered": 0, "unknown": 1})

    def test_missing_and_explicit_empty_queues_and_totals_stay_distinct(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source = root / "evidence.jsonl"
            source.write_text(json.dumps(record("W1")) + "\n", encoding="utf-8")
            retrieval = root / "05_citing_candidates.json"
            for explicit in (False, True):
                with self.subTest(explicit=explicit):
                    group = {"target_work_id": "W-target", "candidates": [{"citing_work_id": "W1"}]}
                    if explicit:
                        group.update(fulltext_handoff=[], important_scholar_citations=[])
                    retrieval.write_text(json.dumps([group]), encoding="utf-8")
                    coverage = build(source, root / "out", retrieval_input=retrieval)
                    self.assertEqual(coverage["entered_review_queue"]["denominator"], 0 if explicit else None)
                    self.assertEqual(coverage["entered_review_queue"]["count"], 0 if explicit else 1)
                    self.assertEqual(coverage["explicit_queue_size"], 0 if explicit else None)
                    self.assertEqual(coverage["outside_queue_count"], 1 if explicit else None)
                    self.assertEqual(coverage["handoff_by_work"], {
                        "W-target": {"size": 0, "returned": 0, "pending": [], "outside": ["W1"]},
                    } if explicit else {})
                    self.assertEqual(coverage["retrieval_totals"], {
                        "matched_count": None, "pool_count": None, "selected_count": 1,
                        "important_scholar_count": 0 if explicit else None})
                    self.assertEqual(coverage["fulltext_attempted"]["denominator"], 1)

    def test_verified_honors_require_sources_and_actual_upstream_authors(self):
        author = {"id": "https://openalex.org/A1", "name": "Jane Author", "orcid": "https://orcid.org/0000-0001"}
        valid = {"name": "Jane Author", "honor": "Fellow", "source_url": "https://example.org/award",
                 "author": {"id": "A1"}, "award_year": 2020, "timing": "before_publication",
                 "source_excerpts": ["2020 Fellows", "Jane Author <University>"], "page_number": 7}
        name_only = {"name": "Jane Author", "honor": "Academician", "source_url": "https://example.org/academy"}
        invalid = [
            {**valid, "status": "unverified"}, {**valid, "source_url": "javascript:alert(1)"},
            {**valid, "source_url": "https://bad url"}, {**valid, "source_url": ""},
            {**valid, "honor": ""}, {**valid, "name": "Other Author", "author": {"id": "A2"}},
            {**valid, "author": {"id": "A1", "orcid": "0000-9999"}},
        ]
        group = {"target_work_id": "https://openalex.org/W100",
                 "candidates": [{"citing_work_id": "W201", "authors": [author], "honors": [valid, *invalid]}],
                 "important_scholar_citations": [{"citing_work_id": "https://openalex.org/W201",
                                                  "honors": [valid, name_only]},
                                                 {"citing_work_id": "W202", "authors": [author], "honors": [valid]},
                                                 {"citing_work_id": "W203", "honors": [valid]}]}
        rows = [{**record(citing), "target_work_id": "W100"} for citing in ("W201", "W202", "W203")]
        rows.append({**record("W204"), "target_work_id": "W100", "source_kind": "pilot"})
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source = root / "evidence.jsonl"
            source.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")
            retrieval = root / "05_citing_candidates.json"
            retrieval.write_text(json.dumps([group]), encoding="utf-8")
            build(source, root / "out", retrieval_input=retrieval)
            report = (root / "out/report.html").read_text(encoding="utf-8")
            self.assertEqual(report.count("2020 Fellows · Jane Author &lt;University&gt;"), 2)
            self.assertIn("来源第 7 页", report)
            ledger = [json.loads(line) for line in (root / "out" / "ledger.jsonl").read_text(encoding="utf-8").splitlines()]
        self.assertEqual(ledger[0]["verified_honors"], [valid, {**name_only, "award_year": None, "timing": None}])
        self.assertEqual(ledger[1]["verified_honors"], [valid])
        self.assertEqual(ledger[2]["verified_honors"], [])
        self.assertNotIn("verified_honors", ledger[3])
        self.assertEqual(ledger[0]["citing_authors"], [])

    def test_sibling_ecosystem_links_only_confirmed_passages_in_the_same_run(self):
        paper = {**record("W22", occurrences=[{
            "evidence_key": "method", "excerpt": "We extend [1].", "locator": {"page": 3},
            "labels": ["extension"], "attribution_status": "attributed",
        }]), "target_work_id": "W12", "run_id": "current"}
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source = root / "reviewed.jsonl"
            source.write_text(json.dumps(paper), encoding="utf-8")
            output = root / "report"
            build(source, output)
            ledger = json.loads((output / "ledger.jsonl").read_text(encoding="utf-8"))
            evidence_id = ledger["occurrences"][0]["evidence_id"]
            resource = {
                "target_work_id": "W12", "run_id": "current", "resource_type": "code",
                "external_user_or_project": "A", "resource_url": "https://example.org/a",
                "connection_basis": "Follow-up paper", "evidence_excerpt": "Training instructions",
                "checked_at": "2026-12-16", "allowed_conclusion": "Published code",
                "related_evidence_id": evidence_id,
            }
            records = [resource, {**resource, "run_id": "previous"}, {**resource, "target_work_id": "W13"},
                       {**resource, "related_evidence_id": "E-missing"}]
            (root / "ecosystem_evidence.jsonl").write_text(
                "".join(json.dumps(item) + "\n" for item in records), encoding="utf-8")
            impact = build(source, output)["ecosystem_impact"]
            self.assertEqual((impact["record_count"], impact["excluded_count"]), (1, 3))
            self.assertIn(f'href="#{evidence_id}">关联引文', (output / "report.html").read_text(encoding="utf-8"))
            override = root / "explicit.jsonl"
            override.write_text("", encoding="utf-8")
            self.assertEqual(build(source, output, ecosystem_input=override)["ecosystem_impact"]["record_count"], 0)

    def test_ecosystem_excludes_pilot_and_incomplete_claims_but_keeps_the_source_rows(self):
        documented = {
            "target_work_id": "W12", "resource_type": "dataset", "resource_url": "https://example.org/data",
            "external_user_or_project": "Example project", "connection_basis": "The dataset cites the paper.",
            "evidence_excerpt": "We evaluated on this dataset.", "checked_at": "2026-12-10",
            "allowed_conclusion": "Reused the dataset",
        }
        cases = [
            documented, {**documented, "target_work_id": "https://openalex.org/W12", "external_user_or_project": "B"},
            {**documented, "is_pilot": True, "allowed_conclusion": "Practice only"},
            {**documented, "resource_url": "javascript:alert(1)", "allowed_conclusion": "Bad link"},
            {**documented, "source_url": "invalid", "allowed_conclusion": "No evidence link"},
            {**documented, "evidence_excerpt": " ", "stars": 1200, "allowed_conclusion": "Unsupported adoption"},
        ]
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            ecosystem = root / "ecosystem.jsonl"
            ecosystem.write_text("".join(json.dumps(row) + "\n" for row in cases), encoding="utf-8")
            source = root / "reviews.jsonl"
            source.write_text("", encoding="utf-8")
            coverage = build(source, root / "out", ecosystem_input=ecosystem)
            output = (root / "out/ecosystem_evidence.jsonl").read_text(encoding="utf-8").splitlines()
            report = (root / "out/report.html").read_text(encoding="utf-8")
        self.assertEqual(coverage["ecosystem_impact"], {
            "input_provided": True, "record_count": 2, "representative_work_count": 1, "excluded_count": 4,
        })
        self.assertEqual(len(output), 6)
        self.assertEqual(report.count('href="https://openalex.org/W12" rel="noreferrer">代表作记录'), 2)
        self.assertIn('href="https://example.org/data" rel="noreferrer">证据来源', report)
        self.assertEqual(report.count("<h3>W12</h3>"), 1)
        self.assertIn("Reused the dataset", report)
        for row in map(json.loads, output):
            if row["exclusion_reason"]:
                self.assertIn(row["exclusion_reason"], report)
                self.assertNotIn(row["allowed_conclusion"], report)

    def test_ecosystem_records_are_stable_preserved_escaped_and_counted(self):
        records = [
            {
                "target_work_id": "W1",
                "target_title": "Target <one>",
                "resource_type": "code",
                "resource_url": 'https://example.org/repo?q=<script>&x="1"',
                "external_user_or_project": "Project <b>Alpha</b>",
                "connection_basis": "README links to the paper",
                "evidence_excerpt": "<script>alert(1)</script>",
                "checked_at": "2026-12-11",
                "allowed_conclusion": "Project reports reuse of the released code",
                "source_url": "https://example.org/docs?ref=paper&view=full",
                "stars": 1200,
            },
            {
                "target_work_id": "W1",
                "resource_type": "dataset",
                "resource_url": "https://example.org/data",
                "external_user_or_project": "Project Beta",
                "connection_basis": "Dataset metadata cites the paper",
                "evidence_excerpt": "The dataset record names the paper",
                "checked_at": "2026-12-10",
                "allowed_conclusion": "The dataset record cites the paper",
            },
            {
                "target_work_id": "W2",
                "resource_type": "model",
                "resource_url": "https://example.org/model",
                "external_user_or_project": "Project Gamma",
                "connection_basis": "Model card identifies the work",
                "evidence_excerpt": "Model card citation",
                "checked_at": "2026-12-09",
                "allowed_conclusion": "The model card cites the work",
            },
        ]
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            original = root / "ecosystem.jsonl"
            reversed_input = root / "ecosystem-reversed.jsonl"
            original.write_text("".join(json.dumps(row) + "\n" for row in records), encoding="utf-8")
            reversed_input.write_text("".join(json.dumps(row) + "\n" for row in reversed(records)), encoding="utf-8")
            citation_input = root / "citation.jsonl"
            citation_input.write_text(json.dumps(record("W-citing")) + "\n", encoding="utf-8")

            output_a = root / "out-a"
            output_b = root / "out-b"
            coverage = build(citation_input, output_a, ecosystem_input=original)
            build(citation_input, output_b, ecosystem_input=reversed_input)
            ecosystem_rows = [
                json.loads(line)
                for line in (output_a / "ecosystem_evidence.jsonl").read_text(encoding="utf-8").splitlines()
            ]
            reverse_rows = [
                json.loads(line)
                for line in (output_b / "ecosystem_evidence.jsonl").read_text(encoding="utf-8").splitlines()
            ]
            report = (output_a / "report.html").read_text(encoding="utf-8")

        self.assertEqual(coverage["ecosystem_impact"], {
            "input_provided": True,
            "record_count": 3,
            "representative_work_count": 2,
            "excluded_count": 0,
        })
        self.assertEqual(
            {row["resource_url"]: row["ecosystem_evidence_id"] for row in ecosystem_rows},
            {row["resource_url"]: row["ecosystem_evidence_id"] for row in reverse_rows},
        )
        self.assertEqual(ecosystem_rows[0]["stars"], 1200)
        self.assertIn("&lt;script&gt;", report)
        self.assertIn("&amp;", report)
        self.assertNotIn("<script>alert(1)</script>", report)
        self.assertTrue(all("allowed_conclusion" in row for row in ecosystem_rows))
        self.assertIn("Project reports reuse of the released code", report)
        self.assertIn("传播指标（仅供参考） · 星标 1200", report)
        self.assertNotIn("1200 stars", report)


if __name__ == "__main__":
    unittest.main()
