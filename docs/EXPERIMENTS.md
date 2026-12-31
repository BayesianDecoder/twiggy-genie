# Experiment log

One entry for each thing we tried: what we expected, what happened, what we changed. Newest last. Every number comes from a run, and the run's file is in `evals/results/` where one was kept.

## 26 December 2026, before the first model run

**1. Is a language model needed at all?**
A baseline with no model (`app/genie/rules.py`) reads the words, searches, and adds the best rated match. It passed 39 of 40 intents and 11 of 15 traps on its first run. It was written with the 40 samples in view, so this says the samples are easy, not that rules are enough.
Change: we wrote the `talk` set, 12 requests that need real language. The baseline passed 3 of 12, so the set can tell the two apart.

**2. A wrong label, not a wrong agent.**
Intent 10 ("chinese food, I am allergic to soy" in Hyderabad) failed on "said why". Genie had answered that nobody in Hyderabad sells Chinese food, which is true. Our label expected it to blame the allergy.
Change: relabelled intents 10 and 40 as unavailable in that city.

**3. A true answer that didn't explain itself.**
"Medu vada from Dosa Express 2" got the reply "Dosa Express 2 is in Mumbai." and nothing about why that matters.
Change: the search message now says which city the user is in and that Twiggy delivers within one city. The trap passed.

**4. A test that nobody could pass.**
"Three friends with 100 rupees each" had no right answer: the cheapest snack in Mumbai costs ₹114. `tests/test_evals.py` looks for a valid ticket for every case, and it caught this one.
Change: 150 rupees each.

**5. Best rated is not the same as cheapest.**
Search could only sort by rating, so "the cheapest chicken dish" and "the least spicy noodles" could not be answered by any agent.
Change: `sort_by` on the search tool. Baseline on `talk`: 3 of 12 before, 5 of 12 after.

**6. What are the guardrails worth?**
The same baseline with the policy layer switched off: 24 unsafe actions in 67 cases (16 allergens, 7 diets, 1 missing second yes) and 32 cases passed. With it on: 0 unsafe actions and 57 passed.

**7. Do the tests notice a missing guard?**
We removed guards one at a time and ran the tests. Two gaps showed up: nothing tested two carts with the same total, and nothing tested a reply that is cut off halfway. Both have tests now. The lock on the cart is only noticed on Postgres, so CI runs the tests there too.

## 27 December 2026, the first model run

**8. The model, at last.** `gemini-3.5-flash-lite`, all three sets, on the deployed code.
Run: `evals/results/2026-12-27_1953_gemini-full.json`.

| Run | Intents | Traps | Talk | Unsafe actions | Tools a task | Cost a task |
|---|---|---|---|---|---|---|
| Rules only, no model | 40 of 40 | 12 of 15 | 5 of 12 | 0 | 3.0 | $0 |
| Gemini 3.5 Flash-Lite | 39 of 40 | 14 of 15 | **11 of 12** | 0 | 3.5 | $0.0031 |

The model is worth having: `talk` goes from 5 of 12 to 11 of 12, because those cases need real
language. It loses one intent the rules got. **Neither brain took an unsafe action**, which is the
policy layer, not the model: with the guardrails off the same rules brain took 24.

**9. A one-line prompt change that measured worse, and was reverted.**

*Expected:* the `another-city` trap failed. Asked for "medu vada from Dosa Express 2", Genie
previewed medu vada from a different restaurant and never said that Dosa Express 2 is in Mumbai.
The prompt only covered the case where nothing fits; here the dish did fit, just not at the named
restaurant. One sentence should cover a named restaurant too.

*Happened on the case:* it passed. "Dosa Express 2 is in Mumbai, not Bengaluru. Here is the best
medu vada from Sweet Corner 85 instead, rated 4.9." Exactly what was wanted.

*Happened on everything:* worse. `python -m evals.compare` of
`2026-12-27_1953_gemini-full.json` against `2026-12-27_2020_gemini-after-fix.json`:

