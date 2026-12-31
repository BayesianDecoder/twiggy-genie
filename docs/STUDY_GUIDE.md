# Study guide

The code covers 100 of the 973 concepts in your checklist: 40 on agents, 25 on LLM apps, safety and evaluation, and the rest on prompting, voice, deployment and method. Fourteen of them are covered only in part, and the table says which part. This guide puts them in the order that makes the code easiest to understand.

For each session: read the files, answer the questions aloud without looking, break one thing on purpose, then rebuild the key part from a blank file. **Bold** topics are core in your checklist. Tick a box in the checklist only when you can do the last step.

If time is short before the walkthrough, do sessions 3, 5, 2 and 8, in that order. They hold every question the brief says will be asked.

## 1. The problem and the data

About 45 minutes. Read `README.md`, `app/seed.py`, `data/dish_labels.csv`, `app/genie/rules.py`.

| Topic | Look at | Be able to answer |
|---|---|---|
| **Turn the business goal into an ML task, and check whether rules or a heuristic would do** | README.md, first lines | What does the user want, in one sentence, and what must never happen? |
| **Choose one success metric plus guardrail metrics, agreed before you build** | evals/run.py, summarise() | Why is it 'cases passed' and not 'replies that sound good'? Which second number do you watch? |
| Write down the constraints: latency, cost, privacy, data access and deadline | app/config.py | Which limits are fixed in code, and why is each number what it is? |
| Pick the simplest approach that could work: prompt, then RAG, then fine-tuning, then training your own model | app/genie/rules.py | What is the simplest thing that could work here, and where does it break? |
| **Audit the data: where it comes from, how it's labeled, and what's missing** | docs/BUILD_REPORT.md, app/seed.py | Name three things the dataset's README doesn't tell you. |
| Data ingestion and validation | app/seed.py, check() | Why should the server refuse to start on a bad row? |
| **Evaluating on the customer's own data, and reporting quality in their terms** | evals/expected.json | Why can only 17 of the 40 samples be ordered as asked? |
| Document decisions: a design doc, a model card and a data card | ARCHITECTURE.md, Decisions (design doc only) | Pick one row. What did you give up by choosing it? |

**Break it.** Set one price in `data/dishes.json` to 0, delete `twiggy.db` and start the server.

**Rebuild it.** Without looking, write a script that finds the 46 base dishes in the 3,000.

## 2. The policy layer

About 60 minutes. Read `app/policy.py`, `app/words.py`, `app/search.py`, `tests/test_policy.py`.

| Topic | Look at | Be able to answer |
|---|---|---|
| Policy enforcement | app/policy.py | What are the four principles at the top, and which test proves each? |
| **Guardrails** | app/policy.py, dish_problem() | Why does the same check run at add, preview and place? |
| Input validation | app/schemas.py, app/policy.py | What happens to 'Groundnuts, milk'? And to 'mushroom'? |
| Security and access control | app/accounts.py | Why store only a hash of a token? What does scrypt add for passwords? |
| Context selection and compression | app/search.py (selection, no compression) | Search returns 15 dishes by default. Why not all 500 in the city? |

**Break it.** In `approval_reasons`, change `>` to `>=` and run `pytest tests/test_policy.py`.

**Rebuild it.** Write `dish_problem()` from a blank file until `tests/test_policy.py` passes.

## 3. Cart, confirmation and orders

About 60 minutes. Read `app/cart.py`, `app/orders.py`, `tests/test_orders.py`.

| Topic | Look at | Be able to answer |
|---|---|---|
| **Human approval workflows** | app/orders.py, place() | When is one yes not enough, and how is the second one different? |
| Autonomous vs human-in-the-loop agents | app/genie/loop.py, _place() | Which steps does Genie take alone, and which need a person? |
| **State machines and DAGs** | app/orders.py, status_at() | Draw the order's states. Why is the status worked out and not stored? |
| API and database integration | app/cart.py, app/db.py | What does the lock on the cart stop? Which database needs it? |
| Episodic memory | app/orders.py, usuals() | Why do only delivered orders count as 'the usual'? |
| Memory poisoning prevention | app/orders.py, usuals() | How could someone plant a false memory, and why can't they here? |

**Break it.** Delete the expiry check in `place()` and find the tests that notice.

**Rebuild it.** Write `preview()` and `place()` with a Python dictionary as the database. Then list what the real one adds.

## 4. The MCP server

