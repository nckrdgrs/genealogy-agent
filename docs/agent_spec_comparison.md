# Agent specification compared with the current agent

**Reviewed December 31, 2026:** [the specification](AGENT_SPEC.md), version 1.0, against the app at version 4.13.1.

## Verdict

**Keep the current agent and change it. Do not rebuild it.** The app already has most of what the specification asks for around the agent: stored records, quoted claims, source rules, privacy, undo, recovery and review.

Two things are different:

1. **The evidence rules are looser than the specification.** One record that matches on a birth year and a state can be labeled proven. This matters most, because it can put a wrong parent in front of the user with the strongest label.
2. **The model does not direct the research.** Code plans every search. A model suggests searches only after the usual ones run out. The specification wants the model to choose each step, if it is good enough.

Fix the first before starting the second. An agent that searches more freely will find more people of the same name, so it needs the stricter rules in place.

## How this was checked

- The agent, evidence, reading, matching, model, source and settings code was read. Some screens and helper modules were only skimmed.
- Ten suspected gaps were run against the real code, using the test fixtures, a scripted model and invented people. They are marked **Tested**. The rest are marked **Read**.
- All 881 existing tests pass. The gaps below are therefore cases that the tests do not cover, or behavior that they accept.
- No real model and no live source was used, so this says nothing about how well any model performs.

## Summary by section

| Section of the specification | Status | In short |
|---|---|---|
| 1. Purpose and scope | Wider | The app also answers questions about births, deaths, marriages and more |
| 2. Principles | Mostly met | "Safeguards are in code" holds, but some of the rules are too loose |
| 4. Architecture | Different | A fixed pipeline of steps, not one investigating agent |
| 5. Data model | Mostly met | No search outcome, match level or source of origin |
| 6. Dates, names, places | Partly met | Dates are compared by year and places are plain text |
| 7. Questions | Partly met | Nearest ancestor first. Searches are repeated after a time |
| 8. Research loop | Different | No runs, turns or budget for one question |
| 9. Tools | Missing | The model has no tools |
| 10. Model endpoint | Mostly met | Tests exist, but failing them stops nothing |
| 11. Sources | Mostly met | Stronger than the specification on site terms |
| 12. Routing | Partly met | Each source decides for itself. Record history covers the US, Britain and Ireland |
| 13. Reading records | Mostly met | Failed checks on a person are shown but not enforced |
| 14. Matching people | Partly met | A fit on one feature is enough |
| 15. Judging | Partly met | One record can prove a parent |
| 16. Suggestions and review | Partly met | No limit on the queue, and both parents are decided together |
| 17. Privacy and security | Mostly met | Imports depend on the user ticking a box |
| 18. Settings and limits | Partly met | Money and source limits, but none on tokens or per question |
| 19. Failures and logging | Mostly met | Strong recovery. Runs cannot be replayed |
| 20. Testing | Partly met | Good tools, but far fewer cases |

## Findings to fix first

### 1. One loosely matched record can prove both parents (Tested)

The tree had Thomas Hawthorne, born about 1842 in Ohio. A death record for a Thomas Hawthorne born September 5, 1843 in Dayton, Ohio, was marked **proven** and placed in the tree as a suggestion. The only support was a birth year within range and the word "Ohio".

- **Why:** `_direct` accepts one record with two supporting points (`court.py:130`). A shared state counts as a full point (`matching.py:146`). Nothing asks whether a point tells this man from others of the same name.
- **Specification:** proven needs a second independent record and a strong match on two *distinguishing* features. A state and an approximate year are not distinguishing. This case would be possible at most.
- **What limits the damage:** the double-check and the judge can both hold it back, a competing claim lowers it, and the user still decides. With a weak model the first two may not help.
- **Fix:** add match levels (strong, moderate, weak), stop counting a state or country as distinguishing, and require a second independent record for proven.

### 2. Facts from an unapproved suggestion help to prove it (Tested)

The same two records gave different answers depending on which came first:

| Order | Result |
|---|---|
| Marriage record from Dayton, then an obituary | Marriage ruled out for "no place in common". Suggestion is **probable** |
| Obituary, then the same marriage record | Marriage now fits, because of "Dayton". Suggestion is **proven** |

