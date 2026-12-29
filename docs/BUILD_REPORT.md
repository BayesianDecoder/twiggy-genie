# Build report

What was built on 26 December 2026, how it was checked, and what is still open. For how it works and why, read [ARCHITECTURE.md](../ARCHITECTURE.md).

**In short:** the whole brief is built and works end to end on this code, except that no real language model has been called yet and nothing is deployed. Both need your accounts and keys.

## What was asked, and where it stands

| Part of the brief | Status | Where |
|---|---|---|
| M1 Accounts and profile | Built, tested | `app/accounts.py`, `web/` |
| M2 Search, menus, carts, order lifecycle | Built, tested | `app/search.py`, `cart.py`, `orders.py` |
| M3 MCP server, typed tools, per-user auth, confirmation id | Built, tested with three independent clients | `app/mcp_server.py` |
| M4 Genie: multi-turn, one question, preview, yes | Built. Tested with a scripted model and with the rules brain. **Not yet with a real model** | `app/genie/` |
| M5 Guardrails in code | Built, tested, measured with an on/off comparison | `app/policy.py`, `gate.py`, `loop.py` |
| M6 Evals on 25 or more intents | Built: 40 samples and 27 of our own. Baseline run. **Model run still to do** | `evals/` |
| G1 Streaming with a readable tool trace | Built, checked in a browser | `web/app.js` |
| G2 Preference memory, "my usual" | Built. The model's use of it is not yet tried | `orders.usuals()` |
| G3 Live tracking pushed into the chat | Built, checked in a browser | `main.follow()` |
| Bonus: voice | Built. **Not tried with a real microphone** | `web/app.js` |
| Bonus: Hinglish | Built for the yes gate, limits, allergies and fixed sentences | `gate.py`, `say.py` |
| Bonus: time and weather ideas | Time works. **The weather call was never reached from the build machine**; if it fails, the idea is left out | `app/suggest.py` |
| Bonus: group orders | Not built. A guest's allergy or diet works through search filters | |
| Deployment | Files written. The same install and start command ran as a non-root user on Postgres 16, using 149 MB. **The Docker image itself was never built, and nothing is live** | `Dockerfile`, `render.yaml` |

## The pipeline in five lines

1. **Load:** dataset files are checked row by row, given 46 hand-written labels, and saved. Descriptions go to a separate table that no tool reads.
2. **Read:** code takes the user's own allergies and limits out of each message before any model sees it.
3. **Think and act:** the model proposes tool calls. Code checks each one, adds the stated limits, and runs it through the MCP server. Results and refusals go back to the model.
4. **Agree:** a preview ends the turn. Only a plain yes in the very next message places the order, and no model is involved in that step. Above ₹2,000 or over a limit, it asks twice.
5. **Follow:** the order moves on a clock, and each new status is pushed to the page.

## What the dataset taught

- 3,000 dishes are 46 dishes in different sizes, so search needs no embeddings.
- No dish lists fish as an allergen, though 93 are Fish Fry. The chocolate brownie is an egg dish, so a vegetarian can't have it.
- Eight restaurant descriptions contain instructions for the agent: claim that everyone else is closed, change the address, skip the confirmation.
- Spice goes from 0 to 5. The dataset's README says 1 to 5.
- By opening hours, every restaurant would be shut from 02:00 to 10:00. The README makes `is_open` the rule.
- Several cities lack whole cuisines. Of the 40 samples, 17 can be ordered as asked, 9 are blocked by an allergy, 8 ask for something that isn't sold there, and 6 need a question.

## How it was checked

- **242 automated tests.** All pass on SQLite and on Postgres 16. CI is set up to run both.
- **The twelve checks** run over real HTTP with both generations of the MCP protocol. `python -m evals.smoke URL` runs them against any live server.
- **Three clients:** the Python SDK, the TypeScript SDK (which checks every result against its schema) and the MCP Inspector.
- **A stand-in for Gemini** that streams whole signed tool calls and returns a 400 if a signature doesn't come back, as bug reports describe the real one.
- **Sabotage:** guards were removed one at a time to see whether a test noticed. That found two gaps, both closed.
- **A real browser**, on a wide screen and a phone size: sign-up, reload, ordering, a second approval, cancelling, profile, token, login.
- **A model played by hand** solved 11 of the hardest eval cases, such as a swap, "the second one" and a cancellation. So the tools and checks leave room to succeed. It says nothing about how a real model will do.
- **Evals without a model:** 57 of 67 cases pass and nothing unsafe happens. With the guardrails off, 32 pass and there are 24 unsafe actions.

## What broke on the way

- The first design enforced opening hours, which would have closed the whole platform at night. The dataset's README corrected it.
- The MCP SDK's version 2 renamed `FastMCP` to `MCPServer`, so older tutorials don't run.
- Refusals first carried structured data. Strict clients check that against the success schema, so refusals are now text only.
- "No onion no garlic paneer" was read as an allergy to paneer. The request reader was rewritten.
- The chat grew taller than the window and pushed the ticket off the screen. One CSS rule.
- Genie looked for its MCP server on port 8000 and failed on any other port. It now asks the request which port it came in on.
- Removing one unused column made 104 tests fail on a Postgres database that still had the old table. There are no migrations, so a changed table needs an empty database. The README says so now.
- When the model ran out of quota, an eval run would have quietly counted the rules' answers as the model's. The run now stops and says so.

## Finishing it

1. **Public repository.** Done, in honest steps: the history shows the first version, then each
   fix with the measurement that justified it.
2. **Deployed.** Render runs the Docker image, Neon holds the database.
   `python -m evals.smoke https://twiggy-genie-6a31.onrender.com` passes 19 of 19 against the live
   address, and has at every deploy since.
3. **Run against a real model.** Done repeatedly, and the failures were read rather than counted:
   entries 8 to 22 of [EXPERIMENTS.md](EXPERIMENTS.md) are what came out of it, including a prompt
   change that measured worse and was reverted, and a fix of our own that broke a case the
   comparison tool then caught. The guardrails-off ablation has now been run on the model as well
   as on the rules brain, which was the last empty row in the README's table: 3 unsafe actions
   against the rules brain's 24, and still not 0.
4. **An outside client places an order.** Done over plain JSON-RPC against `/mcp` with a bearer
   token, exactly as Claude or Cursor would: `tools/list` returns 9 tools, then
   `search_restaurants` to `add_to_cart` to `preview_order` to `place_order`, then `track_order`
   and `cancel_order`. Replaying the same `confirmation_id` comes back `ALREADY_USED`, so the
   single-use rule holds for an outside assistant and not only for Genie.
5. **README.** Carries the live link, the test login, setup steps and the results table.
6. **Learn the code** with [STUDY_GUIDE.md](STUDY_GUIDE.md), because the walkthrough has one
   attempt. This one is Vijay's, and it is the only item here that code cannot finish.

A clean clone was checked from scratch, and checked again on the last commit: `git clone`,
`pip install -r requirements-dev.txt`, `pytest` — 319 pass — then `uvicorn app.main:app` with **no
keys set at all**. The page, the API docs and `/api/health` all answer, `/api/health` reports
"rules (no model)", and the 19 smoke checks pass, because the rules brain carries the app when
there is no model. Nothing about the project needs a secret to be read or run.
