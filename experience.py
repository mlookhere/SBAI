"""Local durable experience store; proposals are never recorded as executed actions."""
from __future__ import annotations

import argparse
from contextlib import closing
from datetime import datetime, timezone
import hashlib
import json
import math
from pathlib import Path
import sqlite3

from evaluate import canonical, case_key, read_jsonl
from evidence import verify_record
from shadow import parse_action

SCHEMA = """
CREATE TABLE IF NOT EXISTS images (
    sha256 TEXT PRIMARY KEY,
    sidecar TEXT NOT NULL,
    partition TEXT NOT NULL CHECK(partition IN ('train', 'heldout'))
);
CREATE TABLE IF NOT EXISTS proposals (
    id TEXT PRIMARY KEY,
    image_sha256 TEXT NOT NULL REFERENCES images(sha256),
    task TEXT NOT NULL,
    record TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS reviews (
    proposal_id TEXT PRIMARY KEY REFERENCES proposals(id),
    verdict TEXT NOT NULL CHECK(verdict IN ('correct', 'incorrect', 'uncertain')),
    reviewer TEXT NOT NULL,
    rationale TEXT NOT NULL,
    reviewed_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS transitions (
    id TEXT PRIMARY KEY,
    before_sha256 TEXT NOT NULL REFERENCES images(sha256),
    after_sha256 TEXT NOT NULL REFERENCES images(sha256),
    record TEXT NOT NULL
);
"""


def connect(path: Path) -> sqlite3.Connection:
    path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path)
    db.execute("PRAGMA foreign_keys = ON")
    version = db.execute("PRAGMA user_version").fetchone()[0]
    if version not in (0, 1):
        db.close()
        raise ValueError("Unsupported experience database version")
    db.executescript(SCHEMA)
    db.execute("PRAGMA user_version = 1")
    return db


def digest(value) -> str:
    return hashlib.sha256(canonical(value).encode()).hexdigest()


def nonempty(value, limit: int = 2000) -> bool:
    return isinstance(value, str) and bool(value.strip()) and len(value) <= limit


def register_image(db: sqlite3.Connection, root: Path, sidecar: Path, partition: str) -> str:
    if partition not in ("train", "heldout"):
        raise ValueError("Invalid evidence partition")
    relative = sidecar.absolute().relative_to(root.absolute())
    if ".." in relative.parts or not sidecar.resolve().is_relative_to(root.resolve()):
        raise ValueError("Evidence must stay within the local data root")
    record = verify_record(sidecar)
    sha = record["sha256"]
    existing = db.execute("SELECT partition FROM images WHERE sha256 = ?", (sha,)).fetchone()
    if existing is not None and existing[0] != partition:
        raise ValueError("Identical image already assigned to another partition")
    db.execute("INSERT OR IGNORE INTO images VALUES (?, ?, ?)",
               (sha, relative.as_posix(), partition))
    return sha


def validated_proposal(record: dict) -> None:
    case_key(record)
    if (record.get("schema_version") != 1 or record.get("type") != "shadow_proposal"
            or record.get("executed") is not False or record.get("verified_correct") is not None):
        raise ValueError("Expected unreviewed, unexecuted shadow proposal")
    if not nonempty(record.get("model_requested")):
        raise ValueError("Missing model identity")
    if not nonempty(record.get("prompt_sha256"), 64) or len(record["prompt_sha256"]) != 64:
        raise ValueError("Missing prompt identity")
    elapsed = record.get("elapsed_ms")
    if type(elapsed) not in (int, float) or not math.isfinite(elapsed) or elapsed < 0:
        raise ValueError("Invalid latency")
    if record.get("proposal") is not None:
        if record.get("parse_error") is not None or record.get("finish_reason") == "length":
            raise ValueError("Conflicting proposal status")
        parse_action("<tool_call>" + canonical(record["proposal"]) + "</tool_call>")
    elif not nonempty(record.get("parse_error")):
        raise ValueError("Missing proposal and parse error")