- **Why:** a suggestion adds its facts to the person as provisional (`proposals.py:624`), and `known()` reads provisional facts for matching (`tree.py:155`). The first stranger's details then vouch for the stranger's next record. The reverse also happens: a record once marked "different" is not compared again when more is learned, because only "weak" ones are (`proposals.py:637`).
- **Specification:** suggested facts are never evidence for the match.
- **Fix:** match against facts that are entered, imported or approved. Suggested facts may still aim searches. Compare earlier "different" records again after an approval.

### 3. A failed search is saved as "nothing found" and told to the judge (Tested)

A source that answered "The search page is gone" was saved with 0 results. It was then listed for the judge under "looked for and not found".

- **Why:** a permanent failure sets the results to an empty list (`agent/searching.py:104`), and `absence.lines` counts every search with 0 results (`absence.py:38`).
- **Limits:** it reaches the judge only for a source marked as complete, such as the 1940 and 1950 censuses. The search is also not repeated until the usual waiting time has passed.
- **Fix:** save an outcome with each search: found, nothing matched, not covered, failed or barred.

### 4. Two censuses can prove a parent nobody stated (Tested)

The 1850 and 1860 censuses, both with the relationship marked as *inferred*, gave **proven** for both parents.

- **Why:** `_corroborated` needs two clear, separate records but not a stated relationship (`court.py:139`).
- **Specification:** indirect proof needs three independent records, one from the childhood or the parent's estate, and every rival excluded. A wife in a census may be a later wife, so this is riskiest for mothers.
- **Fix:** cap agreement between inferred records at probable until the indirect rule is built.

### 5. Clearing one parent's name still approves that parent (Tested)

The mother's name was cleared under "Correct the names first" and the suggestion approved. The mother was **confirmed anyway**, under her old name.

- **Why:** approval confirms every link that belongs to the suggestion (`proposals.py:718`).
- **Specification:** each parent is a separate suggestion.
- **Fix now:** remove a parent whose name was cleared. **Later:** let the user accept or reject each parent.

### 6. Values that failed their check still count (Tested)

A birth date that was not in the record's text was flagged "The birth date is not in the transcription". It still supplied the "birth year fits" point, and the parents were marked proven.

- **Why:** `flags` (`reading.py:310`) only stops the suggestion from being approved from a list (`waiting.py:278`). Matching and the evidence rules do not look at it. Quotations for parent relationships *are* enforced.
- **Fix:** ignore a flagged value when matching, unless the user has checked the reading.

### 7. A rejected answer can return on a copy of the same record (Tested)

After a rejection, an index copy with the same words reopened the suggestion as proven, with a note that it was rejected before. It was not placed in the tree.

- **Why:** any later record starts a new suggestion (`proposals.py:73`). Whether it is independent is not asked, although `copies.py` can already tell.
- **Fix:** compare the new record with those already rejected, and require an independent one.

### 8. Rules alone can prove a parent when the judge fails (Tested)

When the judge gave no usable answer, the fixed rules answered "well supported" and the link was marked proven. The review screen does say that no model has weighed it, and it cannot be approved from a list.

- **Why:** `by_rules` turns proven into justified (`court.py:331`).
- **Specification:** without a qualified judge, probable at most.
- **Fix:** cap it at probable.

### 9. A model that fails its test can still decide (Read)

The tests for reading and deciding, and the benchmark, are good. A failing or untested model only produces a warning on Home (`scorecard.py:89`). This is not theoretical: in a run on December 31, 2026, Gemma 4 12B (4-bit) got 5 of 10 in the test of deciding and accepted 4 matches it should have refused.

- **Fix:** do not let an untested or failed model decide. Use the capped rules from finding 8 instead, unless the user overrides it.

### 10. An API key can follow a redirect to another site (Tested)

The shared request helper follows redirects (`connectors/base.py:114`) and sent an `x-api-key` header on to a different host. It needs a source to redirect elsewhere, so the risk is low, but the fix is small.

- **Fix:** drop key headers when the host changes, or allow only the hosts of that source. The code for opening web pages already handles redirects by itself.

## The main design difference