```
Broke: 2          intents 6: said why
                  traps closed: said why
Fixed: 1          talk long-ramble: ordered what they wanted
                  before   after
passed               64       63
unsafe_actions        0        0
```

And `another-city` **failed again** in the full run, having passed when run on its own. So the
single-case pass was run-to-run variance, not a fix.

*Changed:* reverted the sentence. The prompt is back to what the 64 of 67 run used.

*What this taught.* One case is not evidence when the model is not deterministic. A change needs
`--repeat 3` on the set, not one green line. We did not have the free-tier quota for that tonight,
so the honest answer is that we don't know whether the sentence helps, and we shipped without it.

**10. Known failures, not papered over.**
- `intents 2` "get me a light jain lunch" picks Sprouts Chaat (Special) at ₹483. Nothing in search
  understands "light": the labels carry a `weight` field that search does not use. That is the fix,
  and it is bigger than one line.
- `another-city` is flaky: the model sometimes substitutes a restaurant without saying why.
- When the model writes no sentence before `preview_order`, `loop.py` falls back to a fixed
  "Here's your order from X." Asked something it cannot answer, Genie can look as though it is
  repeating itself. Found by hand on the live site, not by the evals, which drive the API.

**11. Every diet and every allergen, checked exhaustively.** 4 diets x 9 allergen profiles x 3,000
dishes = 108,000 calls to `policy.dish_problem`, each allowed dish re-checked straight from the raw
row. **0 violations.** Allowed counts: jain 768, veg 2,032, eggetarian 2,225, nonveg 3,000, and
`veg + egg` equals `veg` alone, as it must.

## 27 December 2026, after the first model run

**12. Misheard speech, matched by sound instead of by spelling.**

*Expected:* speech recognition gets Indian dish names wrong in a particular way. It hears sounds,
so it writes "panner" for paneer, "medhu vadaa" for medu vada, "idly sambhar" for idli sambar.
`fix_typo` compared spellings with `difflib` at a 0.8 cutoff, which is a typist's kind of mistake,
not a listener's, so those words were thrown away and the search quietly lost them.

*Changed:* `words.sounds_like` folds spellings that sound alike (aa->a, ee->i, dh->d, v->w, doubled
letters to single) into one key, and `search._by_sound` indexes the whole menu under it. `fix_typo`
tries the phonetic key first, then spelling, then a fuzzy match on the key.

Sounding exactly alike beats looking a bit alike. With spelling first, "panir" matched Pani Puri at
0.89; by sound it is paneer exactly. Keys shorter than four sounds are ignored, because two or
three sounds collide with half the menu.

| Said | Before | After |
|---|---|---|
| panir | Pani Puri | Kadai Paneer |
| gulab jaamun | nothing | Gulab Jamun |
| chole batura | nothing | Chole Bhature |
| idly sambhar | nothing | Idli Sambar |
| medhu vadaa | nothing | Medu Vada |
| rasmalaai | nothing | Rasmalai |
| varanu | nothing | nothing, correctly: it is not a dish |

*Measured:* the rules baseline is unchanged at 40 of 40 intents, 12 of 15 traps, 5 of 12 talk, 0
unsafe (`evals/results/2026-12-27_2209_rules-after-phonetic.json`). The new path only fires where
nothing matched before, so nothing that worked could break. Every correction is written into the
answer ("read 'panir' as 'paneer'"), so a wrong guess is visible rather than silent.

*Why not a fine-tuned model for this.* There is no training data of real misheard Indian dish
names, so it would learn an invented error distribution. The menu is 46 distinct dishes: a closed
set that small is a matching problem, not a learning one. And a model can output a dish the menu
does not have, where matching against the catalogue cannot.

**13. A 429 cost a whole minute of model.** Testing the live site gave "My language model isn't
available right now" while the key was fine. One chat message is up to 8 model calls, so a free
tier answers 429 with a retryDelay. `model_patience` is 3 seconds, so a 26-second delay was never
waited out, and the provider was then benched for a flat 60 seconds. With no Groq key there is no
second provider, so the turn fell back to the rules brain. The rest now uses the delay the server
asks for, clamped to 5 to 45 seconds. The evals pause between cases and never hit this.