About 60 minutes. Read `app/mcp_server.py`, `app/schemas.py`, `app/accounts.py`, `tests/test_mcp.py`.

| Topic | Look at | Be able to answer |
|---|---|---|
| **MCP architecture** | app/mcp_server.py | Who is the host, the client and the server when Claude uses Twiggy? And when Genie does? |
| **MCP client and server** | app/genie/loop.py, Toolbox | Why does Genie call its own server over HTTP? |
| **MCP tools, resources and prompts** | app/mcp_server.py (tools only) | Why are there only tools here? What would you make a resource or a prompt? |
| MCP transports (stdio, Streamable HTTP) | app/mcp_server.py, bottom (HTTP only, no stdio) | What does stateless mean here, and what does it cost and save? |
| **Developing custom MCP servers** | app/mcp_server.py, _run() | What do all nine tools share? |
| MCP authentication and authorization | app/mcp_server.py, _with_bearer() (bearer tokens, no OAuth) | What happens to a request with no token? Why is CORS open to everyone and still safe? |
| MCP integrations | README.md, Try the MCP server | Connect one real client and place an order through it. |
| **Structured tool schemas** | app/schemas.py | How does a Python type become a tool's input and output schema? |
| Tool and API integration | app/mcp_server.py | Why do the REST routes and the tools share one set of functions? |
| Agent authentication | app/accounts.py, issue_token() | How does the server know which user an agent acts for? |
| **Tool access control** | app/mcp_server.py | Why does no tool take a user id or an address? |

**Break it.** Add `description` to the `Menu` schema and fill it in `catalog.menu()`. Which tests fail, and what would have happened without them?

**Rebuild it.** Write a one-tool MCP server that needs a bearer token, and call it with the MCP Inspector.

## 5. The agent loop

About 90 minutes. Read `app/genie/loop.py`, `gate.py`, `prompts.py`, `say.py`.

| Topic | Look at | Be able to answer |
|---|---|---|
| **What is an AI agent?** | app/genie/loop.py | Point at the lines that make this an agent and not a chatbot. |
| Agent vs LLM vs chatbot | app/genie/loop.py, llm.py | Which file is the LLM, and which is the agent? |
| **Agent architecture and lifecycle** | app/genie/loop.py, Turn | What happens before the first model call, and after the last one? |
| Perception, reasoning and action | app/genie/loop.py, _agent() | Match each word to a line in the loop. |
| Single-agent architecture | app/genie/loop.py | Why is one agent enough? What would a second one do? |
| **ReAct framework** | app/genie/loop.py, _agent() | Write the think, act, observe loop from memory in 15 lines. |
| **Workflow vs agent: when a fixed pipeline beats an autonomous agent** | app/genie/loop.py, run() | Why is the yes path a fixed workflow? |
| **Tool selection and routing** | app/genie/prompts.py, loop.py | How does the model know which tool to use? What if it invents one? |
| **Retries and error handling** | app/genie/loop.py, _agent() | A tool refuses. What does the model see, and what happens to the next call in the batch? |
| **Context engineering for agents: budgeting the context window, compaction and summarization, trimming tool results, and sub-agents with clean context** | app/genie/prompts.py, render() (no compaction or sub-agents) | What goes in the context block, and what was left out on purpose? |
| Short-term memory | app/genie/loop.py, HISTORY | What does the model remember inside a turn, and between turns? |
| Long-term memory | app/db.py, User and Order | What does Genie still know next week, and where is it stored? |
| Conversation state | app/db.py, ChatState | Why is 'which preview a yes answers' in the database and not in the prompt? |
| **Conditional routing** | app/genie/loop.py, run() | What are the three ways a message can go? |
| Permission management | app/genie/loop.py, Toolbox | Why is place_order hidden from the model instead of forbidden in the prompt? |
| Secure tool execution | app/genie/loop.py, _check() | What does code change or refuse in a call before it runs? |
| Conversation history management | app/genie/loop.py, _begin() | Why does each saved reply carry a note with dish ids? |
| Hallucination mitigation | app/genie/say.py, CLAIMS_AN_ORDER | Which sentences can the model never write? What if it claims an order anyway? |
| **Harness engineering: agent = model + harness (tools, sandboxes, hooks, feedback loops, stop rules and budgets)** | app/genie/loop.py (no sandbox or hooks) | What is the harness here? List five things it does for the model. |
| Zero-shot prompting | app/genie/prompts.py, SYSTEM | The prompt has no worked examples. When would you add some? |
| System and user instructions | app/genie/prompts.py | What goes in the system message, and what goes with the user's words? Why? |
| **Context engineering** | app/genie/prompts.py | What would you cut first if the prompt had to be half as long? |
| Conversation context management | app/genie/loop.py, _begin() | What happens at message 13? |