| | Current app | Specification |
|---|---|---|
| Next step | Code works through each source's planned searches | Model chooses from a shortlist, or uses tools |
| Model's part | Reads, double-checks, judges. Suggests up to six searches after the usual ones | Leads the investigation, within limits |
| Memory | Database, theories and past searches | One case file, rebuilt for each turn |
| When it stops | Every planned search is spent | Answered, exhausted, no progress or out of budget |
| Weak models | Work the same way | Get a simpler mode |

**The current design has real advantages.** It works with small models, is predictable, costs little to steer and cannot wander. Its weakness is following an unexpected clue, such as a church or a neighbor, before the routine searches are spent.

**They can be combined.** The current planner is close to the specification's *Reader mode*. Keep it as that mode and add *Guided* mode, where the model picks one of the searches the planner already offers. The work queue supplies the list, so this is a modest change. Add *Full* mode with tools only if Guided mode finds more on the test set with no more wrong answers.

## Section by section

### Questions and scheduling (7, 8, 18)

- **Met:** two workers, so slow reading does not block searching. Waiting for the user does not block others. Work is limited to one unapproved generation, as specified.
- **Different:** people are researched nearest first, each as far as possible. There is no value for a question and no turn reserved for neglected ones.
- **Different:** searches are repeated after 30 days, then less and less often. The specification repeats them only when something relevant changes. **Middle way:** repeat by time only where a source adds records.
- **Missing:** limits for one question, and any daily limit for local models. There is a monthly spending limit for hosted ones.

### Models (10)

- **Met:** any OpenAI-compatible endpoint, separate jobs, backups, a second judge, JSON repair, and token estimates for hosted models.
- **Beyond the specification:** a separate Anthropic connection, a small model for easy work, an optional decision model that sorts search results, and prices with a monthly limit.
- **Missing:** the usable context size. Prompts are kept short by fixed limits, such as 14,000 characters in the double-check, which a small context can still overflow.
- **Missing:** a temperature setting. Each server uses its own default.
- **Different:** for an endpoint set in `.env`, the app guesses from the address whether it is local, unless `MODEL_HOSTED` is set. The specification treats it as remote until told otherwise.

### Sources and routing (11, 12)

- **Beyond the specification:** each site's position on programs, AI and bulk downloads is recorded with a link and the date it was read. Users can add sites, and set limits and hours for each source.
- **Met:** results for people of a similar place and time change the order of sources (`payoff.py`).
- **Different:** each connector contains its own rules on places. Adding a source does not touch the agent, but there is no common description of coverage and no reason given for each choice.
- **Missing:** a shared place table. Knowledge of when records began covers US states, England, Wales, Scotland and Ireland (`coverage.py`). Elsewhere the app cannot say which records should exist. A table of renamed places covers more countries.
- **Missing:** "not searchable here" as an answer. The app says nothing is left to try, without saying that no source covered the place.

### Reading and matching (6, 13, 14)

- **Met:** original files kept, instructions for each type of record, a second look at unclear words, an optional second reading by OCR, and lines left out are asked about again.
- **Beyond the specification:** it learns from the user's corrections and follows families from one census to the next.
- **Different:** correcting a reading replaces its text. The version number rises, but the earlier text is not kept as its own version.
- **Different:** a quotation may be a single word, and its position is not saved. A repeated name can match the wrong line.
- **Partly met:** people of the same name are sorted into separate people (`candidates.py`) and shown to the judge and on the question's page. That sorting does not limit the strength in code.
- **Missing:** calendars. Julian and French Republican dates are not converted.

### Judging (15)

- **Met:** the judge can only lower a result. It must cite records. It is told of absences, rival claims and others of the same name, and is not told which parents are already in the tree.
- **Beyond the specification:** who gave the information is weighed, siblings' records are used with care, and a second judge hears close cases.
- **Different:** it hears one claim at a time, not all candidates side by side in random order.
- **Different:** it is not required to argue against the claim. The double-check does that, one record at a time.
- **Missing:** a check that the search was reasonable before calling something proven.

### Review (16)

- **Met:** accept, reject, undo, evidence for and against, and dependent suggestions decided in order and withdrawn together.
- **Beyond the specification:** when new evidence speaks against an approved parent, the user is asked to look again. **The specification should adopt this.**
- **Missing:** a limit on waiting suggestions. Only prepared searches are limited.
- **Partly met:** a reason for rejecting can be written, but it does not steer later research. A judge that is overruled often gets a second opinion if one is set up. It is not held to a higher standard.
- **Different:** undo is refused if something was built on the change. The specification allows it and lists what to check. The current way is safer and simpler.