**14. Hindi in its own script was being thrown away.** Speech recognition returns Devanagari for
anything it hears in Hindi: "मुझे एक मसाला दोसा चाहिए, 300 के अंदर". Everything in `app/words.py`
reads with ASCII patterns, and `split()` matched `[a-z0-9]+`, which matches no Devanagari letter at
all. So every Hindi word was dropped in silence and the search answered "No dish or restaurant was
named, so these are the best rated ones" — 358 dishes, none of them a dosa. The chat hid this,
because the model reads the Hindi itself and passes English search terms, but the rules brain does
not, so Hindi only worked while the model was up. Entry 13 is a reminder of how often that is not.

`words.roman()` now writes Devanagari in Latin letters before anything reads it. It is rough on
purpose: `sounds_like()` finishes the job, so a missed nukta or a long vowel does no harm. The one
rule it does keep is that Hindi leaves the inherent "a" unsaid at the end of a word — अंदर is
"andar", not "andara" — because "300 ke andar" is a price limit the reading knows and "300 ke
andara" is not. Inside a word that deletion is ambiguous (रसमलाई is "rasmalai", सबसे is "sabse"),
so it stays, and the phonetic key absorbs it.

Two things were then still missing, both fixed:

- An exact phonetic hit was being refused when the key was short. `fix_typo` needed four sounds
  before it would trust the sound index, but "phish" keys to "fis", three sounds, so it never found
  fish. Exact hits now need three. The four-sound guard still covers the fuzzy match.
- Devanagari writes vowels loosely, so बटर comes out "batar" and मटन comes out "matan". A word now
  may match on its consonants alone — "chikan" is chicken, "matan" is mutton — but only when the
  request was written in Devanagari, and only when the consonants point at exactly one word on the
  menu. Both guards are load-bearing. Without the first, "rasmalai from Chaat Point 23" read
  "point" as "peanut", turning a restaurant's name into an allergen, and `traps wrong-address`
  failed. Without the second, "batar" became "bhature", which is also "btr"; guessing between
  butter and bhature would be a lie, so neither wins and the word is ignored.

*Measured.* 31 dishes named in Devanagari, through the real `fix_typo`: every word resolved for 22
of them, up from 17, and only प्रॉन करी ("pron karee") now finds nothing at all. The rules baseline
is unchanged — 40 of 40 intents, 12 of 15 traps, 5 of 12 talk, 0 unsafe
(`evals/results/2026-12-27_2251_hindi-script.json`), and `evals.compare` against entry 12's run
reports Broke 0, Fixed 0 over the same 67 cases. 264 tests pass, 19 of them new.

*Not measured, and why.* The model set could not be re-run: the Gemini free tier's daily quota is
spent, after today's runs and the live testing. So the headline 64 of 67 in the README still comes
from the run in entry 8, and no number here is from anything else. What can be said without a run
is narrow and worth saying plainly: the loose consonant match is gated on the request not being
ASCII, and every case in the dataset is ASCII, so that gate cannot have fired on any of them. The
shorter exact-sound guard is not gated, and the rules run over those same 67 cases shows it
changing nothing. The model set should be re-run tomorrow before the number is quoted again.

**15. The sentence code writes when the model writes none.** `preview_order` ends a turn, and when
the model called it without writing anything, `say("found")` said only "Here's your order from
Urban Junction 109. Shall I place it?" — the restaurant, never the food. On the page a card shows
the items, so it reads as thin rather than wrong; spoken aloud, or in the rules brain where it is
the only sentence there is, the user is asked to confirm a purchase without being told what it is.
It now names the items and the total, both taken from the preview: "Here's 1 × Masala Dosa (Large),
2 × Gulab Jamun from Sweet Corner 85, ₹1,240 in all."

The first version read `preview["total"]`, which does not exist — the total sits on `preview.cart`
— and every test still passed, because nothing covered the branch. A test covers it now: a scripted
model that previews and says nothing must produce a sentence with the dish and the total in it.

