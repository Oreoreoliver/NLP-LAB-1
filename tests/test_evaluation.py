import json
import tempfile
import unittest
from hashlib import sha256
from pathlib import Path

from evaluation.evaluate import CONDITIONS, build, evaluate
from evaluation.prepare import compare, freeze
from evaluation.score_ablation import covers_marker
from handoff.module4.build_report import build as build_report


def prediction(*, status="reviewed", labels=None, usage_known=True, locator=True,
               tool_calls=0, input_tokens=None, output_tokens=None):
    return {
        "citation_context_status": status,
        "labels": labels or [],
        "usage_known": usage_known,
        "locator_verified": locator,
        "model_version": "model-x",
        "prompt_version": "prompt-1",
        "tool_calls": tool_calls,
        "input_tokens": input_tokens,
        "output_tokens": output_tokens,
    }


def case(case_id, *, gold_status="reviewed", gold_labels=None, gold_known=True,
         gold_locator=True, full=None):
    return {
        "case_id": case_id,
        "target_work_id": "W-target",
        "citing_work_id": f"W-{case_id}",
        "gold": {
            "citation_context_status": gold_status,
            "labels": gold_labels or [],
            "usage_known": gold_known,
            "locator_verified": gold_locator,
        },
        "predictions": {
            "full": full or prediction(labels=gold_labels, usage_known=gold_known, status=gold_status),
            "single_pass": prediction(labels=gold_labels, usage_known=gold_known, status=gold_status),
            "no_evidence_followup": prediction(labels=gold_labels, usage_known=gold_known, status=gold_status),
        },
    }