### Privacy and logs (17, 19)

- **Met:** people who may be living are not searched for or sent to hosted models, with the same 110-year rule.
- **Gap (Tested):** the 1960 birth certificate of someone in the tree who may be living went to the reader without being marked private. Uploads are unmarked unless the user ticks a box, and the README says so. **Fix:** treat imports as private until read or cleared, or at least when the title names such a person.
- **Met:** failures are told apart, retried with growing delays and survive a restart. Each request to a model is logged word for word, up to the last 1,000.
- **Missing:** replay of a run from its saved steps.

### Testing (20)

| | Now | Specification |
|---|---|---|
| Whole-loop cases | 1 family with 10 parents to find | At least 60 cases |
| Same-name traps | 4 | About 15 |
| Deciding | 10 cases | 20 |
| Reading | 2 printed English pages | Several languages and periods |
| Countries | 1 | 5 or more |
| Hidden part | None | One third |

The benchmark is a good base: it uses invented people, plants strangers and counts wrong answers separately. **It should gain the cases in findings 1 to 8 before the rules change**, so that the improvement can be measured.

## What to change in the specification

The review also found places where the specification should give way:

1. **Add doubts about approved parents**, as the app has.
2. **Add who gave the information and siblings' records** to the evidence rules. The app's treatment is better.
3. **Keep the finer record of site terms.** Three values for AI are too few: the app also separates training, approval and silence.
4. **Keep the current undo,** which refuses when something depends on the change.
5. **Allow the wider scope.** Questions about births, deaths and marriages exist and supply facts that help to match people.
6. **Correct the Ohio example.** Done. A law of 1856 and 1857 came first but was little followed, so both years were right in part.
7. **Update the source list.** The app has connectors for the Library of Congress and others that the specification treats as still to be built.
8. **Reconsider "one record never proves".** A birth record that names the exact date and town may deserve proven by itself. If so, make it a written exception that needs a strong match, not the general rule.

## Recommended order

| Step | Work | Findings | Done when |
|---|---|---|---|
| 1. Write the failing cases. **Done:** `tests/test_known_gaps.py` | Tests and benchmark cases for the findings below | 1 to 8, 10 | They fail for the reasons given here |
| 2. Fix clear defects. **Done** in 4.14.0 | Failed searches, cleared parent, flagged values, redirects | 3, 5, 6, 10 | Those tests pass |
| 3. Tighten the evidence. **Done** in 4.15.0 | Match levels, approved facts only, rules for proven, copies after rejection, cap without a judge | 1, 2, 4, 7, 8 | No trap is marked proven, and the loss of right answers is known |
| 4. Require a passed test. **Done** in 4.16.0 | Block untested and failed models from deciding | 9 | A failed model cannot lead to a proven answer |
| 5. Improve review. **Done** in 4.17.0 | Separate parents, queue limit, reasons that steer research, imports private at first | 5 | Each parent can be decided alone |
| 6. Describe coverage. **Done** in 4.18.0 | Shared places, records that should exist, "not searchable here" | None | Two countries are routed from data alone |
| 7. Try Guided mode. **Built** in 4.19.0 and off by default. Still to be tried with a real model | The model picks from the planner's list | None | It beats the current planner on the test set with no more wrong answers |
| 8. Consider Full mode | Tools and a case file | None | Only if step 7 shows a clear gain |

**After step 3,** the benchmark with scripted answers finds 8 of the 10 hidden parents instead of 10, with none wrong and no stranger let in. The two it loses are named only in one census that states no relationship. Not built yet: proof from three indirect records, the check for a reasonable search, and lowering a match because someone else of the name fits as well. The rules for the other questions, such as when someone was born, are unchanged.

Steps 2 and 3 change results the user has already seen. Existing suggestions will need to be weighed again, and some marked proven will drop. **Approved parents must stay approved.** Any whose evidence no longer meets the rules should be raised as a doubt, which the app can already do.

The judge also still needs a full test with a real model. Do it after step 1, so that the same run also measures the new cases.