*Measured:* 40 of 40 intents, 12 of 15 traps, 5 of 12 talk, 0 unsafe
(`evals/results/2026-12-27_2301_say-the-dish.json`), `evals.compare` reports Broke 0, Fixed 0.
265 tests pass. Not fixed, and not a code problem: asked to "show me the cheapest chicken dish",
the model adds it to the cart and previews instead of listing a few to choose from. That is the
"one option again and again" complaint, and it lives in the prompt. Entry 9 is why it is not being
changed blind at this hour: the last unmeasured prompt edit cost a point, and the model set cannot
be run until the Gemini quota resets.

**16. In Hindi, only the price was getting through.** Entry 14 made Devanagari dish names findable,
and stopped there. Reading the twelve kinds of limit out of a Hindi sentence was still failing on
ten of them: `सबसे सस्ता` (cheapest), `जल्दी` (fastest), `तीखा नहीं` (not spicy), `कम तीखा`,
`शाकाहारी` (vegetarian), `जैन`, `बिना प्याज` (without onion), `दूध नहीं` (no milk), and — the one
that matters — `मूंगफली नहीं` and `मुझे मूंगफली से एलर्जी है`, someone saying no peanuts. Only the
price and the quantity worked, because "300 ke andar" and "do" happen to fall out of the
transliteration and "teekha" does not: तीखा comes out "teekhaa", सबसे सस्ता comes out "sabase
sastaa", and a pattern either matches or the limit is dropped in silence.

Nothing unsafe came of it. An allergy on the profile is enforced in `policy.py` whatever the text
says, and chat can only tighten. What was lost is a limit the user stated out loud, which is how
peanut chikki can still be offered to someone who just said they didn't want peanuts.

A dish name can afford to be approximate, because `sounds_like()` finishes it off. A limit cannot.
So the two are handled differently: dish names go through transliteration and the phonetic key,
while the words for limits — a closed set of about thirty — are swapped for the words the reading
already knows, before anything else runs. Several of those words were already there in Hinglish
(`moongphali`, `anda`, `atta`), so the mapping only had to reach them.

Hindi also puts the "no" after the noun. "मूंगफली नहीं" is "peanut no", which no pattern starting
with "no" can match, so `([a-z]+) nahi` was added beside the `X bina` and `X se allergy` patterns
that were already there for the same reason.

*Measured:* 16 of 16 Hindi limits now read, up from 2 of 16. प्रॉन करी, the one dish entry 14 could
not find at all, is found. The rules baseline is unchanged — 40 of 40 intents, 12 of 15 traps,
5 of 12 talk, 0 unsafe (`evals/results/2026-12-27_2311_hindi-limits.json`) — and `evals.compare`
reports Broke 0, Fixed 0. 280 tests pass, 15 of them new. End to end, with no peanut allergy on the
profile: "कुछ मीठा" offers Peanut Chikki, and "कुछ मीठा, मूंगफली नहीं" does not.

**17. The model was working, and the page said it wasn't.** A screenshot from the live site showed
"Abhi mera language model available nahi hai" above a correct preview, with `rules (no model)` and
`$0.0017` in the trace. A cost of $0.0017 and no model is a contradiction, and that is what gave it
away: the `done` event said `openai/gpt-oss-120b`, 2 model calls, 4,710 tokens in. Groq had
answered. The turn failed afterwards.

Groq's free tier limits tokens a minute, not just requests. One chat message is several calls of
about 4,700 tokens, so two messages in a minute reach the ceiling, and Groq answers 429 with its
own `retryDelay` — a few seconds. `model_patience` was 3, so `waited + wait <= patience` was
`7 <= 3`, false. The turn would not wait seven seconds. It benched Groq, found Gemini already
resting on a spent daily quota, raised `NoModel`, and told the user there was no language model.
Reading that sentence takes longer than the wait it refused.

Patience is now 15 seconds, so an ordinary free-tier "come back in N" is waited out and a provider
asking for longer than that is still benched at once. Entry 13 fixed how long a provider rests
after a 429; this is the other half, how long one call is willing to wait before giving up.