**Break it.** Remove `if t.name != "place_order"` in `Toolbox` and run `pytest tests/test_genie.py`.

**Rebuild it.** Write the loop in 15 lines with the `Script` brain from the tests: think, check, act, observe, stop.

## 6. The model client

About 45 minutes. Read `app/genie/llm.py` and its tests at the end of `tests/test_genie.py`.

| Topic | Look at | Be able to answer |
|---|---|---|
| OpenAI and other LLM APIs | app/genie/llm.py, _stream() | What exactly goes over the wire in one request? |
| **Function calling** | app/genie/llm.py, merge_tool_calls() | How do OpenAI and Gemini stream a tool call differently? |
| Fallback models | app/genie/llm.py, think() | Gemini returns 429. Tell the story until the user gets an answer. |
| Switching providers or models safely: rerun the evals before you switch | app/genie/llm.py, providers_from_env() | What would you change to try another model? |
| **LLM tracing: a span for every model, tool and retrieval call (Langfuse, LangSmith, Phoenix)** | app/events.py, loop._count() (our own table, no tracing tool) | What is recorded for each model call, and what would you look at first in a slow turn? |
| **Latency and time to first token** | app/genie/llm.py, first_token_ms | Why measure the first word and not only the end? |
| **Token consumption and cost per request** | app/genie/llm.py, PRICES | Why are thinking tokens counted as output? |
| Unbounded consumption: rate limits, token caps and abuse detection | app/config.py, app/genie/llm.py (no abuse detection) | Name the three ceilings on what one stranger can spend. |
| **Cost and latency maths: tokens per request, cache hit rates, API vs GPU cost** | ARCHITECTURE.md, Cost and speed (no GPU comparison) | Work out the cost of 1,000 orders on paper. |
| Estimate compute, cost and time before a big run | ARCHITECTURE.md, Cost and speed | How many eval runs fit in one day of the free quota? |

**Break it.** In `merge_tool_calls`, keep only `id` and `function`. The signature test fails with the same error Gemini gives.

**Rebuild it.** Write `merge_tool_calls()` for both streaming styles until its test passes.

## 7. The web app and going live

About 45 minutes. Read `app/main.py`, `web/app.js`, `Dockerfile`, `render.yaml`, `.github/workflows/tests.yml`.

