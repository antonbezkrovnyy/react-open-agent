"""One-off coverage snapshot: dispatch the full cleaned corpus and count statuses."""
import hashlib
import json
import sys
from collections import Counter
from pathlib import Path

import httpx

sys.path.insert(0, r"C:\Users\aa.bezkrovnyy\Downloads\test_agent\tmp")
from run_eurohim_mp import CORPUS, PARSER, dispatch_all, read_corpus  # noqa: E402

lines = read_corpus()
items, _uncovered = dispatch_all(lines)
print("element types:", Counter(type(item).__name__ for item in items))
statuses = Counter((item or {}).get("status") or "missing" for item in items if isinstance(item, dict))
print("corpus:", len(lines), "| statuses:", dict(statuses))
ambiguous_by_pair = Counter()
for item in items:
    if (item or {}).get("status") == "ambiguous":
        pair = tuple(sorted(m.get("parser_id") or "?" for m in item.get("matches", [])))
        ambiguous_by_pair[pair] += 1
for pair, count in ambiguous_by_pair.items():
    print("ambiguous", count, "x", pair)
unknowns = Counter()
for index, item in enumerate(items):
    if (item or {}).get("status") == "unknown":
        unknowns[lines[index][:60]] += 1
print("unknown distinct raws:", len(unknowns))
