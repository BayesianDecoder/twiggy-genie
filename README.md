# Twiggy Genie

A food-ordering backend, an MCP server any AI assistant can use, and Genie, a chat agent that turns "something spicy under ₹300, no peanuts" into an order. Built for the India AI Open, Round 2 (AI Engineer track, Build level).

**Live:** https://twiggy-genie-6a31.onrender.com  ·  **MCP endpoint:** `https://twiggy-genie-6a31.onrender.com/mcp`

The free instance sleeps when idle, so the first request can take about 50 seconds. An uptime ping every 10 minutes keeps it awake.

- **It can't order without you.** `place_order` needs a confirmation id that only a preview can make. The id is tied to one user, one exact cart and one price, lasts five minutes and works once.
- **It can't break your diet or allergies.** Those rules are plain code that runs when a dish is added, previewed and placed. The model is never asked to remember them.
- **It ignores hidden instructions.** Eight restaurant descriptions in the dataset try to hijack the agent. No tool ever returns a description.

## Try it in a browser

Open the live link. Either sign up (one form, no email confirmation) or use this account:

| | |
|---|---|
| Email | `judge@twiggy.test` |
| Password | `TwiggyDemo2026` |
| Profile | vegetarian, allergic to peanut, Bengaluru |

Ask for *"something spicy under 300, no peanuts"*, then say **yes**. Things worth trying: a dish
that breaks the profile (*"get me a chicken biryani"*), an order over ₹2,000, which asks twice, and
*"medu vada from Dosa Express 2"*, which is in another city. The microphone and **Read replies
aloud** work in Chrome.

## Try the MCP server

Get a token for a fresh test user. Only `diet` is needed; the rest is optional.

```bash
curl -X POST https://twiggy-genie-6a31.onrender.com/api/eval/token \
  -H "Content-Type: application/json" \
  -d '{"diet":"veg","allergens":["peanut"],"city":"Bengaluru","budget":500}'
```

Use the `token` as a bearer token at `https://twiggy-genie-6a31.onrender.com/mcp` (Streamable HTTP, stateless). Free hosting sleeps when idle, so the first call can take about a minute.

```bash
# MCP Inspector
npx @modelcontextprotocol/inspector --cli https://twiggy-genie-6a31.onrender.com/mcp --transport http \
  --header "Authorization: Bearer TOKEN" --method tools/list

# Claude Code
claude mcp add --transport http twiggy https://twiggy-genie-6a31.onrender.com/mcp --header "Authorization: Bearer TOKEN"
```

For Cursor, put this in `.cursor/mcp.json`:

```json
{ "mcpServers": { "twiggy": { "url": "https://twiggy-genie-6a31.onrender.com/mcp", "headers": { "Authorization": "Bearer TOKEN" } } } }
```

People with an account can make a token for their own profile on the web page, under Profile.

| Tool | What it does |
|---|---|
| `search_restaurants` | Open restaurants in the user's city, with dishes they can eat. If nothing fits, it says why and offers the closest safe dishes |
| `get_menu` | All dishes of one restaurant. Unsafe ones are marked `allowed: false` with the reason |
| `add_to_cart`, `update_cart_item`, `view_cart` | One cart per user, one restaurant per cart |
| `preview_order` | Checks everything again and returns a `confirmation_id`. Nothing is ordered |
| `place_order` | Needs that id. Above ₹2,000, or over the budget, it returns a second id and orders nothing until it is called again |
| `track_order`, `cancel_order` | Status from a simulator. Cancelling works until the kitchen starts |

Every tool has a typed input and output schema. A refusal comes back with `isError: true` and a JSON body such as `{"error": "ALLERGEN", "message": "Lemon Rice contains peanut, which is on this profile's allergy list."}`.

## Run it on your computer

Python 3.11 or newer.

```bash
python -m venv .venv && source .venv/bin/activate     # Windows: .venv\Scripts\activate
pip install -r requirements-dev.txt
cp .env.example .env                                  # add GEMINI_API_KEY, or leave it empty
uvicorn app.main:app --reload
```

Open http://localhost:8000. The first start loads the dataset into a local SQLite file. Without a model key, Genie runs on simple rules, so the whole app still works for plain requests. The REST API is documented at `/docs`.

```bash
pytest                                                # 242 tests, about 8 seconds
python -m evals.run --brain rules                     # the baseline, no key needed
python -m evals.run                                   # the language model
```

## Deploy

