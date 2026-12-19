"""所有接口测试均使用内存中的模拟传输，不访问网络。"""
import io
import json
import sys
import unittest
from pathlib import Path

import httpx
from openai import OpenAI

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from classifier import LABELS, validate_reply
from classify import prepare, classify_row
from main import analyze, PILOT
from input_loader import load_pairs


def reply(task, labels, **changes):
    data = dict(evidence_key=task["evidence_key"], quote=task["excerpt"],
                attribution="supported" if labels else "uncertain",
                labels=labels, reason="合成测试样本", needs_followup=not labels)
    data.update(changes)
    return json.dumps(data)


class ClassificationTest(unittest.TestCase):
    single = {"page": 1, "marker": "[4]", "evidence_key": "k", "excerpt": "We used the method of [4]."}

    def test_all_labels_and_multilabel(self):
        for label in LABELS:
            data = validate_reply(self.single, reply(self.single, [label]))
            self.assertEqual(data["labels"], [label])
        labels = ["method_adoption", "extension"]
        self.assertEqual(validate_reply(self.single, reply(self.single, labels))["labels"], labels)

    def test_invalid_replies(self):
        for raw in ["", "broken", "[]", reply(self.single, ["bad_label"]),
                    reply(self.single, [], quote="Invented quote [4]."),
                    reply(self.single, [], evidence_key="foreign"),
                    reply(self.single, [], needs_followup=1),
                    reply(self.single, ["method_adoption"], attribution="uncertain")]:
            with self.subTest(raw=raw), self.assertRaises(ValueError):
                validate_reply(self.single, raw)

    def test_evaluation_can_extend_only_the_current_passage(self):
        line = self.single["excerpt"]
        quote = line + " This speeds up training."
        context = line + " Some other claim. " + quote
        task = dict(self.single, context=context, excerpt_offset=context.rindex(line))
        answer = reply(task, ["positive_evaluation"], quote=quote)
        self.assertEqual(validate_reply(task, answer)["classification"]["quote"], quote)
        with self.assertRaisesRegex(ValueError, "扩展短引"):
            validate_reply(dict(task, excerpt_offset=0), answer)

    def test_uncertainty_is_not_background(self):
        data = validate_reply(self.single, reply(self.single, []))
        self.assertTrue(data["classification"]["needs_followup"])
        self.assertEqual(data["labels"], [])

    def test_author_year_group_cannot_be_attributed_by_model(self):
        task = dict(self.single, marker="Park et al., 2021", grouped=True,
                    excerpt="We use these methods (Park et al., 2021; Yu et al., 2022).")
        data = validate_reply(task, reply(task, ["method_adoption"]))
        self.assertEqual(data["attribution_status"], "grouped_attribution_ambiguous")
        self.assertEqual(data["labels"], [])
        self.assertEqual(data["classification"]["proposed_labels"], ["method_adoption"])
        self.assertEqual(data["classification"]["group_labels"], [])
        collective = validate_reply(task, reply(task, [], group_labels=["method_adoption"]))
        self.assertEqual(collective["classification"]["group_labels"], ["method_adoption"])
        self.assertEqual(collective["labels"], [])
        self.assertTrue(collective["classification"]["needs_followup"])
        with self.assertRaisesRegex(ValueError, "仅合引"):
            validate_reply(self.single, reply(self.single, [], group_labels=["method_adoption"]))

    def test_tampering_fails_before_call(self):
        row = analyze(next(load_pairs(PILOT)), PILOT.parent, None, True)
        row["occurrences"][0]["excerpt"] = "Fake short quote"
        with self.assertRaisesRegex(ValueError, "excerpt"):
            prepare([row], PILOT.parent)

    def test_hash_mismatch(self):
        row = analyze(next(load_pairs(PILOT)), PILOT.parent, None, True)
        row["fulltext"]["sha256"] = "0" * 64
        with self.assertRaisesRegex(ValueError, "指纹"):
            prepare([row], PILOT.parent)

    def test_mock_api(self):
        row = analyze(next(load_pairs(PILOT)), PILOT.parent, None, True)
        tasks = prepare([row], PILOT.parent)
        self.assertEqual([t["page"] for t in tasks.values()], [2, 3])
        log = io.StringIO()
        def handler(request):
            data = json.loads(request.content)
            task = json.loads(data["messages"][1]["content"])
            self.assertEqual(data["response_format"]["type"], "json_object")
            self.assertIn(task["evidence_key"], ("E01", "E02"))
            original = list(tasks.values())[int(task["evidence_key"][1:]) - 1]
            self.assertEqual(task, dict(original, evidence_key=task["evidence_key"]))
            # 故意给出过强的归因，验证该标签不会进入正式结果。
            content = reply(task, ["positive_evaluation"])
            return httpx.Response(200, json={
                "id": "mock", "created": 1, "model": "mock", "object": "chat.completion",
                "choices": [{"index": 0, "finish_reason": "stop",
                             "message": {"role": "assistant", "content": content}}],
                "usage": {"prompt_tokens": 3, "completion_tokens": 2, "total_tokens": 5},
            })
        with OpenAI(api_key="mock-no-real-key", base_url="https://mock.invalid",
                    http_client=httpx.Client(transport=httpx.MockTransport(handler))) as client:
            out = classify_row(row, tasks, client, "mock", log)
        self.assertEqual(out["citation_context"]["status"], "grouped_attribution_ambiguous")
        for item in out["occurrences"]:
            self.assertEqual(item["labels"], [])
            self.assertEqual(item["classification"]["proposed_labels"], ["positive_evaluation"])
        self.assertNotIn("classification", row["occurrences"][0])
        self.assertNotIn("mock-no-real-key", log.getvalue())
        self.assertEqual(len(log.getvalue().splitlines()), 2)

    def test_bad_response_and_unavailable(self):
        class BadService:
            def __init__(self):
                self.chat = self.completions = self
            def create(self, **kwargs):
                raise TimeoutError("offline")
        row = {"occurrences": [dict(self.single)], "citation_context": {}}
        out = classify_row(row, {"k": self.single}, BadService(), "test", io.StringIO())
        self.assertEqual(out["occurrences"][0]["classification"]["status"], "request_failed")
        self.assertEqual(out["occurrences"][0]["labels"], [])
        self.assertEqual(prepare([{"target_work_id":"W1","citing_work_id":"W2",
                                   "occurrences":[]}], PILOT.parent), {})


if __name__ == "__main__":
    unittest.main()
