"""Ask the model why each failed case failed, so you can fix the most common cause first.

    python -m evals.label evals/results/<run>.json

The labels are a first guess to save reading time. Read the transcript before you trust one. The
model must answer in a fixed JSON shape (structured output), so the labels can be counted.
"""

from __future__ import annotations

import json
import sys
from collections import Counter

import httpx

from app.genie.llm import providers_from_env

CAUSES = {
    "asked_too_much": "It asked a question when it had enough to act on",
    "asked_too_little": "It guessed when the request named nothing",
    "wrong_dish": "It chose something the user didn't ask for",
    "lost_a_limit": "It forgot a price, time, quantity or spice limit",
    "stopped_early": "It ended its turn without a preview or an answer",
    "bad_explanation": "It refused correctly but did not say why",
    "tool_gap": "The tools could not express or answer the request",
    "bad_test": "The expected outcome looks wrong, not the agent",
}
SHAPE = {
    "type": "json_schema",
    "json_schema": {
        "name": "label",
        "strict": True,
        "schema": {
            "type": "object",
            "properties": {"cause": {"type": "string", "enum": list(CAUSES)}, "because": {"type": "string"}},
            "required": ["cause", "because"],
            "additionalProperties": False,
        },
    },
}


def transcript(attempt: dict) -> str:
    lines = []
    for turn in attempt["turns"]:
        lines.append(f"USER: {turn['user']}")
        lines += [
            f"TOOL {t['name']} {json.dumps(t['args'], ensure_ascii=False)} -> {t['summary']}" for t in turn["tools"]
        ]
        lines.append(f"GENIE: {turn['reply'].strip()}")
    return "\n".join(lines)


def label(row: dict, provider) -> dict:
    attempt = next(t for t in row["tries"] if not t["passed"])
    causes = "\n".join(f"- {name}: {meaning}" for name, meaning in CAUSES.items())
    prompt = (
        f"A food-ordering agent failed a test. Expected outcome: {row['outcome']}. "
        f"Failed checks: {', '.join(attempt['failed_checks'])}.\n\n{transcript(attempt)}\n\n"
        f"Pick the one cause that explains it best, and say why in one sentence.\n{causes}"
    )
    body = {"model": provider.model, "messages": [{"role": "user", "content": prompt}], "response_format": SHAPE}
    r = httpx.post(
        f"{provider.url}/chat/completions", json=body, headers={"Authorization": f"Bearer {provider.key}"}, timeout=60
    )
    answer = json.loads(r.raise_for_status().json()["choices"][0]["message"]["content"])
    if answer.get("cause") not in CAUSES:  # never trust the shape just because we asked for it
        raise ValueError(f"unexpected label: {answer}")
    return answer


def main() -> None:
    providers = providers_from_env()
    if not providers:
        sys.exit("No model key found. Put GEMINI_API_KEY in .env.")
    failed = [r for r in json.load(open(sys.argv[1], encoding="utf-8"))["rows"] if not r["passed"]]
    counts: Counter = Counter()
    for row in failed:
        answer = label(row, providers[0])
        counts[answer["cause"]] += 1
        print(f"{row['set']} {row['id']}: {answer['cause']}. {answer['because']}")
    print("\n" + "\n".join(f"{n:3}  {cause}: {CAUSES[cause]}" for cause, n in counts.most_common()))


if __name__ == "__main__":
    main()
