"""What changed between two runs: which cases broke, and which got fixed.

    python -m evals.compare evals/results/before.json evals/results/after.json

Run it after every change to the prompt, the tools or the model.
"""

import json
import sys

before, after = (json.load(open(path, encoding="utf-8")) for path in sys.argv[1:3])
old = {(r["set"], str(r["id"])): r for r in before["rows"]}
new = {(r["set"], str(r["id"])): r for r in after["rows"]}
for title, was in (("Broke", True), ("Fixed", False)):
    changed = [key for key in new if key in old and old[key]["passed"] is was and new[key]["passed"] is not was]
    print(f"{title}: {len(changed)}")
    for key in changed:
        row = new[key] if was else old[key]
        print(f"  {key[0]} {key[1]}: {', '.join(sorted({c for t in row['tries'] for c in t['failed_checks']}))}")
print(f"\n{'':24}{'before':>12}{'after':>12}")
for name, value in before["summary"].items():
    print(f"{name:24}{value!s:>12}{after['summary'][name]!s:>12}")