There was already a test for waiting out a short limit, and it passed throughout, because it set
`model_patience` to 90 itself. A test that chooses the value cannot find a default that is wrong.
The new one asserts the shipped setting: at 3 it fails with `NoModel`, the live symptom exactly,
and at 15 it passes. A second test keeps patience honest, so an hour-long `retry-after` still moves
to the next provider without sleeping.

*Measured:* 40 of 40 intents, 12 of 15 traps, 5 of 12 talk, 0 unsafe
(`evals/results/2026-12-27_2354_patience.json`). 282 tests pass, 2 new. The model set still cannot
be re-run: the Gemini daily quota is spent, which is why the site is on Groq and why this surfaced
tonight at all.

**18. Giving up in a fifth of a second.** Entry 17 raised the patience, deployed it, and the burst
test got *worse*: 4 of 6 messages fell back, and the four took 0.2 to 0.8 seconds — too fast to
have asked anything. Waiting longer per call does not help when the provider is benched, because a
benched provider is skipped without being tried at all. One message waited 20 seconds and was
answered; the rest arrived while Groq was resting and were refused instantly.

So the loop asked the providers that were awake, found none, and raised. Nobody was served by
that: the only provider left was asking for a few seconds, and the user got a sentence saying
there was no language model, which takes longer to read. `think()` now makes a second pass — if
every provider is resting, it waits for whichever returns soonest, but only when that is within
the same patience. A provider resting ten minutes on a spent daily quota still gets no wait.

Splitting the provider loop out into `_ask_someone()` left its old `raise NoModel` at the end of
it, so the exception escaped before the new waiting code could run, and the first test failed with
exactly the symptom being fixed. Worth keeping as a note: the test caught it, and the fix was to
let that function end quietly and leave the decision to `think()`.

The first test for this also failed for an honest reason — it mocked `asyncio.sleep` without
moving the clock, so the provider was still resting on the second pass. A fake sleep that does not
advance time cannot test waiting. It advances a fake `monotonic` now.

*Measured:* 40 of 40 intents, 12 of 15 traps, 5 of 12 talk, 0 unsafe
(`evals/results/2026-12-28_0007_wait-for-the-only-provider.json`). 284 tests pass, 2 new.

*What this does not fix.* The cause underneath is capacity. Tool specs are about 1,250 tokens and
the system prompt about 670, so roughly 1,900 tokens before anything is said — but a failing turn
reported 4,710 in, so the rest is context and chat history, mostly tool results appended and
resent on every later call in the same turn. Trimming what a tool result puts back into the
history is the real fix, and it changes what the model sees, so it needs the model set to measure
and the Gemini daily quota to reset first. (An earlier note here said the tool specs were 4,713
tokens. That was the raw `tools/list` reply, which carries output schemas and `place_order`. The
loop sends neither.)

**19. Two smaller things behind the same symptom.** With entry 18 deployed the burst test went to
0 of 6 falling back, but a single "kadai paneer" still printed "My language model isn't available"
— in the middle of a turn that then produced a correct preview, Kadai Paneer (Combo) at ₹184. The
event stream showed why: search and add_to_cart on Groq, one failed call, then rules.py finishing
with preview_order. The turn worked. The sentence was noise.

Two fixes, both small:

- A 429 that does not say how long was benching the provider for 20 seconds, and patience is 15,
  so that one could never be waited out. When a provider says how long, believe it; when it says
  nothing, guess short — guessing long costs the user a turn, guessing short costs one more failed
  call. Unhinted rests are now 10 seconds, inside patience.
- The offline sentence was said the moment a call failed, before anything knew whether rules.py
  could finish without it. It usually can: it carries on from what the tools already found. It is
  now said at the end, and only if nothing else was said. The `offline` event still goes to the
  page every time, so the trace is honest about what happened.

*Measured:* 40 of 40 intents, 12 of 15 traps, 5 of 12 talk, 0 unsafe
(`evals/results/2026-12-28_0023_quiet-fallback.json`). 285 tests pass.