class EvaluationTests(unittest.TestCase):
    def test_flash_short_ids_bind_to_the_batch_and_keep_raw_reply(self):
        from evaluation.flash_experiment import predict, request, view

        task = dict(evidence_key="W1-W2-001", page=1, marker="[1, 2]", grouped=True,
                    excerpt="Models [1, 2].", context="Models [1, 2].")
        supplement = dict(task, evidence_key="W1-W2-NAME-001", named_mention=True,
                          grouped=False, marker="ABC", excerpt="We adopt ABC.")
        case = {"initial": {"tasks": [task]}, "supplement": [supplement]}
        self.assertEqual(view(case, "B")["tasks"], [task])
        self.assertEqual(view(case, "D")["tasks"], [task, supplement])
        prompt, material, ids = request(["W2"], {"W2": case}, "D")
        self.assertEqual(ids, {"E01": "W1-W2-001", "E02": "W1-W2-NAME-001"})
        self.assertEqual(material["followup"][0]["id"], "E02")
        self.assertNotIn("W1-W2", json.dumps(material))
        raw = json.dumps([{"id": "E01"}, {"id": "E02"}, {"id": "E99"}])
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            attempt = {"reason": {"kind": "completed"}, "calls": ["initial", "followup"], "raw": raw}
            (folder / "01.attempt-1.json").write_text(json.dumps(attempt), encoding="utf-8")
            result = predict(folder, 1, prompt, material, ids)
        self.assertEqual(result["raw"], raw)
        self.assertEqual([a["id"] for a in result["answers"]], ["W1-W2-001", "W1-W2-NAME-001", None])

    def test_module3_freeze_joins_passages_and_keeps_cases_without_text_blind(self):
        tasks = [{"evidence_key": str(page), "page": page, "marker": "[5]", "excerpt": "See [5].",
                  "context": f"Page {page}. See [5].", "labels": ["extension"]} for page in (2, 3)]
        pair = {"target_work_id": "W1", "target_title": "Original", "citing_work_id": "W2",
                "citing_title": "Follow-up", "reference_match": {"marker": "[5]"},
                "fulltext": {"status": "parsed", "url": "https://example.org/paper.pdf"},
                "occurrences": [{**task, "pdf_page": task["page"]} for task in tasks]}
        missing = {**pair, "citing_work_id": "W3", "reference_match": {}, "occurrences": [],
                   "fulltext": {"status": "unavailable"}}
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            ledger = root / "ledger.jsonl"
            ledger.write_text(json.dumps(pair) + "\n" + json.dumps(missing), encoding="utf-8")
            contexts = root / "contexts.jsonl"
            contexts.write_text(json.dumps(tasks[0]), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "模块三上下文"):
                freeze(ledger, root / "frozen", module3_contexts=contexts)
            contexts.write_text("\n".join(map(json.dumps, reversed(tasks))), encoding="utf-8")
            freeze(ledger, root / "frozen", module3_contexts=contexts)
            path = root / "frozen/model_runs/inputs.jsonl"
            raw = path.read_text(encoding="utf-8")
            first, second = [json.loads(json.loads(line)["initial_context"]) for line in raw.splitlines()]
            self.assertTrue(all("labels" not in item for item in first["passages"]))
            self.assertEqual([p["page"] for p in first["passages"]], [2, 3])
            self.assertEqual(second["passages"], [])
            self.assertEqual(second["fulltext_status"], "unavailable")

    def test_independent_runs_are_joined_by_case_and_checked_against_the_frozen_context(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            folder = root / "frozen"
            ledger = root / "ledger.jsonl"
            contexts = root / "contexts.jsonl"

            def write(path, rows):
                path.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")

            write(ledger, [{"target_work_id": "W1", "citing_work_id": citing, "fulltext": {"status": "unavailable"}}
                           for citing in ("W2", "W3")])
            inputs = [{"case_id": "W1-W2", "initial_context": "First\n<input>"},
                      {"case_id": "W1-W3", "initial_context": "Second input"}]
            write(contexts, [inputs[0], inputs[0]])
            with self.assertRaisesRegex(ValueError, "初始上下文"):
                freeze(ledger, folder, contexts=contexts)
            self.assertFalse(folder.exists())
            write(contexts, inputs)
            freeze(ledger, folder, contexts=contexts)
            self.assertNotIn("Second input", (folder / "cases.jsonl").read_text(encoding="utf-8"))
            unknown = {"citation_context_status": "not_checked", "usage_known": False, "locator_verified": None,
                       "labels": [], "evidence": []}
            for person in "AB":
                page = (folder / f"annotate_{person}.html").read_text(encoding="utf-8")
                self.assertNotIn("Second input", page)
                write(folder / f"annotations_{person}.jsonl", [
                    {"case_id": item["case_id"], **unknown} for item in inputs
                ])
            compare(folder)
            draft = (folder / "adjudication_draft.jsonl").read_text(encoding="utf-8")
            cases = [json.loads(line) for line in draft.splitlines()]
            for row in cases:
                row["adjudication"]["status"] = "confirmed"
            final = folder / "adjudicated.jsonl"
            write(final, cases)
            original = final.read_bytes()
            logs = folder / "model_runs"
            runs = {
                name: [{**item, "condition": name, "model_version": "fixture", "prompt_version": name,
                        "tool_calls": 0, "followup_calls": 0, "raw_output": json.dumps(unknown)} for item in inputs]
                for name in CONDITIONS
            }
            runs["full"][1].update(tool_calls=2, followup_calls=1, followup_sources=["https://example.org/source"],
                                   raw_output=json.dumps({"citation_context_status": "reviewed",
                                                          "usage_known": True, "labels": ["extension"]}))
            for name, records in runs.items():
                write(logs / f"{name}.jsonl", reversed(records))
            result = build(final, folder / "results")
            self.assertEqual(final.read_bytes(), original)
            self.assertEqual(result["input_audit"], {"verified_cases": 2, "followup_calls": 1})
            self.assertEqual(result["conditions"]["full"]["errors"][0]["case_id"], "W1-W3")
            self.assertEqual(result["paired_exact_match"]["no_evidence_followup"]["baseline_only"], ["W1-W3"])
            page = (folder / "results/evaluation.html").read_text(encoding="utf-8")
            self.assertIn('href="#review-1">W1-W3（补查 1 次）', page)
            self.assertEqual(result["evidence_review"]["W1-W2"]["initial_context"], "First\n<input>")
            self.assertIn("<pre>First\n&lt;input&gt;</pre>", page)
            self.assertEqual(result["evidence_review"]["W1-W3"]["followup_sources"], ["https://example.org/source"])
            self.assertIsNone(result["conditions"]["full"]["costs"]["input_tokens"]["total"])
            log = logs / "no_evidence_followup.jsonl"
            rows = runs["no_evidence_followup"]
            for change, error in [
                ({"initial_context": "First <input>"}, "初始上下文与冻结输入不一致"),
                ({"condition": "full"}, "条件与文件名不一致"),
                ({"tool_calls": 1, "followup_calls": 1}, "证据触发的补查"),
                ({"raw_output": "unparsed"}, "原始输出"),
            ]:
                write(log, [{**rows[0], **change}, rows[1]])
                with self.assertRaisesRegex(ValueError, f"W1-W2.*{error}"):
                    build(final, folder / "invalid")
            write(log, rows)
            single = logs / "single_pass.jsonl"
            write(single, [{**row, "tool_calls": 1} for row in runs["single_pass"]])
            with self.assertRaisesRegex(ValueError, "单轮阅读含工具调用"):
                build(final, folder / "invalid")
            self.assertFalse((folder / "invalid").exists())

    def test_freeze_blinds_annotations_and_requires_human_resolution_before_scoring(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            directory = root / "frozen"
            source = root / "ledger.jsonl"
            content = (Path(__file__).parents[1] / "handoff/pilot/agentgraph_arxiv_1905.11259v1.pdf").read_bytes()
            digest = sha256(content).hexdigest()
            pdf = Path("sources") / f"{digest}.pdf"
            (root / "sources").mkdir()
            (root / pdf).write_bytes(content)
            seen = {
                "target_work_id": "https://openalex.org/W1", "citing_work_id": "W2",
                "citing_title": "Title </script> & text",
                "fulltext": {"status": "parsed", "version": "v1"},
                "pdf_audit": {"bundled": True, "sha256": digest},
                "occurrences": [{"excerpt": "hidden", "labels": ["method_adoption"]}],
                "decision_trace": [{"result": "hidden"}], "outcome": "positive",
            }
            unavailable = {"target_work_id": "W1", "citing_work_id": "W3", "fulltext": {"status": "unavailable"}}
            pilot = {**seen, "source_kind": "pilot"}
            source.write_text("".join(json.dumps(r) + "\n" for r in [seen, unavailable, pilot]), encoding="utf-8")
            self.assertEqual(freeze(source, directory), 2)
            self.assertEqual((directory / pdf).read_bytes(), content)
            manifest = (directory / "cases.jsonl").read_text(encoding="utf-8")
            self.assertNotIn("hidden", manifest)
            self.assertNotIn("positive", manifest)
            blind = [json.loads(line) for line in manifest.splitlines()]
            self.assertEqual([row.pop("fulltext_status") for row in blind], ["parsed", "unavailable"])

            def form_data(name):
                page = (directory / name).read_text(encoding="utf-8")
                return json.loads(page.split('type="application/json">')[1].split("</script>")[0])

            for person in "AB":
                form = form_data(f"annotate_{person}.html")
                self.assertEqual(form["person"], person)
                self.assertEqual(form["cases"], blind)
            with self.assertRaises(FileExistsError):
                freeze(source, directory)
            with self.assertRaisesRegex(ValueError, "核查状态"):
                compare(directory)

            for person, label in (("A", "method_adoption"), ("B", "resource_reuse")):
                path = directory / f"annotations_{person}.jsonl"
                first, second = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
                first.update(citation_context_status="reviewed", usage_known=True, labels=[label],
                             locator_verified=True, evidence=[{"locator": "p. 2", "excerpt": "We use [3]."}])
                second.update(citation_context_status="not_checked", usage_known=False)
                order = [first, second] if person == "A" else [second, first]
                path.write_text("".join(json.dumps(r) + "\n" for r in order), encoding="utf-8")
            self.assertEqual(compare(directory), 1)
            drafts = (directory / "adjudication_draft.jsonl").read_text(encoding="utf-8").splitlines()
            pending, agreement = map(json.loads, drafts)
            self.assertEqual(form_data("adjudicate.html")["cases"], [pending, agreement])
            self.assertEqual(pending["disagreements"], ["labels"])
            self.assertIsNone(pending["gold"])
            self.assertEqual(agreement["gold"]["citation_context_status"], "not_checked")
            partial = directory / "adjudicated.jsonl"
            partial.write_text(drafts[0] + "\n", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "W1-W3"):
                build(partial, directory / "results")
            with self.assertRaisesRegex(ValueError, "尚未完成仲裁"):
                evaluate([pending])
            pending["gold"] = pending["annotations"]["B"]
            pending["adjudication"]["status"] = "confirmed"
            with self.assertRaisesRegex(ValueError, "仲裁理由"):
                evaluate([pending])
            pending["adjudication"]["reason"] = "Only the evaluation data was used."
            with self.assertRaisesRegex(ValueError, "缺少 full"):
                evaluate([pending])
            for key in pending["predictions"]:
                pending["predictions"][key] = prediction(labels=["resource_reuse"])
            self.assertEqual(evaluate([pending])["conditions"]["full"]["label_micro"]["f1"], 1.0)
            pending["predictions"]["single_pass"]["model_version"] = "other"
            with self.assertRaisesRegex(ValueError, "同一模型"):
                evaluate([pending])

    def test_review_distinguishes_evidence_only_disagreements_and_verified_unavailability(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            directory = root / "frozen"

            def write(path, records):
                path.write_text("".join(json.dumps(record) + "\n" for record in records), encoding="utf-8")

            ledger = root / "ledger.jsonl"
            write(ledger, [
                {"target_work_id": "W1", "citing_work_id": f"W{i}",
                 "fulltext": {"status": status, "url": "https://example.org/paper"}}
                for i, status in enumerate(("parsed", "parsed", "unavailable", "not_attempted"), start=2)
            ])
            freeze(ledger, directory)
            unknown = {"citation_context_status": "not_checked", "usage_known": False,
                       "labels": [], "evidence": [], "locator_verified": None}
            quote = {"excerpt": "Example <citation>", "locator": {"page": 2}}
            for person in "AB":
                label = "method_adoption" if person == "A" else "background_mention"
                write(directory / f"annotations_{person}.jsonl", [
                    {**unknown, "case_id": "W1-W2", "citation_context_status": "reviewed", "usage_known": True,
                     "labels": [label], "locator_verified": True, "evidence": [quote]},
                    {**unknown, "case_id": "W1-W3", "citation_context_status": "grouped_attribution_ambiguous",
                     "evidence": [{**quote, "excerpt": "Group " + person}]},
                    {**unknown, "case_id": "W1-W4"}, {**unknown, "case_id": "W1-W5"},
                ])
            self.assertEqual(compare(directory), 2)
            draft = directory / "adjudication_draft.jsonl"
            records = [json.loads(line) for line in draft.read_text(encoding="utf-8").splitlines()]
            for record in records:
                record["adjudication"] = {"status": "confirmed", "reason": "Checked <paper>"}
                record["gold"] = record["annotations"]["B"]
                for name in CONDITIONS:
                    record["predictions"][name] = {**record["gold"], "model_version": "test", "prompt_version": name}
            final = directory / "adjudicated.jsonl"
            write(final, records)
            result = build(final, directory / "results")
            self.assertEqual(result["annotation_audit"], {
                "verified_cases": 4, "judgment_disagreements": ["W1-W2"], "evidence_only": ["W1-W3"],
            })
            self.assertEqual(result["sample_scope"], {
                "located": ["W1-W2"], "ambiguous": ["W1-W3"], "background_or_limitation": ["W1-W2"],
                "unavailable": ["W1-W4"], "access_recorded": 4,
            })
            self.assertEqual(result["conditions"]["full"]["pdf_quotes"]["submitted"], 2)
            report = (directory / "results/evaluation.html").read_text(encoding="utf-8")
            self.assertIn("标注 A · 已核查 · 方法采用", report)
            self.assertIn("标注 B · 已核查 · 背景提及", report)
            self.assertIn("Checked &lt;paper&gt;", report)
            self.assertIn('href="#review-1">复核 W1-W3', report)
            records[0]["disagreements"] = []
            write(final, records)
            with self.assertRaisesRegex(ValueError, "W1-W2.*原始标注"):
                build(final, directory / "changed")
            self.assertFalse((directory / "changed").exists())

    def test_missing_locator_is_never_a_correct_prediction(self):
        missing = case("unavailable", gold_locator=None, full=prediction(locator=None))
        omitted = case("omitted", gold_locator=True, full=prediction(locator=None))
        result = evaluate([missing, omitted])["conditions"]
        self.assertEqual(result["full"]["locator_accuracy"], {"correct": 0, "total": 1})
        self.assertEqual(result["single_pass"]["locator_accuracy"], {"correct": 1, "total": 1})
        self.assertEqual(result["single_pass"]["errors"], [])

    def test_abstaining_on_known_usage_changes_coverage_even_when_f1_is_perfect(self):
        first = case("first", gold_labels=["method_adoption"])
        second = case("second", gold_labels=["resource_reuse"])
        second["predictions"]["single_pass"] = prediction(status="not_checked", usage_known=False, locator=None)
        metrics = evaluate([first, second])["conditions"]
        for condition in ("full", "single_pass"):
            self.assertEqual(metrics[condition]["label_micro"]["f1"], 1.0)
        self.assertEqual(metrics["full"]["end_to_end_label_micro"]["f1"], 1.0)
        self.assertEqual(metrics["single_pass"]["end_to_end_label_micro"]["f1"], 2 / 3)
        self.assertEqual(metrics["single_pass"]["known_coverage"], {"identified": 1, "total": 2})
        self.assertEqual(metrics["single_pass"]["exact_match"], {"correct": 1, "total": 2})
        self.assertEqual(metrics["full"]["exact_match"], {"correct": 2, "total": 2})

    def test_equal_totals_can_hide_different_errors_on_the_same_sample(self):
        rows = [case(name, gold_labels=["resource_reuse"]) for name in ("both", "full", "single", "neither")]
        for row in rows:
            if row["case_id"] in ("full", "neither"):
                row["predictions"]["single_pass"]["labels"] = ["method_adoption"]
            if row["case_id"] in ("single", "neither"):
                row["predictions"]["full"]["labels"] = ["extension"]
        rows.append({**case("excluded"), "source_kind": "pilot"})
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source = root / "adjudicated.jsonl"
            source.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")
            result = build(source, root / "out")
            page = (root / "out/evaluation.html").read_text(encoding="utf-8")
            markdown = (root / "out/evaluation.md").read_text(encoding="utf-8")
        self.assertEqual(result["paired_exact_match"]["single_pass"], {
            "full_only": ["full"], "baseline_only": ["single"],
            "both_correct": ["both"], "both_incorrect": ["neither"],
        })
        self.assertEqual(result["paired_exact_match"]["no_evidence_followup"]["baseline_only"], ["neither", "single"])
        self.assertIn("仅完整流程符合 1 / 4 例 `full`", markdown)
        self.assertIn('href="#review-2">single</a>', page)
        self.assertNotIn("excluded", page)

    def test_frozen_pdf_quotes_are_checked_independently_of_the_locator_flag(self):
        pilot_dir = Path(__file__).parents[1] / "handoff/pilot"
        pilot = json.loads((pilot_dir / "citation_context_pilot.json").read_text(encoding="utf-8"))
        content = (pilot_dir / pilot["fulltext"]["local_file"]).read_bytes()
        digest = sha256(content).hexdigest()
        quote = {"excerpt": pilot["citation_context"]["excerpt"], "locator": {"page": 2}}
        # Synthetic model outputs on a local PDF, isolated from the course sample.
        row = case("pdf-check", gold_known=False, gold_status="grouped_attribution_ambiguous")
        row["gold"]["evidence"] = [quote]
        row["adjudication"] = {"status": "confirmed"}
        row["fulltext"] = {"sha256": digest, "local_file": f"sources/{digest}.pdf"}
        row["predictions"]["full"]["evidence"] = [quote, {**quote, "locator": {"section": "Introduction"}}]
        row["predictions"]["single_pass"]["evidence"] = [{**quote, "locator": {"page": 13}}]
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "sources").mkdir()
            pdf = root / row["fulltext"]["local_file"]
            pdf.write_bytes(content)
            manifest = {key: row[key] for key in ("case_id", "target_work_id", "citing_work_id", "fulltext")}
            (root / "cases.jsonl").write_text(json.dumps(manifest), encoding="utf-8")
            source = root / "adjudicated.jsonl"
            source.write_text(json.dumps(row), encoding="utf-8")
            result = build(source, root / "results")
            metrics = result["conditions"]
            self.assertEqual(metrics["single_pass"]["locator_accuracy"]["correct"], 1)
            self.assertEqual(metrics["single_pass"]["pdf_quotes"]["matched"], 0)
            self.assertEqual(result["evidence_review"]["pdf-check"]["single_pass"][0]["matching_pages"], [2])
            self.assertEqual(metrics["single_pass"]["pdf_quotes"]["mismatch_cases"], ["pdf-check"])
            self.assertEqual(metrics["full"]["pdf_quotes"], {
                "cases_with_quotes": 1, "submitted": 2, "checked": 1, "matched": 1, "mismatch_cases": [],
            })
            self.assertEqual(metrics["no_evidence_followup"]["pdf_quotes"]["checked"], 0)
            self.assertEqual(result["gold_pdf_quotes"]["matched"], 1)
            self.assertEqual(result["gold_pdf_quotes"]["mismatch_cases"], [])
            report = (root / "results/evaluation.html").read_text(encoding="utf-8")
            self.assertIn(f"{digest}.pdf#page=2", report)
            self.assertIn("第 13 页未匹配到短引", report)
            self.assertIn('href="#review-0"', report)
            self.assertIn('id="review-0"', report)
            self.assertIn("未核对两份独立标注", report)
            self.assertNotIn("查看三组共同输入", report)
            self.assertIn("无冻结获取记录", report)
            source.write_text(json.dumps({**row, "citing_work_id": "W999"}), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "citing_work_id 与冻结清单不一致"):
                build(source, root / "changed")
            source.write_text(json.dumps(row), encoding="utf-8")
            wrong_page = {**row["gold"], "case_id": "pdf-check",
                          "evidence": [{**quote, "locator": {"page": 13}}]}
            for person in "AB":
                (root / f"annotations_{person}.jsonl").write_text(json.dumps(wrong_page), encoding="utf-8")
            pdf.write_bytes(b"changed")
            with self.assertRaisesRegex(ValueError, "冻结 PDF 已变更"):
                compare(root)
            self.assertFalse((root / "adjudication_draft.jsonl").exists())
            with self.assertRaisesRegex(ValueError, "冻结 PDF 已变更"):
                build(source, root / "changed")
            self.assertFalse((root / "changed").exists())
            pdf.write_bytes(content)
            self.assertEqual(compare(root), 0)
            form = (root / "adjudicate.html").read_text(encoding="utf-8")
            data = json.loads(form.split('type="application/json">')[1].split("</script>")[0])
            for person in "AB":
                check, = data["checks"]["pdf-check"][person]
                self.assertEqual((check["page"], check["status"], check["matching_pages"]), (13, "not_found", [2]))
            draft = json.loads((root / "adjudication_draft.jsonl").read_text(encoding="utf-8"))
            self.assertEqual(draft["gold"]["evidence"], wrong_page["evidence"])
            self.assertNotIn("checks", draft)
            draft.update(adjudication={"status": "confirmed"}, predictions=row["predictions"])
            source.write_text(json.dumps(draft), encoding="utf-8")
            uncorrected = build(source, root / "uncorrected")
            self.assertEqual(uncorrected["gold_pdf_quotes"], {
                "cases_with_quotes": 1, "submitted": 1, "checked": 1, "matched": 0, "mismatch_cases": ["pdf-check"],
            })
            self.assertEqual(uncorrected["conditions"]["full"]["pdf_quotes"], metrics["full"]["pdf_quotes"])
            report = (root / "uncorrected/evaluation.html").read_text(encoding="utf-8")
            self.assertIn('仲裁短引指定页未匹配 · <a href="#review-0">复核 pdf-check</a>', report)

    def test_empty_sample_keeps_metrics_undefined_and_costs_unavailable(self):
        result = evaluate([])
        for metrics in result["conditions"].values():
            self.assertEqual(metrics["status_accuracy"], {"correct": 0, "total": 0})
            self.assertIsNone(metrics["label_micro"]["precision"])
            self.assertIsNone(metrics["label_micro"]["recall"])
            self.assertIsNone(metrics["label_micro"]["f1"])
            self.assertIsNone(metrics["unknown_retention"]["false_certain_rate"])
            self.assertEqual(metrics["locator_accuracy"], {"correct": 0, "total": 0})
            self.assertIsNone(metrics["costs"]["input_tokens"]["total"])
            self.assertEqual(metrics["costs"]["input_tokens"]["available_cases"], 0)

    def test_grouped_unknown_false_certainty_is_not_scored_as_label_prediction(self):
        grouped = case(
            "grouped",
            gold_status="grouped_attribution_ambiguous",
            gold_known=False,
            gold_locator=True,
            full=prediction(
                status="reviewed",
                labels=["method_adoption", "positive_evaluation"],
                usage_known=True,
                locator=False,
                tool_calls=2,
                input_tokens=None,
                output_tokens=7,
            ),
        )
        result = evaluate([grouped])["conditions"]["full"]

        self.assertEqual(result["label_micro"]["eligible_cases"], 0)
        self.assertEqual((result["label_micro"]["tp"], result["label_micro"]["fp"], result["label_micro"]["fn"]), (0, 0, 0))
        self.assertIsNone(result["label_micro"]["precision"])
        self.assertEqual(result["unknown_retention"], {
            "retained": 0,
            "total": 1,
            "false_certain": 1,
            "false_certain_rate": 1.0,
        })
        self.assertEqual(result["costs"]["tool_calls"], {"total": 2, "available_cases": 1})
        self.assertIsNone(result["costs"]["input_tokens"]["total"])
        self.assertEqual(result["costs"]["output_tokens"], {"total": 7, "available_cases": 1})
        self.assertEqual(result["errors"][0]["case_id"], "grouped")

        grouped["predictions"]["full"]["usage_known"] = False
        contradictory = evaluate([grouped])["conditions"]["full"]
        self.assertEqual(contradictory["unknown_retention"], result["unknown_retention"])

    def test_micro_metrics_use_only_known_usage_cases(self):
        known = case("known", gold_labels=["method_adoption"])
        known["predictions"]["full"]["labels"] = []
        unknown = case("unknown", gold_known=False, gold_status="unavailable")
        unknown["predictions"]["full"]["labels"] = ["positive_evaluation"]
        metrics = evaluate([known, unknown])["conditions"]["full"]["label_micro"]

        self.assertEqual(metrics["eligible_cases"], 1)
        self.assertEqual((metrics["tp"], metrics["fp"], metrics["fn"]), (0, 0, 1))
        self.assertIsNone(metrics["precision"])
        self.assertEqual(metrics["recall"], 0.0)
        self.assertEqual(metrics["f1"], 0.0)
        self.assertEqual(metrics["total_judgments"], 6)
        self.assertEqual(metrics["correct_judgments"], 5)
        self.assertEqual(metrics["accuracy"], 5 / 6)

    def test_label_order_does_not_create_an_error_case(self):
        sample = case("label-order", gold_labels=["method_adoption", "extension"])
        sample["predictions"]["full"]["labels"] = ["extension", "method_adoption"]

        metrics = evaluate([sample])["conditions"]["full"]

        self.assertEqual(metrics["errors"], [])
        self.assertEqual(metrics["label_micro"]["accuracy"], 1.0)

    def test_grouped_attribution_is_explicit_in_report_and_not_counted_as_impact(self):
        row = {
            "target_work_id": "W-target",
            "target_title": "Target",
            "citing_work_id": "W-citing",
            "citing_title": "Citing",
            "citing_authors": ["Author A"],
            "author_overlap": ["Author A"],
            "fulltext": {"status": "parsed", "version": "v1", "final_url": "https://example.org/paper"},
            "reference_match": {"status": "matched", "marker": "[20]", "page": 13},
            "citation_context": {"status": "grouped_attribution_ambiguous"},
            "occurrences": [{
                "evidence_key": "group-1",
                "marker": "[19], [20]",
                "locator": {"page": 2},
                "excerpt": "Grouped reference",
                "attribution_status": "ambiguous",
                "labels": ["method_adoption", "positive_evaluation"],
                "reason": "Cannot isolate target contribution",
            }],
        }
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source = root / "citation_evidence.jsonl"
            source.write_text(json.dumps(row) + "\n", encoding="utf-8")
            coverage = build_report(source, root / "out")
            report = (root / "out" / "report.html").read_text(encoding="utf-8")

        self.assertEqual(coverage["confirmed_labels"]["method_adoption"]["count"], 0)
        self.assertEqual(coverage["confirmed_labels"]["positive_evaluation"]["count"], 0)
        self.assertIn("Author A", report)
        self.assertIn("成组引文无法将贡献单独归到目标代表作", report)
        self.assertIn("版本：v1", report)
        self.assertIn('href="https://example.org/paper"', report)
        self.assertIn("参考文献匹配：matched", report)
        self.assertIn("[20]", report)
        self.assertIn("13", report)
        self.assertIn("成组歧义，未确认目标论文贡献", report)
        self.assertNotIn("<span>method_adoption, positive_evaluation</span>", report)

    def test_build_writes_json_markdown_and_html_and_excludes_pilot(self):
        formal = case("valid", gold_labels=["background_mention"])
        pilot = {**case("pilot"), "source_kind": "pilot"}
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source = root / "adjudicated.jsonl"
            source.write_text("".join(json.dumps(row) + "\n" for row in (formal, pilot)), encoding="utf-8")
            result = build(source, root / "out")
            report = json.loads((root / "out" / "evaluation.json").read_text(encoding="utf-8"))
            page = (root / "out" / "evaluation.html").read_text(encoding="utf-8")

            self.assertEqual(result["case_count"], 1)
            self.assertEqual(result["pilot_cases_excluded"], 1)
            self.assertEqual(set(report["evidence_review"]), {"valid"})
            self.assertTrue((root / "out" / "evaluation.md").exists())
            self.assertTrue((root / "out" / "evaluation.html").exists())
            self.assertEqual(report["conditions"]["full"]["label_micro"]["f1"], 1.0)
            self.assertEqual(report["conditions"]["full"]["end_to_end_label_micro"]["f1"], 1.0)
            self.assertIn("端到端 F1", page)
            self.assertEqual(report["conditions"]["full"]["versions_used"], [{
                "model_version": "model-x",
                "prompt_version": "prompt-1",
                "case_count": 1,
            }])


class BodyMarkerTests(unittest.TestCase):
    def test_same_page_bibliography_and_partial_marker_do_not_count_as_body_evidence(self):
        pages = ["We use [4, 5].\nReferences\n[4, 5] A. Name"]
        hits = [{"marker": "[4, 5]", "locator": {"page": 1, "offset": 7}}]
        for excerpt, expected in (("We use [4,5].", True), ("We use [4", False), ("[4, 5] A. Name", False)):
            item = {"locator": {"page": 1}, "excerpt": excerpt}
            self.assertEqual(covers_marker(item, pages, hits), expected)


if __name__ == "__main__":
    unittest.main()