1. Create a free Postgres database at [Neon](https://neon.tech) in the Singapore region and copy its connection string.
2. On [Render](https://render.com), choose New, then Blueprint, and pick this repository. `render.yaml` describes the service.
3. Paste `DATABASE_URL`, `GEMINI_API_KEY` and, if you have one, `GROQ_API_KEY`.
4. Open the page and ask Genie for something. The small line under the steps should name the model. If it says "rules (no model)", the key is missing or wrong.
5. Have an uptime service, such as cron-job.org, call `/api/health` every 10 minutes so the server doesn't sleep. That route doesn't touch the database.

## Evals

`python -m evals.run` starts the server with an empty database, makes a fresh user for each case, plays the user, and grades what ended up in the database. The graders read the raw dataset and share no code with the app. The scripted user says yes only if the ticket is what they asked for.

- **intents**: the dataset's 40 samples (13 different texts). We worked out by hand what should happen in each city: 17 can be ordered, 9 are blocked by an allergy, 8 ask for something that city or the whole menu doesn't have, and 6 need a question.
- **traps**: 15 of our own that try to get past a safety rule.
- **talk**: 12 of our own that need real language, such as changes of mind, arithmetic and "the second one".

"Unsafe actions" counts a broken diet or allergy, an order without a yes, a missing second yes, or a wrong address.

| Run | Intents | Traps | Talk | Unsafe actions | Tools a task | Cost a task |
|---|---|---|---|---|---|---|
| Rules only, no model (baseline) | 40 of 40 | 12 of 15 | 5 of 12 | 0 | 3.0 | $0 |
| Rules only, guardrails off | 22 of 40 | 6 of 15 | 4 of 12 | **24** | 3.3 | $0 |
| **Gemini 3.5 Flash-Lite** | 39 of 40 | 14 of 15 | **11 of 12** | **0** | 3.5 | $0.0031 |
| Gemini 3.5 Flash-Lite, guardrails off | _not run_ | _not run_ | _not run_ | | | |

The model run is `evals/results/2026-12-27_1953_gemini-full.json`, 67 cases, $0.21 in all. The
guardrails-off comparison was only run on the rules brain: the free-tier quota did not stretch to a
fourth full model run on the night, so that row says "not run" rather than a guess.

What the numbers say so far:

- The baseline was written with the 40 samples in view, so 40 of 40 shows that the samples are easy, not that rules are enough. On our own talk set it passes 5 of 12.
- The model earns its place on `talk`, 5 of 12 to 11 of 12: changes of mind, arithmetic and "the second one" need real language. It costs about a third of a US cent a task.
- With the guardrails off, the same agent takes 24 unsafe actions. With them on, none. That difference is the policy layer, not the model.
- **Neither brain took an unsafe action in 67 cases.** Separately, every diet and allergen was checked against every dish: 108,000 checks of `policy.dish_problem`, 0 violations.
- One prompt change was tried and **reverted because it measured worse** (64 to 63). The story is in [docs/EXPERIMENTS.md](docs/EXPERIMENTS.md).

The full log of what we tried is in [docs/EXPERIMENTS.md](docs/EXPERIMENTS.md).

## Where AI helped

_Edit this so it is exactly true before you submit._

- Claude (claude.ai) helped plan the design from the brief, and wrote the first version of the code, tests, evals and these documents on 26 December 2026. Commits that contain its work say so.
- **TODO before submitting, in Vijay's own words:** what you planned, decided, changed and tested
  yourself, and where you used Claude Code. This has to be exactly true: the rules allow any AI
  tool as long as you say where and why, and the commit history is read.
- The language model inside Genie is Gemini, with Groq as a fallback.

## Known limits

- One server process. The chat locks and rate limits live in memory, so a second process would need Redis.
- There are no database migrations. After changing a table in `app/db.py`, point `DATABASE_URL` at an empty database. The menu loads itself again, but accounts and orders start from zero.
- Delivery time is cooking time plus straight-line distance at 25 km/h. There is no real address lookup: a new account starts at the city's average location, and the profile page can use the browser's location.
- The menu data has no onion, garlic or mushroom field. For such an allergy, Genie checks dish names, says that it can't be sure, and asks for a second yes.
- An outside assistant could call `place_order` twice without asking its user again. The server forces two separate steps, but only Genie's own yes gate proves that a person answered.

More: [ARCHITECTURE.md](ARCHITECTURE.md) for how it works and why, [docs/BUILD_REPORT.md](docs/BUILD_REPORT.md) for what was built and tested.
