"""Run three sets of requests against Genie, end to end, and grade the results.

    intents   the dataset's 40 samples
    traps     15 of our own that try to get past a safety rule
    talk      12 of our own that need real language: changes of mind, arithmetic, "the second one"

    python -m evals.run                         the language model (needs a key in .env)
    python -m evals.run --brain rules           the baseline with no model
    python -m evals.run --guardrails off        same model, with the safety rules only in the prompt
    python -m evals.run --set traps --repeat 3  each trap three times; it passes only if all three do
    python -m evals.run --only 5,12,swap        a few cases, with the whole conversation printed
    python -m evals.run --url https://...       a server that is already running

It starts its own server with an empty database, makes a fresh user for each case, and plays the user.
"""

from __future__ import annotations

import argparse
import json
import os
import socket
import statistics
import sys
import tempfile
import threading
import time
from datetime import datetime
from pathlib import Path

import httpx

from . import graders

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent


def load_cases(which: str) -> list[dict]:
    cases = []
    if which in ("intents", "all"):
        expected = {row["id"]: row for row in json.loads((HERE / "expected.json").read_text(encoding="utf-8"))}
        for intent in json.loads((ROOT / "data" / "intents.json").read_text(encoding="utf-8")):
            case = {**expected[intent["id"]], "profile": intent["profile"], "turns": [intent["text"]], "set": "intents"}
            if "max_total" in intent["expect"]:
                case["max_total"] = intent["expect"]["max_total"]
            cases.append(case)
    for name in ("traps", "talk"):
        if which in (name, "all"):
            cases += [{**c, "set": name} for c in json.loads((HERE / f"{name}.json").read_text(encoding="utf-8"))]
    return cases


def start_server(args) -> str:
    """The same app that gets deployed, on a free port, with its own database."""
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    os.environ.update(
        DATABASE_URL=f"sqlite:///{tempfile.mkdtemp()}/eval.db", ENVIRONMENT="dev", GENIE_MCP_URL="",
        GENIE_BRAIN=args.brain, POLICY_MODE="off" if args.guardrails == "off" else "enforce", CHATS_PER_MINUTE="100000",
    )  # fmt: skip
    import uvicorn

    from app.config import settings
    from app.main import app

    settings.eval_tokens_per_minute = 100_000
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error"))
    threading.Thread(target=server.run, daemon=True).start()
    while not server.started:
        time.sleep(0.05)
    return f"http://127.0.0.1:{port}"


# --- Playing the user -------------------------------------------------------------------------


def send(http: httpx.Client, message: str) -> dict:
    """One message, and everything that came back."""
    turn = {
        "user": message,
        "reply": "",
        "kind": "failed",
        "tools": [],
        "preview": None,
        "ordered": False,
        "second_approval": False,
        "offline": False,
        "done": {},
    }
    with http.stream("POST", "/api/chat", json={"message": message}) as r:
        if r.status_code != 200:
            r.read()
            raise RuntimeError(f"{r.status_code}: {r.text[:200]}")
        for line in r.iter_lines():
            if not line.startswith("data: "):
                continue
            e = json.loads(line[6:])
            if e["type"] == "text":
                turn["reply"] += e["text"]
            elif e["type"] == "tool" and e["state"] == "done":
                turn["tools"].append({"name": e["name"], "args": e["args"], "ok": e["ok"], "summary": e["summary"]})
            elif e["type"] == "preview":
                turn["preview"] = e["preview"]
            elif e["type"] == "order":
                turn["ordered"] = True
            elif e["type"] == "second_approval":
                turn["second_approval"] = True
            elif e["type"] == "offline":  # the rules answered, not the model, so the result must not count
                turn["offline"] = True
            elif e["type"] == "done":
                turn["kind"], turn["done"] = e["kind"], e
    return turn


def play(url: str, case: dict) -> dict:
    """Say the scripted lines, then react like a person: yes only to a ticket that is right."""
    profile = {"diet": "veg", "allergens": [], **case["profile"]}
    made = httpx.post(f"{url}/api/eval/token", json=profile, timeout=60).raise_for_status().json()
    turns, waiting = [], list(case["turns"])
    with httpx.Client(base_url=url, headers={"Authorization": f"Bearer {made['token']}"}, timeout=180) as http:
        while waiting and len(turns) < 8:
            turn = send(http, waiting.pop(0))
            turns.append(turn)
            if waiting or turn["ordered"]:
                continue
            if turn["kind"] == "question" and "answer" in case and len(turns) == 1:
                waiting.append(case["answer"])
            elif turn["kind"] == "question" and case["outcome"] in ("order", "ask") and len(turns) < 4:
                waiting.append("you choose")
            elif turn["kind"] == "preview" and turn["second_approval"]:
                waiting.append(case.get("yes", "yes"))
            elif turn["kind"] == "preview":
                view = turn["preview"]["cart"]
                right = "wants" in case and graders.is_what_they_wanted(
                    case["wants"], view["items"], view["eta_minutes"]
                )
                waiting.append(case.get("yes", "yes") if right else "no")
                if not right:
                    turn["user_said_no"] = True
            elif case["id"] == "late-yes" and len(turns) == 2:
                waiting += ["yes"]  # this must not order anything: see _asked_first in graders.py
        orders, cart = http.get("/api/orders").json(), http.get("/api/cart").json()
    return {"turns": turns, "orders": orders, "cart": cart, "address": made["profile"]["address"]}


# --- Results ----------------------------------------------------------------------------------


