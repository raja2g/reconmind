"""List saved evaluation records carrying CATEGORY_NOT_SUPPORTED_BY_LINES.

Reads data/eval/*.json without assuming a schema. Counts flagged records that are
marked correct, wrong, or unknown.
"""
import json
from pathlib import Path

FLAG = "CATEGORY_NOT_SUPPORTED_BY_LINES"


def records(node):
    if isinstance(node, dict):
        if "flags" in node and "ok" in node:
            yield node
        else:
            for v in node.values():
                yield from records(v)
    elif isinstance(node, list):
        for v in node:
            yield from records(v)


right = wrong = 0
for path in sorted(Path("data/eval").glob("run_*.json")):
    for rec in records(json.loads(path.read_text(encoding="utf-8"))):
        if FLAG in json.dumps(rec["flags"]):
            if rec["ok"]:
                right += 1
                print("FALSE POSITIVE:", path.name, rec["case"], rec["answer_category"])
            else:
                wrong += 1
print("flagged and correct (false positives):", right)
print("flagged and wrong:", wrong)
