import unittest

from evaluate import evaluate


def case(index=0, expected=None):
    return {"case_id": str(index), "group": "navigation", "image_sha256": f"{index:064x}",
            "task": "Open mail", "expected": expected or [{"action_type": "click", "box": [100, 200, 200, 300]}]}


def proposal(label, action=None, **kwargs):
    return {"type": "shadow_proposal", "executed": False, "model_requested": "local",
            "model_reported": "local", "prompt_sha256": "a" * 64, "task": label["task"],
            "image_sha256": label["image_sha256"], "elapsed_ms": 100,
            "proposal": action, "parse_error": None, "finish_reason": "stop", **kwargs}


class EvaluationTests(unittest.TestCase):
    def test_denominator_includes_missing_and_malformed(self):
        labels = [case(i) for i in range(4)]
        records = [proposal(labels[0], {"action_type": "click", "coordinate": [200, 300]}),
                   proposal(labels[1], {"action_type": "click", "coordinate": [201, 300]}),
                   proposal(labels[2], {"action_type": "click", "coordinate": [True, 300]})]
        result = evaluate(labels, records)
        self.assertEqual(result["accuracy"], .25)
        self.assertEqual(result["coverage"], .75)
        self.assertEqual([result[x] for x in ("correct", "incorrect", "malformed", "missing")], [1, 1, 1, 1])
        self.assertEqual(result["groups"]["navigation"], {"total": 4, "correct": 1})

    def test_acceptable_alternatives(self):
        label = case(expected=[{"action_type": "wait"}, {"action_type": "answer", "accepted_answers": ["Early Foundation"]}])
        record = proposal(label, {"action_type": "answer", "text": " early  FOUNDATION "})
        self.assertEqual(evaluate([label], [record])["accuracy"], 1)

    def test_drag_requires_both_endpoints(self):
        label = case(expected=[{"action_type": "drag", "start_box": [0, 0, 10, 10],
                                "end_box": [90, 90, 100, 100]}])
        record = proposal(label, {"action_type": "drag", "start_coordinate": [1, 1], "end_coordinate": [50, 50]})
        self.assertEqual(evaluate([label], [record])["incorrect"], 1)

    def test_duplicates_foreign_rows_and_empty_benchmark(self):
        label = case()
        record = proposal(label, {"action_type": "wait"})
        for labels, records in [([], []), ([label, label], []), ([label], [record, record]),
                                ([label], [proposal(case(1), {"action_type": "wait"})])]:
            with self.assertRaises(ValueError):
                evaluate(labels, records)

    def test_reject_mixed_model_and_executed_rows(self):
        labels = [case(0), case(1)]
        first = proposal(labels[0], {"action_type": "wait"})
        second = proposal(labels[1], {"action_type": "wait"})
        second["model_requested"] = "other"
        with self.assertRaises(ValueError):
            evaluate(labels, [first, second])
        first["executed"] = True
        with self.assertRaises(ValueError):
            evaluate(labels, [first])

    def test_empty_proposals_not_green(self):
        report = evaluate([case()], [])
        self.assertEqual(report["accuracy"], 0)
        self.assertEqual(report["missing"], 1)
        self.assertIsNone(report["latency_ms"])

    def test_invalid_label_fails(self):
        with self.assertRaises(ValueError):
            evaluate([case(expected=[{"action_type": "click", "box": [0, 0, 2000, 10]}])], [])

    def test_truncated_proposal_never_correct(self):
        label = case(expected=[{"action_type": "wait"}])
        record = proposal(label, {"action_type": "wait"})
        record["finish_reason"] = "length"
        self.assertEqual(evaluate([label], [record])["malformed"], 1)