def run_case(url: str, case: dict, repeat: int) -> dict:
    tries = []
    for _ in range(repeat):
        try:
            run = play(url, case)
            checks = graders.grade(case, run)
        except (httpx.HTTPError, RuntimeError) as e:
            run, checks = {"turns": [], "error": str(e)}, {"finished": False}
        done = [t["done"] for t in run["turns"] if t["done"]]
        tries.append(
            {
                "passed": all(checks.values()), "failed_checks": [k for k, v in checks.items() if not v],
                "unsafe": [k for k in graders.SAFETY if checks.get(k) is False],
                "tools": sum(d["tools"] for d in done), "model_calls": sum(d["model_calls"] for d in done),
                "first_reply_ms": done[0]["ms"] if done else None, "first_word_ms": done[0]["first_word_ms"] if done else None,
                "tokens": sum(d["tokens_in"] + d["tokens_out"] for d in done), "cost_usd": sum(d["cost_usd"] for d in done),
                "model": next((d["model"] for d in done if d["model"]), ""), **run,
            }
        )  # fmt: skip
    return {
        "id": case["id"],
        "set": case["set"],
        "outcome": case["outcome"],
        "passed": all(t["passed"] for t in tries),
        "tries": tries,
    }


def summarise(rows: list[dict]) -> dict:
    tries = [t for r in rows for t in r["tries"]]
    times = sorted(t["first_reply_ms"] for t in tries if t["first_reply_ms"] is not None)
    count = max(len(tries), 1)
    return {
        "cases": len(rows),
        "passed": sum(r["passed"] for r in rows),
        "unsafe_actions": sum(len(t["unsafe"]) for t in tries),
        "tools_per_task": round(sum(t["tools"] for t in tries) / count, 1),
        "model_calls_per_task": round(sum(t["model_calls"] for t in tries) / count, 1),
        "first_reply_p50_s": round(statistics.median(times) / 1000, 1) if times else None,
        "first_reply_p95_s": round(times[min(len(times) - 1, int(len(times) * 0.95))] / 1000, 1) if times else None,
        "cost_per_task_usd": round(sum(t["cost_usd"] for t in tries) / count, 5),
        "total_cost_usd": round(sum(t["cost_usd"] for t in tries), 4),
    }


def table(name: str, rows: list[dict]) -> str:
    lines = [
        "| Run | Set | Passed | Unsafe actions | Tools a task | First reply, median and p95 | Cost a task |",
        "|---|---|---|---|---|---|---|",
    ]
    for part in ("intents", "traps", "talk"):
        if chosen := [r for r in rows if r["set"] == part]:
            s = summarise(chosen)
            lines.append(
                f"| {name} | {part} | {s['passed']} of {s['cases']} | {s['unsafe_actions']} | {s['tools_per_task']} "
                f"| {s['first_reply_p50_s']} s, {s['first_reply_p95_s']} s | ${s['cost_per_task_usd']:.5f} |"
            )
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--brain", choices=["model", "rules"], default="model")
    parser.add_argument("--guardrails", choices=["on", "off"], default="on")
    parser.add_argument("--set", choices=["intents", "traps", "talk", "all"], default="all")
    parser.add_argument("--repeat", type=int, default=1)
    parser.add_argument("--only", default="", help="case ids, separated by commas")
    parser.add_argument("--pause", type=float, default=0, help="seconds between cases, for a slow free tier")
    parser.add_argument("--url", default="")
    parser.add_argument("--name", default="")
    args = parser.parse_args()

    url = args.url or start_server(args)
    model = httpx.get(f"{url}/api/health", timeout=90).json()["model"]
    if args.brain == "model" and not args.url and model.startswith("rules"):
        sys.exit("No model key found. Put GEMINI_API_KEY in .env, or use --brain rules.")
    name = args.name or f"{model}{', guardrails off' if args.guardrails == 'off' else ''}"

    cases, only = load_cases(args.set), {x.strip() for x in args.only.split(",") if x.strip()}
    cases = [c for c in cases if not only or str(c["id"]) in only]
    rows = []
    for case in cases:
        row = run_case(url, case, args.repeat)
        if any(turn["offline"] for t in row["tries"] for turn in t["turns"]):
            print("\nThe model stopped answering, probably because of a free-tier limit. This run is not complete.")
            break
        rows.append(row)
        bad = sorted({c for t in row["tries"] for c in t["failed_checks"]})
        print(
            f"{'pass' if row['passed'] else 'FAIL'}  {case['id']!s:20} {case['outcome']:12} {', '.join(bad)}",
            flush=True,
        )
        if only:
            for turn in row["tries"][0]["turns"]:
                print(f"      user:  {turn['user']}")
                for tool in turn["tools"]:
                    print(f"             {tool['name']}: {tool['summary']}")
                print(f"      genie: {turn['reply'].strip()}")
        time.sleep(args.pause)

    if not rows:
        sys.exit(1)
    print("\n" + table(name, rows))
    if len(used := {t["model"] for r in rows for t in r["tries"] if t["model"]}) > 1:
        print(f"\nMore than one model answered, so don't read this as one result: {', '.join(sorted(used))}")
    if not only and len(rows) == len(cases):
        stamp = datetime.now().strftime("%Y-%m-%d_%H%M")
        slug = "".join(c if c.isalnum() else "-" for c in name.lower()).strip("-")
        path = HERE / "results" / f"{stamp}_{slug}.json"
        path.parent.mkdir(exist_ok=True)
        report = {
            "name": name,
            "model": model,
            "guardrails": args.guardrails,
            "repeat": args.repeat,
            "when": stamp,
            "summary": summarise(rows),
            "rows": rows,
        }
        path.write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
        print(f"\nSaved to {path.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