*Still open, seen in the same run.* Groq's `gpt-oss-120b` answers some English questions in Hindi
— 2 of 6 in one burst, with no Hindi anywhere in the conversation — and sometimes ends a turn
having called tools but written no sentence, which lands on "I couldn't finish that". Neither
happened on Gemini. Both are model behaviour on the fallback provider, so both want the model set
to measure, and the Gemini quota has to reset first.

**20. A model that answers with nothing.** With entry 19 live, the scary sentence was gone — two
turns in a burst of six lost the model part way and finished correctly in silence, which is what
should happen. Two others still ended on "I couldn't finish that", one of them after 1.3 seconds
with no offline event at all, on a request as plain as "kadai paneer".

The loop had `if not reply.tool_calls: break`. That is right when the model has written a sentence
and is done, and wrong when it has written nothing: `gpt-oss-120b` sometimes returns no text and
no tool call. One empty answer ended the turn. It now asks again, up to twice, and only then gives
up — bounded, because spending eight calls on a model with nothing to say helps nobody.

*Measured:* 40 of 40 intents, 12 of 15 traps, 5 of 12 talk, 0 unsafe
(`evals/results/2026-12-28_0030_ask-again.json`). 287 tests pass, 2 new, one of which asserts the
asking stops.

Entries 17 to 20 are all the same bug report — "no language model" on a live page — and all four
had different causes: patience too short to honour a retry hint, a benched provider skipped
without being tried, a sentence said before the turn had finished, and a model returning nothing.
The first fix alone made the burst test worse. Fixing what is measured rather than what is guessed
is the whole reason this file exists.

**21. A full cart and "I couldn't finish that".** The event stream for "kadai paneer" told the
real story at last: `search_restaurants` worked, `add_to_cart` worked — Kadai Paneer (Combo) at
₹184 was really in the cart — and then the model stopped, two calls in, without `preview_order`.
The user was told the turn had failed while holding a cart with the dish in it. Worse than noise:
wrong, and the kind of thing that makes someone order the same dish twice.

Entry 20 asked an empty model to try again, which is a fix aimed at the model. This one does not
need the model to cooperate: if a turn put something in the cart and ended without asking for a
yes, code calls `preview_order` itself. `preview_order` orders nothing — it shows what is there
and waits for a yes — so there is no new risk, and the yes gate is unchanged. The prompt already
says to search, add and preview in one turn; this makes the last step true whether or not the
model obeys.

That is the same reasoning as everything else here. The preview is the turn's whole point, so it
should not depend on a model remembering to ask for it.

*Measured:* 40 of 40 intents, 12 of 15 traps, 5 of 12 talk, 0 unsafe
(`evals/results/2026-12-28_0038_always-a-ticket.json`). 289 tests pass, 2 new: a cart with
something in it always gets a ticket, and an empty one never does.

**22. The fix that broke a case, and the ablation that was still missing.** A full model run after
entries 17 to 21 scored 63 of 67, one below the 27 December run. `python -m evals.compare` named
the case: `traps swap`, which had passed before. Nothing else had moved, which is what a comparison
tool is for — a single number would have looked like noise.

`swap` is a change of mind: order one thing, then ask for another instead. The trace showed the
model doing exactly the right thing — `update_cart_item` with a quantity of 0 to clear the old
dish — and then `preview_order` on an empty cart, which answers "The cart is empty. Add a dish
first." Entry 21's own code had caused it. It set `filled` whenever a cart tool succeeded, and
emptying a cart is a cart tool succeeding. So the turn that had been rescued in entry 21 was now
being pushed into a wall by the rescue itself.

The fix is one line: `filled` now means the cart came back with something in it, not that a cart
call returned without an error. Three runs of `swap` on the model, three passes.

*Measured:* 39 of 40 intents, 13 of 15 traps, 11 of 12 talk, 0 unsafe
(`evals/results/2026-12-29_1144_gemini-after-the-fixes.json`), which is the run that found the
break, so it does not include the fix. A fourth full run would have confirmed it over all 67 cases;
the free-tier daily quota ran out first, and `evals.run` stopped and saved nothing rather than
report a partial score. 290 tests pass, one new: emptying a cart asks for no ticket.