def ingest(db: sqlite3.Connection, root: Path, session: Path,
           records: list[dict], partition: str) -> list[str]:
    if not records:
        raise ValueError("No proposals to import")
    # Verify only evidence referenced by this import; do not classify unused frames.
    wanted = {case_key(row)[0] for row in records}
    indexed = {}
    for sidecar in sorted(session.glob("*.json")):
        record = verify_record(sidecar)
        if record["sha256"] in wanted:
            indexed.setdefault(record["sha256"], sidecar)
    ids = []
    with db:
        for row in records:
            validated_proposal(row)
            sha = row["image_sha256"]
            if sha not in indexed:
                raise ValueError("Proposal has no matching verified local image")
            if register_image(db, root, indexed[sha], partition) != sha:
                raise ValueError("Image changed during import")
            ident = digest(row)
            db.execute("INSERT OR IGNORE INTO proposals VALUES (?, ?, ?, ?)",
                       (ident, sha, row["task"], canonical(row)))
            ids.append(ident)
    return ids


def review(db: sqlite3.Connection, proposal_id: str, verdict: str,
           reviewer: str, rationale: str) -> None:
    if verdict not in ("correct", "incorrect", "uncertain") or not nonempty(reviewer, 120) or not nonempty(rationale):
        raise ValueError("Review requires explicit verdict, reviewer and rationale")
    with db:
        row = db.execute("SELECT record FROM proposals WHERE id = ?", (proposal_id,)).fetchone()
        if row is None:
            raise ValueError("Unknown proposal")
        if verdict == "correct" and json.loads(row[0])["proposal"] is None:
            raise ValueError("Malformed proposal cannot be marked correct")
        db.execute("INSERT INTO reviews VALUES (?, ?, ?, ?, ?)",
                   (proposal_id, verdict, reviewer, rationale, datetime.now(timezone.utc).isoformat()))


def transition(db: sqlite3.Connection, root: Path, before: Path, after: Path,
               partition: str, observer: str, description: str) -> str:
    if not nonempty(observer, 120) or not nonempty(description):
        raise ValueError("Transition requires observer and description")
    with db:
        a = register_image(db, root, before, partition)
        b = register_image(db, root, after, partition)
        if a == b:
            raise ValueError("Transition requires distinct evidence images")
        record = {"type": "reported_transition", "before_sha256": a,
                  "after_sha256": b, "observer": observer,
                  "description": description, "causality_verified": False,
                  "action_executed_by_sbai": False}
        ident = digest(record)
        db.execute("INSERT OR IGNORE INTO transitions VALUES (?, ?, ?, ?)",
                   (ident, a, b, canonical(record)))
    return ident


def summary(db: sqlite3.Connection) -> dict:
    result = {}
    for table in ("images", "proposals", "reviews", "transitions"):
        result[table] = db.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
    result["partitions"] = dict(db.execute("SELECT partition, COUNT(*) FROM images GROUP BY partition"))
    result["verdicts"] = dict(db.execute("SELECT verdict, COUNT(*) FROM reviews GROUP BY verdict"))
    result["unreviewed"] = result["proposals"] - result["reviews"]
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path("data"))
    subs = parser.add_subparsers(dest="command", required=True)
    imp = subs.add_parser("import")
    imp.add_argument("session", type=Path)
    imp.add_argument("proposals", type=Path)
    imp.add_argument("--partition", required=True, choices=("train", "heldout"))
    rev = subs.add_parser("review")
    rev.add_argument("proposal_id")
    rev.add_argument("--verdict", required=True, choices=("correct", "incorrect", "uncertain"))
    rev.add_argument("--reviewer", required=True)
    rev.add_argument("--rationale", required=True)
    tran = subs.add_parser("transition")
    tran.add_argument("before", type=Path)
    tran.add_argument("after", type=Path)
    tran.add_argument("--partition", required=True, choices=("train", "heldout"))
    tran.add_argument("--observer", required=True)
    tran.add_argument("--description", required=True)
    subs.add_parser("summary")
    args = parser.parse_args()
    try:
        with closing(connect(args.root / "experience.sqlite3")) as db:
            if args.command == "import":
                result = {"proposal_ids": ingest(db, args.root, args.session,
                                                 read_jsonl(args.proposals), args.partition)}
            elif args.command == "review":
                review(db, args.proposal_id, args.verdict, args.reviewer, args.rationale)
                result = {"reviewed": args.proposal_id}
            elif args.command == "transition":
                result = {"transition_id": transition(db, args.root, args.before, args.after,
                                                      args.partition, args.observer, args.description)}
            else:
                result = summary(db)
        print(json.dumps(result, indent=2))
    except (OSError, ValueError, KeyError, TypeError, sqlite3.Error) as exc:
        parser.exit(1, f"Experience operation failed: {exc}\n")


if __name__ == "__main__":
    main()
