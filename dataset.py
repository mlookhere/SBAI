"""Export reviewed shadow demonstrations, not executed gameplay trajectories."""
from __future__ import annotations

import argparse
from collections import defaultdict
from contextlib import closing
import hashlib
import json
from pathlib import Path
import shutil
import sqlite3
from uuid import uuid4

from evaluate import canonical, case_key
from evidence import verify_record
from experience import connect, digest, nonempty, validated_proposal
from shadow import MAX_IMAGE


def export_dataset(db: sqlite3.Connection, root: Path, destination: Path) -> dict:
    """Freeze a portable, content-addressed dataset or publish nothing.

    Exact duplicate targets are collapsed. A case with conflicting approved
    actions, or an approved action also reviewed incorrect/uncertain, is
    excluded conservatively. Reviews are local human assertions.
    """
    if destination.exists():
        raise FileExistsError(destination)
    rows = db.execute("""
        SELECT p.id, p.image_sha256, p.task, p.record, i.sidecar,
               r.verdict, r.reviewer, r.rationale, r.reviewed_at
        FROM proposals p JOIN images i ON p.image_sha256 = i.sha256
        LEFT JOIN reviews r ON p.id = r.proposal_id
        WHERE i.partition = 'train' ORDER BY p.id
    """).fetchall()
    approved = defaultdict(list)
    disputed = set()
    counts = {"unreviewed": 0, "incorrect": 0, "uncertain": 0,
              "duplicates": 0, "conflicting_cases": 0}
    for ident, sha, task, raw, sidecar, verdict, reviewer, rationale, reviewed_at in rows:
        record = json.loads(raw)
        validated_proposal(record)
        key = case_key(record)
        if key != (sha, task) or digest(record) != ident:
            raise ValueError("Proposal integrity mismatch")
        if verdict is None:
            counts["unreviewed"] += 1
            continue
        action = record["proposal"]
        if verdict != "correct":
            counts[verdict] += 1
            if action is not None:
                disputed.add((key, canonical(action)))
            continue
        if action is None or not nonempty(reviewer, 120) or not nonempty(rationale):
            raise ValueError("Invalid approved review")
        approved[key].append((ident, record, sidecar, reviewer, rationale, reviewed_at))

    selected = []
    for key, candidates in sorted(approved.items()):
        actions = {canonical(row[1]["proposal"]) for row in candidates}
        if len(actions) != 1 or any((key, action) in disputed for action in actions):
            counts["conflicting_cases"] += 1
            continue
        counts["duplicates"] += len(candidates) - 1
        selected.append(candidates[0])
    if not selected:
        raise ValueError("No eligible reviewed training examples")

    destination.parent.mkdir(parents=True, exist_ok=True)
    staging = destination.parent / (".partial-" + uuid4().hex)
    staging.mkdir()
    try:
        images = staging / "images"
        images.mkdir()
        records = []
        copied = {}
        for ident, record, relative, reviewer, rationale, reviewed_at in selected:
            sha = record["image_sha256"]
            path = root / relative
            if Path(relative).is_absolute() or not path.resolve().is_relative_to(root.resolve()):
                raise ValueError("Evidence outside local data root")
            if sha not in copied:
                image = path.with_suffix(".png")
                if image.stat().st_size > MAX_IMAGE:
                    raise ValueError("Oversized training image")
                metadata = verify_record(path)
                payload = image.read_bytes()
                if len(payload) > MAX_IMAGE or metadata["sha256"] != sha or hashlib.sha256(payload).hexdigest() != sha:
                    raise ValueError("Training evidence changed after review")
                name = f"images/{sha}.png"
                (staging / name).write_bytes(payload)
                copied[sha] = name
            records.append({
                "schema_version": 1, "type": "reviewed_shadow_demonstration",
                "image": copied[sha], "image_sha256": sha, "task": record["task"],
                "target_action": record["proposal"], "proposal_id": ident,
                "model_requested": record["model_requested"],
                "model_reported": record.get("model_reported"),
                "prompt_sha256": record["prompt_sha256"],
                "reference_ids": record.get("reference_ids", []),
                "review": {"reviewer": reviewer, "rationale": rationale, "reviewed_at": reviewed_at},
                "executed": False, "outcome_verified": False
            })
        content = "".join(canonical(record) + "\n" for record in records).encode("utf-8")
        (staging / "examples.jsonl").write_bytes(content)
        manifest = {"schema_version": 1, "type": "reviewed_shadow_dataset",
                    "examples": len(records), "unique_images": len(copied),
                    "examples_sha256": hashlib.sha256(content).hexdigest(),
                    "excluded": counts, "partition": "train",
                    "training_format": "neutral_not_trainer_ready",
                    "near_duplicate_check": False}
        (staging / "manifest.json").write_text(canonical(manifest) + "\n", encoding="utf-8")
        if destination.exists():
            raise FileExistsError(destination)
        staging.rename(destination)
        return manifest
    finally:
        if staging.exists():
            shutil.rmtree(staging)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path("data"))
    parser.add_argument("--out", type=Path, default=Path("exports"))
    args = parser.parse_args()
    destination = args.out / ("dataset-" + uuid4().hex)
    try:
        database = args.root / "experience.sqlite3"
        if not database.is_file():
            raise ValueError("No experience database")
        with closing(connect(database)) as db:
            manifest = export_dataset(db, args.root, destination)
        print(json.dumps({"path": str(destination), **manifest}, indent=2))
    except (OSError, ValueError, KeyError, TypeError, sqlite3.Error) as exc:
        parser.exit(1, f"Dataset export failed: {exc}\n")


if __name__ == "__main__":
    main()
