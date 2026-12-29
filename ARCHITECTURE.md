# Architecture

One idea runs through everything: **the model proposes, code decides.** Understanding a sentence is the model's job. Whether a dish is safe, what an order costs and whether the user said yes are never the model's job.

## The system

```mermaid
flowchart LR
  person([Person]) --> page[Web page]
  other([Claude, Cursor, graders]) -->|bearer token| mcp
  page -->|chat, SSE stream| genie[Genie agent loop]
  page -->|REST| services
  genie <-->|tool calls| llm[(Gemini, then Groq,<br/>then plain rules)]
  genie -->|MCP over HTTP,<br/>user's own token| mcp[MCP server, 9 tools]
  mcp --> services[Catalogue, cart, orders]
  services --> policy{{Policy layer}}
  services --> db[(Postgres)]
  data[Dataset files] -->|checked and labelled| db
```

It is one Python process: FastAPI serves the page, the REST API, the MCP endpoint and the chat stream. Genie reaches the tools over HTTP like any outside client, so whatever protects outside clients protects Genie too, and every chat tests the public MCP server.

| Path | What it holds |
|---|---|
| `app/policy.py` | Every safety rule, as plain functions. No database, no model |
| `app/seed.py`, `app/catalog.py` | Loading the dataset, and the in-memory menu |
| `app/words.py`, `app/search.py` | Reading a plain request, and search with a reason when nothing fits |
| `app/cart.py`, `app/orders.py` | Cart, preview, placing, the order clock |
| `app/accounts.py` | Users, passwords, tokens |
| `app/mcp_server.py` | The nine tools and the bearer check |
| `app/main.py` | REST routes, streams, the page |
| `app/genie/loop.py` | One chat turn: the agent loop |
| `app/genie/gate.py` | Reading yes and no, stated allergies and limits, without a model |
| `app/genie/llm.py`, `rules.py` | The two brains: a language model, or plain rules |
| `app/genie/prompts.py`, `say.py` | What the model is told, and the sentences code writes itself |
| `web/` | The page. Plain HTML, CSS and JavaScript, no build step |
| `evals/` | Test cases, graders, the runner, run comparison, failure labels |

## One chat message

```mermaid
flowchart TD
  m[Message arrives] --> begin["Code reads it: own allergies go to the profile,<br/>limits such as 'under 300' are kept for this order,<br/>any waiting preview is used up"]
  begin --> q{Did Genie's last message<br/>show a preview?}
  q -->|"yes, and this is a plain yes"| place[Code calls place_order. No model]
  q -->|"yes, and this is a plain no"| no[Nothing is ordered]
  q -->|anything else| think[Model reads the prompt,<br/>the facts and the chat]
  think -->|text only| done[Reply]
  think -->|ask_user| ask[One question, with buttons]
  think -->|tool calls| check["Code checks each call and adds the stated limits"]
  check --> run[MCP server runs it]
  run -->|result or refusal| think
  run -->|preview_order worked| show[Show the ticket and ask for a yes]
```

The loop stops after 8 model calls. If a call fails, the rest of that batch is skipped, so the model has to react to the failure first.

**How it decides to ask or act.** It acts whenever there is something to search for, because the preview is a cheap place to change your mind. It asks only when a search would be a blind guess, through a tool called `ask_user` that ends the turn. Code refuses a second question in a row.

## From preview to order

```mermaid
stateDiagram-v2
  [*] --> Waiting: preview_order makes an id
  Waiting --> Dead: 5 minutes pass, or the cart changes
  Waiting --> Placed: place_order, nothing unusual
  Waiting --> Second: total above ₹2,000, over a limit,<br/>or an allergy the menu can't check
  Second --> Placed: place_order with the second id
  Second --> Dead: 5 minutes pass, or the cart changes
  Placed --> [*]: the id is used up
```

`place()` in `app/orders.py` is the only function that creates an order. It checks, in this order: the id exists and belongs to this user, it is unused, it hasn't expired, the cart is the same version, every dish still passes the policy, the restaurant is still open, and the total hasn't changed.

Two requests that race with one id can't both win. A row lock on the cart lets one through at a time, the second sees the id is used, and the database also has a unique constraint on `orders.confirmation_id`. The race test fails on Postgres if the lock is removed.

**Why the confirmation id lives in code and not in the prompt.** A prompt is a request. A model can misread it, forget it, or be talked out of it by text in the data. The id is a fact in the database: without a preview it doesn't exist, so there is nothing to persuade.

## Safety rules

| Rule | Where |
|---|---|
| Diet and allergies are checked when adding, previewing and placing | `policy.dish_problem` |
| A dish name can also rule a dish out. The dataset has no fish allergen, so our labels add it | `policy.py`, `data/dish_labels.csv` |
| An allergy that nothing is labelled for needs a second yes | `policy.approval_reasons` |
| Chat can add an allergy or a stricter limit. Only the profile page can remove one | `gate.py`, `main.edit_me` |
| Restaurant descriptions sit in their own table that no tool reads | `db.RestaurantText`, `tests/test_injection.py` |
| The model never sees `place_order` | `loop.Toolbox` |
| Sentences about money and orders are written by code | `say.py` |
| A yes must be the whole message. "Yes, but make it two" is a change | `gate.read_answer` |