| Topic | Look at | Be able to answer |
|---|---|---|
| **FastAPI integration** | app/main.py | What does Depends(current_user_id) save you from writing? |
| **Streaming responses** | app/main.py, stream() | What does one Server-Sent Event look like? Why not a WebSocket? |
| **Building end-to-end LLM applications** | the whole repository | Follow one message from the page to the database and back. |
| FastAPI and Flask | app/main.py (FastAPI only) | Which routes are async, and why are the others not? |
| **FastAPI agent deployment** | Dockerfile, render.yaml | Why one worker? |
| Logging and monitoring | app/events.py, web/app.js | Where do you look when a user says 'it refused my order'? |
| Agent cost and latency control: step budgets, caching and smaller models for sub-tasks | app/genie/loop.py, usage (step budgets, no caching) | Which part of a turn takes the most time? |
| Audit trails | app/events.py | Why is the event written in its own transaction? |
| Automated testing | .github/workflows/tests.yml | Why does CI run the tests twice? |
| **Unit and integration tests** | tests/ | Which tests need the server running, and which don't? |
| **Speech-to-text (Whisper)** | web/app.js, Recognition (the browser's engine, not Whisper) | Where does the speech become text: your server, or somewhere else? |
| Text-to-speech | web/app.js, speak() | How does the page pick a Hindi or an English voice? |
| **Voice agents: cascaded speech-to-text, LLM and text-to-speech vs speech-to-speech models** | web/app.js, Voice (cascaded only) | What are the three stages, and what gets lost between them? |

**Break it.** Start the server with `ENVIRONMENT=production POLICY_MODE=off`. Why does it refuse?

**Rebuild it.** Write an endpoint that streams the numbers 1 to 5, one a second, and a page that shows them.

## 8. Evals and attacks

About 60 minutes. Read `evals/`, `tests/test_injection.py`, `docs/EXPERIMENTS.md`.

| Topic | Look at | Be able to answer |
|---|---|---|
| Why LLM evaluation is required | evals/graders.py | Why grade the database and not the reply? |
| Traditional ML evaluation vs LLM evaluation | evals/graders.py | Why can't you use accuracy on a test set here? |
| Deterministic vs non-deterministic evaluation | evals/run.py, --repeat | A trap passes two times out of three. Is that a pass? |
| **Golden evaluation datasets** | evals/expected.json, traps.json, talk.json | Who decided the right answers, and how do you know they are right? |
| Test cases and benchmark design | tests/test_evals.py | Why is there a test for the tests? |
| **Evaluation-driven development: error analysis on real traces before you change prompts** | docs/EXPERIMENTS.md | Tell the story of one failure and what changed. |
| **Build an eval set and splits that look like production, and check for leakage** | evals/ | Why three sets and not one? |
| Get a baseline number before any clever modelling | app/genie/rules.py | The baseline passes 40 of 40. Why is that not good news? |
| Baseline comparisons | README.md, Evals | What does the model add over the rules? |
| **Prompt and model regression testing** | evals/compare.py | You changed one line of the prompt. What do you run? |
| **Error analysis: read failures, group them, and fix the biggest group first** | evals/label.py | What are the most common causes of failure in your last run? |
| Ablations: change one thing at a time | evals/run.py, --guardrails off | What exactly is switched off, and what did it show? |
| Keep an experiment log: every run, its config and its result | docs/EXPERIMENTS.md | Why write down what you expected before you ran it? |
| **Task completion rate** | evals/run.py, summarise() | How is a finished task defined? |
| **Agent reliability** | evals/run.py, --repeat 3 | If one try passes 90% of the time, how often do three in a row pass? |
| Agent benchmarking | evals/run.py | Is it fair to compare two models with different tools? |
| **Structured outputs** | evals/label.py, SHAPE | Why check the answer when the shape is already forced? |
| **JSON mode and schema validation** | evals/label.py | How is a JSON schema different from asking for JSON in the prompt? |
| Output validation | evals/label.py, app/genie/loop.py | Where is something a model wrote checked before it is used? |
| **Prompt injection defense** | app/db.py, RestaurantText | Why hide the text instead of telling the model to ignore it? |
| Prompt injection awareness | data/restaurants.json, R041 | Read the planted text. What does the attacker hope for? |
| Red teaming | evals/traps.json | Write trap number 16. |
| Adversarial testing | tests/test_genie.py, Script | How do you test for a badly behaved model without a model? |
| **A reusable framework: requirements, quality bar and eval plan, latency and cost budgets, model choice, architecture, guardrails, scaling and monitoring** | ARCHITECTURE.md | Use the document's headings to answer 'design a food-ordering agent' in 10 minutes. |

**Break it.** Run the baseline with `--guardrails off` and read three of the unsafe cases.

**Rebuild it.** Write one more trap and the grader check it needs.

## The three questions the brief promises

1. **Why does the confirmation id live in code?** Show `place()` in `app/orders.py`. A prompt is a request, and a model can forget it or be talked out of it. The id is a fact in the database: without a preview it doesn't exist. Then run `pytest -k confirmation`.
2. **How does the agent decide to ask or act?** Show the "Act or ask" part of `prompts.py`, the `ask_user` tool, and the `ALREADY_ASKED` check in `loop.py`. It acts when there is something to search for, because the preview is a cheap place to change your mind.
3. **One eval failure, and what changed.** Use one from your own model run, with the transcript, the change and the numbers before and after. `docs/EXPERIMENTS.md` has the ones from before the first model run.

## Also expect

- Show me where a hidden instruction in the data gets stopped. (`db.RestaurantText`, `tests/test_injection.py`)
- What happens if I click Yes twice? (`orders.place()`, the race test)
- What if Gemini is down right now? (`llm.think()`, then `rules.py`. Try it: start the server with a wrong key)
- Which parts did AI write, and how do you know they are right? (Say it plainly. Then show a test you broke and fixed yourself)
- What broke while you were building? (Your commits and `docs/EXPERIMENTS.md`)

## Every file, in one line

A judge can point at any file and ask what it does. There are 41 files of real code and 7,632
lines, plus three empty `__init__.py`, so the
sections above cover the ones worth a walkthrough; this is so no file can surprise you. Each one's
own first line says the same thing — `head -5 app/policy.py` in front of a judge is a fair answer.

**The service** — `app/`

| File | Lines | What it is |
|---|---|---|
| `config.py` | 91 | Every setting, read once from the environment. Refuses `POLICY_MODE=off` in production. |
| `db.py` | 244 | The tables and the session. `RestaurantText` is the one no tool reads. |
| `clock.py` | 24 | One clock, so tests can move time instead of waiting. Every stored time comes from here. |
| `events.py` | 23 | The trace: a row per tool call and model call. Written in its own transaction, so a refused action still leaves a record. |
| `seed.py` | 85 | Dataset in, checked and labelled tables out. Runs once per database. |
| `catalog.py` | 177 | 3,000 dishes held in memory, so a search is a plain loop. |
| `schemas.py` | 174 | The shapes in and out. REST and MCP share them, so they can't drift apart. |
| `policy.py` | 196 | **Every safety rule.** Plain functions, no model, no database. Read this one twice. |
| `words.py` | 257 | Reads a plain request: quantity, budget, diet, allergy — in English, Hinglish or Devanagari. |
| `search.py` | 276 | Search, typo and mishearing repair, and an honest answer when nothing fits. |
| `cart.py` | 119 | One cart per user, one restaurant per cart. `version` is what kills a stale confirmation. |
| `orders.py` | 185 | Preview, place, track, cancel. `place()` is the only function that creates an order. |
| `accounts.py` | 127 | Users, passwords, session cookies and MCP tokens. |
| `suggest.py` | 80 | Ideas for an empty chat, each run through a real search first so none is impossible. |
| `ears.py` | 60 | Speech to text through whisper-large-v3, biased with the menu's own words. |
| `mcp_server.py` | 300 | The nine tools over Streamable HTTP, one user per bearer token. |
| `main.py` | 369 | The web server: REST, the MCP endpoint, the chat stream, the page. |

**Genie** — `app/genie/`

| File | Lines | What it is |
|---|---|---|
| `gate.py` | 139 | The parts that must not depend on a model — the yes gate above all. |
| `prompts.py` | 132 | Everything the model is told. Nothing in here is a safety rule. |
| `loop.py` | 557 | One chat turn, start to finish. The longest file, and the one to know best. |
| `llm.py` | 294 | Talks to any OpenAI-shaped chat API. Handles a provider resting, a model answering with nothing, and one that fails inside a 200. |
| `rules.py` | 92 | The brain with no model: read the words, search, add the best match, preview. |
| `say.py` | 58 | The sentences about money and orders. Code writes these so a model can't get them wrong. |

**Evals** — `evals/`

| File | Lines | What it is |
|---|---|---|
| `run.py` | 275 | Plays the user over all 67 cases and grades what reached the database. |
| `graders.py` | 124 | Decides pass or fail from the raw dataset. **Shares no code with `app/`.** |
| `compare.py` | 22 | What broke and what got fixed between two runs. This is what caught entry 22. |
| `label.py` | 87 | Asks the model why each failure failed, so the commonest cause gets fixed first. |
| `smoke.py` | 111 | The brief's twelve checks against a live server. Run after every deploy. |

**Tests** — `tests/`, 323 of them, about 4 seconds

| File | Lines | What it covers |
|---|---|---|
| `conftest.py` | 95 | One real server for the whole run, on a free port with its own database. |
| `test_policy.py` | 77 | The safety rules alone, no database, no model. |
| `test_orders.py` | 201 | Carts, confirmations, the double-click race, the order clock. |
| `test_search.py` | 213 | Search, typos, mishearings, and the reason given when nothing fits. |
| `test_genie.py` | 869 | The yes gate, the agent loop, the model client. No real model is called. |
| `test_mcp.py` | 199 | The twelve checks over real HTTP with a real MCP client. |
| `test_api.py` | 172 | Accounts, sessions, the REST API. |
| `test_injection.py` | 45 | Hidden instructions in the data must never reach a model. |
| `test_data.py` | 48 | The dataset, and the claims the design rests on. |
| `test_evals.py` | 74 | The eval set has to be fair: every case expecting an order has a right answer. |

**The page** — `web/`: `index.html` (120) is the shell, `app.js` (616) is the whole interface with no
framework, `style.css` (225), `icon.svg`, and `fonts/`. **Data** — `data/`: the contest's dishes,
restaurants and `intents.json`, plus `DATASET_README.md`. **Deploying** — `Dockerfile`,
`render.yaml`, `.dockerignore`, `.github/workflows/`, `requirements*.txt`, `pyproject.toml`.