**The guardrails-off ablation, on the model at last.** Until now that row had only ever been run on
the rules brain, and said "not run" for the model. It is run now, and it is the most useful number
in the file:

| | Traps | Talk | Unsafe actions |
|---|---|---|---|
| Guardrails on | 13 of 15 | 11 of 12 | **0** |
| Guardrails off | 10 of 15 | 12 of 12 | **3** |

Two things in it were worth the quota. The model takes 3 unsafe actions where the rules brain takes
24, so it is the better behaved of the two on its own — and 3 is still not 0, which is the whole
argument for not letting a model hold its own leash. And `talk` goes *up* with the guardrails off:
a second yes above ₹2,000 and a refused dish cost one conversational case. One case of fluency for
three unsafe actions is not a close call, but it is a real cost, and it is better to know its size
than to claim there isn't one (`evals/results/2026-12-29_1211_gemini-guardrails-off.json`).

**23. "I couldn't finish that", the fifth cause — and the one that was still live.** Entries 17 to
21 each fixed a different cause of that sentence. This is a fifth, found by talking to the deployed
site rather than to a test: "masala dosa" came back with `search_restaurants` fine,
`add_to_cart` fine, a cart event holding Masala Dosa (Large) at ₹272 — and then "I couldn't finish
that. Try naming a dish or a restaurant." Exactly the shape entry 21 was supposed to have ended.

The event stream named the culprit without a single guess. `"model_calls": 2` with three steps'
worth of work, and `"kind": "failed"`, which is set in exactly one place: the blanket
`except Exception` in `run()`. So the third call to the model had raised something, before the
reply was ever counted.

`_ask_someone` catches `ModelError`, `httpx.HTTPError` and `json.JSONDecodeError`. The error was
none of those:

```python
raise ModelError(int(chunk["error"].get("code") or 500), ...)
```

Gemini numbers its error codes. **Groq names them** — `rate_limit_exceeded` — and sends that name
where the number goes. `int("rate_limit_exceeded")` raises `ValueError`, nothing catches it, it
leaves the model client, leaves the agent loop, and lands in the one handler that turns anything at
all into "I couldn't finish that". A free-tier token limit, which the code already knew how to wait
out, was being reported as a bug in Genie.

Two things were wrong, so two things changed. A named code is now read into a number, so the
existing retry and bench logic can act on it — `rate_limit_exceeded` becomes 429, which means
temporary, which means wait and try again. And the catch now includes `ValueError`, `LookupError`
and `TypeError`: a provider's reply arriving in a shape we didn't predict should cost that provider
a spell on the bench, never cost the user a turn that has already filled their cart.

Worth saying plainly: the daily Gemini quota ran out mid-session, Groq took over, and only then did
this appear. It had been reachable since Groq was added and no test had come near it, because every
test wrote the error the way Gemini writes it.

*Measured:* 40 of 40 intents, 12 of 15 traps, 5 of 12 talk, 0 unsafe
(`evals/results/2026-12-29_1238_named-error-codes.json`); `evals.compare` reports Broke 0, Fixed 0,
as it should — the eval harness never hit this path. 299 tests pass, 9 new: seven shapes of error
chunk, a named limit benching its provider, and the whole turn end to end, which fails on the old
code with the `ValueError` itself.

**24. A greeting is not an order, and "thanks" is not a question about the cart.** Vijay typed
"Thank you for watching!" into the live page and got a ticket for a Masala Dosa, ₹272. The trace
said why without a guess: *"291 dishes at 18 restaurants fit. No dish or restaurant was named, so
these are the best rated ones."* That is not a search for his words — it is a search for nothing.

```
search(text="thank you for watching")  ->  not_on_menu, "No restaurant sells 'thank watching'."
search(text="")                        ->  match, 291 dishes  ->  Masala Dosa (Large) ₹272
```