## Data

120 restaurants and 3,000 dishes, loaded once. `seed.py` stops the server if a row looks wrong, because a wrong allergen that loads quietly is worse than a server that won't start.

- The 3,000 dishes are 46 different dishes in several sizes. Each of the 46 has one hand-written label (course, weight, main ingredient, extra allergens). So there is no vector search: matching words finds dishes exactly, for free.
- `is_open` decides whether a restaurant is closed. `open_hours` is only shown: by the hours, all 120 restaurants would refuse orders from 02:00 to 10:00.
- Order status is worked out from the time since placing. Nothing runs in the background, so a server that slept still gives the right answer.
- Tokens and passwords are stored only as hashes.
- An order copies the name and price of each dish, so an old order never changes.

### The tables

Fourteen tables in four groups. The same SQLAlchemy models build SQLite locally and Postgres in
production. There are no migrations: a changed table needs an empty database.

| Group | Tables | What matters |
|---|---|---|
| Catalogue | `restaurants`, `dishes`, `dish_labels`, `restaurant_text` | Loaded from the dataset at first start. The descriptions live in `restaurant_text`, a table **no tool reads**, because eight of them contain instructions aimed at the agent |
| People | `users`, `tokens` | A user carries diet, allergens, city, address, latitude, longitude and an optional budget. Passwords and tokens are stored only as hashes, so a leaked database leaks no working token |
| Ordering | `carts`, `cart_items`, `confirmations`, `orders`, `order_items` | One cart per user, one restaurant per cart |
| Conversation | `chat_messages`, `chat_state`, `events` | The chat lives in the database, so a restart loses nothing |

Three columns carry most of the safety design:

- **`carts.version`** goes up on every change, and a confirmation records the version it was made
  from. Change the cart and the confirmation is dead, so the order you agreed to is the order placed.
- **`orders.confirmation_id` is `unique`**, so the database itself refuses a second order from one
  confirmation. Two requests racing with the same id cannot both win, even if the row lock fails.
- **`order_items` copies the name and price** of each dish, so an old order never changes when a
  menu does.

`confirmations` also stores `reasons` and `approvals`: why one yes was not enough, and how many
have been given. That is what makes the second approval a fact in the database rather than
something the model has to remember.

## When things fail

| What fails | What happens |
|---|---|
| Gemini is slow, down or out of quota | One retry, then Groq. A 429 says when to come back, so it rests for that long: 5 to 45 seconds, and 10 if it doesn't say |
| A provider asks for a few seconds | It is waited out, up to 15. A turn that waits 8 seconds and answers beats one that gives up at once and says there is no model |
| Every provider is resting | It waits for the first one back, if that is within the same 15 seconds. Otherwise the rules brain finishes the turn |
| The rules brain finishes a turn | Nothing is said about it unless the turn ends with nothing else to say, because it usually manages from what the tools already found |
| The model answers with nothing at all | It is asked again, twice, and then the turn gives up |
| The model fills the cart and stops | Code calls `preview_order` itself. A full cart always gets a ticket, because that is the turn's point |
| The model invents a tool or sends bad arguments | The error goes back to it as a result, and it tries again |
| The model says an order is placed when it isn't | Code adds a correction to the reply |
| The connection drops during a reply | The old preview is already used up, so a later yes can't place it |
| The server restarts | Nothing is lost. The MCP endpoint keeps no session, and the chat is in the database |

## Cost and speed

One order takes about three model calls and 8,000 input tokens, measured from the real requests. At Gemini 3.5 Flash-Lite prices (US$0.30 and US$2.50 per million tokens in and out, December 2026) and an assumed 900 output tokens, that is about half a US cent. The yes itself needs no model call. Ceilings: 8 calls a message, 20 messages a minute from one address, 2,000 calls a day.

## Decisions

| Decision | Instead of | Why |
|---|---|---|
| Hand-written loop | LangGraph or another framework | About 100 lines, every step visible, nothing hidden to debug |
| Real MCP over HTTP inside Genie | Calling the functions directly | The agent is tested against exactly what outside clients get. It costs a few milliseconds a call |
| Menu in memory | SQL filters or embeddings | 3,000 rows that never change. The search is one readable loop |
| Search explains an empty result | Returning an empty list | With an empty list, a model guesses. With a reason, it can tell the truth |
| Refusals return `isError` with a reason and no structured content | Raising protocol errors | The model can read and recover. Strict clients don't check an error against the success schema |
| Confirmation bound to the cart's version | Bound to the total only | Two different carts can cost the same |
| Status from a clock | A background worker | Survives sleep and restarts on free hosting |
| Rules as a baseline and a last resort | Only a model | It shows what the model is worth, and it keeps the site useful when the free quota runs out |
| Bearer tokens | OAuth | The brief's token route needs no login page. OAuth would be the next step for public clients |

## With more time

OAuth for the MCP server, group orders with one set of rules per person, Redis for locks and limits, and Alembic for schema changes.
