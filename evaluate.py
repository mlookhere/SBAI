"""Score read-only shadow proposals against independently labelled cases."""
from __future__ import annotations

import argparse
import hashlib
import json
import math
from pathlib import Path
import re
import statistics

from shadow import parse_action, unique_object

HASH = re.compile(r"[a-f0-9]{64}")
KINDS = {"click", "double_tap", "long_press", "drag", "scroll", "navigate_back",
         "wait", "answer", "status"}


def canonical(value) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)


def read_jsonl(path: Path) -> list[dict]:
    rows = []
    with path.open(encoding="utf-8") as source:
        for number, line in enumerate(source, 1):
            if not line.strip():
                continue
            row = json.loads(line, object_pairs_hook=unique_object)
            if not isinstance(row, dict):
                raise ValueError(f"{path}:{number}: expected object")
            rows.append(row)
    return rows


def case_key(row: dict) -> tuple[str, str]:
    digest, task = row["image_sha256"], row["task"]
    if not isinstance(digest, str) or not HASH.fullmatch(digest):
        raise ValueError("Invalid image hash")
    if not isinstance(task, str) or not task.strip() or len(task) > 2000:
        raise ValueError("Invalid task")
    return digest, task


def box(value) -> bool:
    return (isinstance(value, list) and len(value) == 4 and
            all(type(x) is int and 0 <= x <= 1000 for x in value) and
            value[0] <= value[2] and value[1] <= value[3])


def validate_expected(expected: dict) -> None:
    if not isinstance(expected, dict):
        raise ValueError("Expected label object")
    kind = expected.get("action_type")
    if kind not in KINDS:
        raise ValueError("Unsupported expected action")
    if kind in {"click", "double_tap", "long_press"}:
        valid = set(expected) == {"action_type", "box"} and box(expected["box"])
    elif kind == "drag":
        valid = set(expected) == {"action_type", "start_box", "end_box"} and box(expected["start_box"]) and box(expected["end_box"])
    elif kind == "answer":
        values = expected.get("accepted_answers")
        valid = (set(expected) == {"action_type", "accepted_answers"} and
                 isinstance(values, list) and bool(values) and
                 all(isinstance(x, str) and bool(x.strip()) for x in values))
    else:
        parse_action("<tool_call>" + canonical(expected) + "</tool_call>")
        valid = True
    if not valid:
        raise ValueError("Malformed expected label")


def inside(point: list[int], bounds: list[int]) -> bool:
    x, y = point
    x1, y1, x2, y2 = bounds
    return x1 <= x <= x2 and y1 <= y <= y2


def matches(action: dict, expected: dict) -> bool:
    kind = expected["action_type"]
    if action["action_type"] != kind:
        return False
    if kind in {"click", "double_tap", "long_press"}:
        return inside(action["coordinate"], expected["box"])
    if kind == "drag":
        return (inside(action["start_coordinate"], expected["start_box"]) and
                inside(action["end_coordinate"], expected["end_box"]))
    if kind == "answer":
        normalize = lambda text: " ".join(text.casefold().split())
        return normalize(action["text"]) in {normalize(x) for x in expected["accepted_answers"]}
    return action == expected


def evaluate(cases: list[dict], proposals: list[dict]) -> dict:
    if not cases:
        raise ValueError("Benchmark must contain at least one labelled case")
    labels, ids = {}, set()
    for case in cases:
        key = case_key(case)
        ident, group = case["case_id"], case["group"]
        if not all(isinstance(x, str) and x.strip() for x in (ident, group)):
            raise ValueError("Invalid case identity or group")
        if key in labels or ident in ids:
            raise ValueError("Duplicate benchmark case")
        options = case["expected"]
        if not isinstance(options, list) or not options:
            raise ValueError("Missing independently labelled expectation")
        for expected in options:
            validate_expected(expected)
        labels[key] = case
        ids.add(ident)
    indexed = {}
    models = set()
    for row in proposals:
        key = case_key(row)
        if key not in labels:
            raise ValueError("Proposal does not belong to benchmark")
        if key in indexed:
            raise ValueError("Duplicate proposal; evaluate one model/run at a time")
        if row.get("type") != "shadow_proposal" or row.get("executed") is not False:
            raise ValueError("Only read-only shadow proposals are accepted")
        model = row["model_requested"]
        if not isinstance(model, str) or not model.strip():
            raise ValueError("Missing model identity")
        models.add((model, row.get("model_reported"), row["prompt_sha256"]))
        indexed[key] = row
    if len(models) > 1:
        raise ValueError("Mixed model or prompt versions")
    rows = []
    latencies = []
    for key, case in labels.items():
        row = indexed.get(key)
        outcome = "missing"
        if row is not None:
            latency = row.get("elapsed_ms")
            if type(latency) not in (int, float) or not math.isfinite(latency) or latency < 0:
                raise ValueError("Invalid latency")
            latencies.append(latency)
            outcome = "malformed"
            if row.get("parse_error") is None and row.get("finish_reason") != "length":
                try:
                    action = parse_action("<tool_call>" + canonical(row.get("proposal")) + "</tool_call>")
                except (ValueError, TypeError):
                    pass
                else:
                    outcome = "correct" if any(matches(action, x) for x in case["expected"]) else "incorrect"
        rows.append({"case_id": case["case_id"], "group": case["group"], "outcome": outcome})
    counts = {x: sum(row["outcome"] == x for row in rows)
              for x in ("correct", "incorrect", "malformed", "missing")}
    groups = {}
    for row in rows:
        totals = groups.setdefault(row["group"], {"total": 0, "correct": 0})
        totals["total"] += 1
        totals["correct"] += row["outcome"] == "correct"
    ordered = sorted(latencies)
    return {"schema_version": 1, "type": "shadow_evaluation",
            "benchmark_sha256": hashlib.sha256(canonical(cases).encode()).hexdigest(),
            "model": list(next(iter(models))) if models else None,
            "total": len(rows), **counts, "accuracy": counts["correct"] / len(rows),
            "coverage": len(indexed) / len(rows), "groups": groups,
            "latency_ms": {"median": statistics.median(ordered),
                           "p95": ordered[math.ceil(.95 * len(ordered)) - 1]} if ordered else None,
            "cases": rows}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("labels", type=Path)
    parser.add_argument("proposals", type=Path)
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    try:
        report = evaluate(read_jsonl(args.labels), read_jsonl(args.proposals))
        text = json.dumps(report, indent=2, allow_nan=False)
        if args.out:
            args.out.parent.mkdir(parents=True, exist_ok=True)
            with args.out.open("x", encoding="utf-8") as output:
                output.write(text + "\n")
        print(text)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        parser.exit(1, f"Evaluation failed: {exc}\n")


if __name__ == "__main__":
    main()
