"""Small offline retrieval baseline for publisher-sourced reference notes."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import re

ROOT = Path(__file__).resolve().parent / "knowledge"


def tokens(text: str) -> set[str]:
    return set(re.findall(r"\w+", text.casefold()))


def search(query: str, *, limit: int = 5, include_archive: bool = False,
           root: Path = ROOT) -> list[dict]:
    if not 1 <= limit <= 20:
        raise ValueError("limit must be between 1 and 20")
    terms = tokens(query)
    if not terms:
        return []
    sources = {source["id"]: source for source in
               json.loads((root / "sources.json").read_text(encoding="utf-8"))}
    ranked = []
    for line in (root / "official.jsonl").read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        note = json.loads(line)
        if not include_archive and note["scope"] in {"historical", "reference_only"}:
            continue
        source = sources[note["source_id"]]
        if note["region"] != "global" or source["region"] != "global":
            continue
        text = " ".join([note["topic"], note["summary"], *note["tags"]])
        score = len(terms & tokens(text))
        if score:
            ranked.append((score, note["id"], {**note, "source_url": source["url"]}))
    ranked.sort(key=lambda item: (-item[0], item[1]))
    return [item[2] for item in ranked[:limit]]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("query")
    parser.add_argument("--limit", type=int, default=5)
    parser.add_argument("--include-archive", action="store_true")
    args = parser.parse_args()
    if not 1 <= args.limit <= 20:
        parser.error("--limit must be between 1 and 20")
    print(json.dumps(search(args.query, limit=args.limit,
                            include_archive=args.include_archive), indent=2))


if __name__ == "__main__":
    main()
