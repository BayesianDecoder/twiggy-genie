# Twiggy Genie

A food-ordering API, an MCP server and a chat agent (Genie) in one FastAPI app. Contest entry by Vijay, who has to explain every file in a recorded walkthrough.

Read `ARCHITECTURE.md` first, then `docs/BUILD_REPORT.md` for what is done, tested and still open.

## Commands

```bash
pip install -r requirements-dev.txt
uvicorn app.main:app --reload            # http://localhost:8000
pytest                                   # all tests, about 8 seconds
pytest -k gate                           # one topic
ruff check . && ruff format .
python -m evals.run --brain rules        # baseline, no key
python -m evals.run --set intents        # language model, needs GEMINI_API_KEY in .env
python -m evals.run --only 5,swap        # a few cases, with the conversation printed
python -m evals.compare A.json B.json    # what broke and what got fixed
```

## Rules for changes

- The model proposes, code decides. Never move a safety rule into the prompt, and never give the model `place_order`.
- `orders.place()` is the only place that creates an order.
- No tool or prompt may return a restaurant description. They contain prompt injections. `tests/test_injection.py` guards this.
- Chat can only tighten a rule. Loosening belongs to the profile page.
- `evals/graders.py` shares no code with `app/`.
- Keep the dataset's ids, the tool names and `POST /api/eval/token` as they are. The contest's hidden tests use them.
- After a change to the prompt, a tool or the model: run the evals, compare with the last run, and add a line to `docs/EXPERIMENTS.md`. Never write a number that didn't come from a run.
- There are no migrations. A change to a table in `app/db.py` needs an empty database: delete `twiggy.db` here, and on Neon make a new one. Warn Vijay before a change that would do this to the live site.
- Plain Python, no new framework. Vijay must be able to explain each line.
- Never commit `.env`. Commits that contain Claude's work carry a `Co-Authored-By: Claude <noreply@anthropic.com>` line.
