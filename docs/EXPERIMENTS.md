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

## Next: the first model run

_Date, model, results on all three sets, and the worst failure._
