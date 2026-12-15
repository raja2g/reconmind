"""List saved evaluation records carrying CATEGORY_NOT_SUPPORTED_BY_LINES.

Reads data/eval/*.json without assuming a schema. Counts flagged records that are
marked correct, wrong, or unknown.
"""
import json
from pathlib import Path

FLAG = "CATEGORY_NOT_SUPPORTED_BY_LINES"
KEYS = ("correct", "is_correct", "passed", "match")


def records(node):
    """Yield the innermost dicts that have the flag in one of their own lists."""
    if isinstance(node, dict):
        children = [r for v in node.values() for r in records(v)]
        if children:
            yield from children
        elif any(FLAG in json.dumps(v) for v in node.values()):
            yield node
    elif isinstance(node, list):
        for v in node:
            yield from records(v)


counts = {True: 0, False: 0, None: 0}
for path in sorted(Path("data/eval").glob("*.json")):
    for rec in records(json.loads(path.read_text(encoding="utf-8"))):
        verdict = next((rec[k] for k in KEYS if isinstance(rec.get(k), bool)), None)
        counts[verdict] += 1
        print(path.name, "correct=%s" % verdict, "fields:", ",".join(rec))
print("flagged and correct (false positives):", counts[True])
print("flagged and wrong:", counts[False])
print("flagged, correctness not found:", counts[None])
if not any(counts.values()):
    print("No flagged record found. This does not prove there are no false positives.")