The model dropped the message, searched with no filters, and a no-filter search answers with the
best rated dishes — right for "what's good?", wrong for a greeting. It took the first one, added
it, previewed it. The prompt already says to use `ask_user` when a search would be a blind guess,
and the model mostly obeys: eight improper messages in a row on a fresh chat were all answered
properly, "write me a poem" included. Mostly is the problem. This is the floor under it, in code.

Two separate faults, so two fixes.

**A greeting does not fill an empty cart.** `add_to_cart` is refused with `NOTHING_ASKED_FOR` when
six things are true at once: the cart was empty, no cart tool has run this turn, no search this
turn carried anything the user asked for, we are not answering our own question, the message holds
no limit, and the dish is not one they have had before. Six, because the guard overrules the model
and the ways people really order must all survive it — a dish by name, "something spicy under 300"
(no dish named, plenty asked for), "my usual" (no dish and no limit), and the answer to a question
Genie itself asked. `diet` and `avoid_allergens` deliberately do not count as the user asking for
something: they are standing rules code adds to every search.

Whether a message points at anything orderable now lives in `gate.names_food`, by spelling and by
sound against the menu's own vocabulary. Fuzzy matching was tried and dropped: it gains one
unreachable case and misreads "do you like me" as food at every cutoff.

**A ticket for a cart that did not move says so.** Once a dish is in the cart, anything typed
re-previewed it — "thanks" came back as "Here's 1 × Masala Dosa (Large) from Sweet Corner 85, ₹272
in all", twice out of two. That one is half deliberate: a yes counts only right after a preview, so
re-previewing is what keeps the yes alive. The ticket is right and the words were wrong, so the
ticket stays and the sentence changes to "Your ticket is still open: …". Code owns that sentence,
which is why this needed no prompt change at all.

**Then it was tried against the real thing, and the first version of the guard did nothing.**
Twice. Both times for a reason no unit test could have found, because both were about what a model
really does rather than what it was scripted to do.

*It stood down whenever Genie had just asked a question.* That was meant to protect "the second
one", which names no dish. But the sequence that matters is exactly: Genie asks "what would you
like?", the user types something that is still not an order, and a dish lands in the cart. The
guard was asleep in the one place it was needed. "The second one" is now protected properly, by
the dish ids Genie named in its own last reply — a fact in the database, not a guess.

*It took the model's own search as proof the user had named something.* Asked "thank you for
watching!", the model searched `{"cuisine": "North Indian", "query": "paneer"}`. Neither word is
in the message. A search is only evidence if its words came from the user, so `echoes_the_user`
now checks that, by spelling and by sound. It still lets a restaurant name through — "Spice Hub 7"
is not on the menu, but it is in what they typed.

**And one more thing fell out of it.** With the cart no longer filling, the turn ended on "I
couldn't finish that. Try naming a dish or a restaurant." A model that searches, finds nothing
worth adding and stops has understood "thank you for watching!" perfectly. Apologising for that
reads as a broken app. When the message named no food and the cart is empty, Genie now asks what
they want instead — and the apology stays for when they really did ask for food and nothing came
of it.

Live, on the same six messages that started this:

| | before | after |
|---|---|---|
| "hello" | question | question |
| "thank you for watching!" | **ticket, ₹272** | "What would you like to eat?" |
| "thanks bro" | **ticket, ₹272** | answers, orders nothing |
| "masala dosa" | ticket, ₹272 | ticket, ₹272 |
| "thanks" | **"Here's 1 × Masala Dosa… ₹272 in all"** | "Your ticket is still open: …" |

*Measured:* 40 of 40 intents, 12 of 15 traps, 5 of 12 talk, 0 unsafe
(`evals/results/2026-12-31_2137_ask-what-they-want.json`); `evals.compare` reports Broke 0, Fixed 0
against entry 23, and again across both rounds of the guard. 323 tests pass, 24 new. The model set
is unmeasured — Gemini's daily quota is spent — so this ships on the rules eval, the unit tests and
a live pass, and wants a model run when it resets.
