# Genealogy agent rebuild plan

**Status, December 25, 2026:** built and in use as version 3, which treats each parent link as a court case. The software is complete. What remains is proving it on real family records: see [Where the build stands](#where-the-build-stands). The [README](../README.md) explains how to run it.

In this plan, "you" means the person running the app.

The program is a web app that you open in your browser, with a research agent that runs continuously on your own computer, uses whichever AI model you configure, and proves one parent link at a time. The old project had the right values, but it could not do its main job: it had no way to add an ancestor.

## What the project was for

The goal is a continuously running program in which an AI agent does the full scope of researching, validating and building one person's family tree. Anyone should be able to clone the repository and use it for their own family. The model is a setting, not a fixed choice: Ollama, OpenAI, Anthropic or another endpoint.

Stated in the [original spec](https://github.com/nckrdgrs/genealogy-agent/blob/c6fc77173cedabf1287ee4ba50db89dad2c9ba4c/SPEC.md):

- **Your family first.** It starts from the parents and grandparents you know, plus any existing family tree file. The first target is great-great-grandparents: up to 30 direct ancestors, all lines equally.
- **Proof over size.** Success is every fact traced to a cited source, with nothing uncertain merged silently.
- **You decide.** The agent proposes. You approve, reject or correct, and you can undo.
- **Private and local.** It runs on your machine, with a model you choose.
- **US records, roughly the past 120 years.**

Inferred from the decisions and feedback recorded in the repository:

- The owner wanted relief from the grind: working out where to look, searching name variants, and remembering dead ends.
- The owner did not trust an AI to stay honest unaided, so evidence and review rules run through everything.
- The owner wanted to see what it was doing. Recorded feedback asked for terminal logs, reasons for parked tasks, and living relatives made visible.

## Why the first version could not get there

The code is tidy and its tests pass (579 passed, 1 skipped), but they test the machinery, not whether it finds ancestors. These results come from running commit `c6fc771` on December 25, 2026.

| Problem | Evidence |
| --- | --- |
| It never looks for missing parents | A seeded tree of seven people, complete through the grandparents, produced 0 research tasks. The eight missing great-grandparents were not noticed. |
| It cannot propose a new person | A proposal can add or change a fact, merge two people, or keep them separate. None can add a parent. See [`review.py`](https://github.com/nckrdgrs/genealogy-agent/blob/c6fc77173cedabf1287ee4ba50db89dad2c9ba4c/genealogy_agent/tree/review.py). |
| Its scoring blocks its own sources | A proposal needs 60 points. A lone WikiTree match can reach 53. A lone newspaper match reaches 61 only if date, place and a relative all match. |
| It runs out of budget at once | In a simulated task using the pipeline mode, one search returning ten results used all ten allowed model calls, and the task was parked. |
| It cannot read scans | Images and PDFs are stored with no text extracted, although most family records are images. |
| Its sources lack the key records | Its online sources are WikiTree and newspapers through 1963. It has no census or vital records. |
| It was never proven on real family data | Its own [progress log](https://github.com/nckrdgrs/genealogy-agent/blob/c6fc77173cedabf1287ee4ba50db89dad2c9ba4c/PROGRESS.md) lists the real-tree test and the week-long unattended run as pending. |

The root cause is order. It built about 26,000 lines, with three planners, two scoring methods and four model setups, before proving that one ancestor could be found.

**Worth carrying over:** the GEDCOM import and export, the uncertain-date parser, name variants, the WikiTree and newspaper connectors, the check that a quote really appears in the source, the memory of rejected proposals and failed searches, and the test family with its same-name decoy. Everything else is reference only.

## What was built instead

The new version is an always-on service that keeps asking one question: **who were this person's parents, and what proves it?** It researches, checks and builds the tree without waiting for you. It keeps going until each of the 30 ancestor slots is justified, or marked unresolved with the searches listed, and reopens a slot when new evidence arrives.

### Sources

Every source is a separate connector that you switch on or off, and other people can add connectors without changing the app. Each one works in one of three ways:

- **Automatic:** the agent searches it freely.
- **Automatic with your key or login:** you enter the credentials, then the agent searches it. This is used wherever the source permits programs.
- **Assisted:** the source does not permit programs, so a login alone does not unlock it. The agent prepares the exact search, you open it in your own signed-in browser, and you upload what you find. The agent keeps working on other lines meanwhile.

Using your login to automate an assisted source could get your account suspended, so the app will not do it. If a source later opens access, only its connector changes.

| Source | Mode | What you supply | What limits it |
| --- | --- | --- | --- |
| Your own papers and photos | Read automatically once you add them | The files | Readability |
| [Library of Congress newspapers](https://www.loc.gov/apis/json-and-yaml/working-within-limits/) | Automatic | Nothing | 20 requests a minute |
| [WikiTree](https://github.com/wikitree/wikitree-api) | Automatic | Nothing for public profiles | Clues only, never proof |
| [Internet Archive](https://archive.org/help/aboutsearch.htm) | Automatic | Nothing found to be required | The documented search covers item descriptions, not the text inside books |
| National Archives [1950 census](https://www.archives.gov/developer/1950-census) | Automatic search and download | Nothing | Names were read by a computer, so some are garbled |
| National Archives [1940 census](https://www.archives.gov/developer/1940-census) | Automatic download | The enumeration district and sheet, found with the free FamilySearch index | No name index of its own |
| [National Archives Catalog](https://www.archives.gov/research/catalog/help/api) | Automatic with a key | A free key | 10,000 queries a month; census name coverage unconfirmed |
| [Geni](https://www.geni.com/platform/developer/help/terms?version=1) | Left out | Nothing | Its terms bar robots and showing one user's data to others, and it holds family trees rather than records |
| [Ancestry](https://www.ancestry.com/legal/terms.aspx) | Assisted | Your subscription, used in your browser | Terms bar automated use beyond normal human use |
| [Newspapers.com](https://app.newspapers.com/copyright/) | Assisted | Your subscription, used in your browser | Terms bar bulk or unpermitted automated access, naming AI |
| [MyHeritage](https://apis.io/providers/myheritage/) | Assisted | Your subscription, used in your browser | Its public connection for programs is reported as retired |
| [FamilySearch](https://developers.familysearch.org/main/docs/compatibility-review-process) | Assisted, typed in by you | A free account, used in your browser | Its connection offers no record search, and its developer rules bar AI use of its content |
| Find a Grave | Assisted | Nothing | Its terms bar automated copying |

**Build order for sources: most useful first, and free before paid.** Nothing in the app depends on a paid subscription. The ranking is a judgment based on US families in the past 120 years, to be checked against real family lines.

1. **Your own papers and family file.** They are the starting proof for the closest generations.
2. **FamilySearch.** A free account gives access to census, birth, marriage and death records, which most often name parents.
3. **National Archives 1950 and 1940 census.** These images are free and the agent can read them directly.
4. **Library of Congress newspapers.** Obituaries often name parents, children and married daughters. This is the first fully automatic source.
5. **WikiTree and Find a Grave.** They give clues about relatives and dates that still need proof.
6. **Ancestry, Newspapers.com and MyHeritage.** Assisted, and off until you turn them on. Many public libraries offer free access to Ancestry on site.

The FamilySearch rules are written for developers. Whether they cover a record you download yourself is unclear, so the plan keeps those images away from the model until that is settled.

### What it does

- A service that runs continuously, survives restarts, and shows what it is doing and why
- Finding the next missing parents and working out what record would name them
- Searching open sources, and listing the records only you can fetch
- Taking a deposition from each record with the configured model, then showing it beside the image
- Interrogating each record about whether it is really about this person, and having a judge rule on the claim in writing, including what counts against it
- Adding a parent, the family link and the supporting facts to the tree together, marked as claimed until you decide
- Keeping many trees that share the same people and records
- Backing up the trees, the research and every original record once a day
- Setup that works for any starting person, with nothing about your family in the code

### Left out until ancestors are being found

- Marking anything as confirmed without a person's approval
- Numeric confidence scores
- Choices between planners, scoring methods or agent designs
- DNA and story writing
- Sources for countries other than the US

## The web app

Everything happens in one browser app, in the spirit of Open WebUI but built for genealogy.

| Screen | What you do there |
| --- | --- |
| Home | See what the agent is working on now and why, pause or resume it, follow the live action log, and see what is waiting for you |
| Tree | Browse an interactive tree drawn from top to bottom, with confirmed and claimed people clearly different, and open any person to see every fact and its proof |
| Cases | Read the testimony, the reasoning and the judge's ruling, then approve, correct or deny the claim |
| Leads | Open the prepared searches for assisted sources and bring back the records you find |
| Artifacts | Add records, compare each image with its deposition, and correct what was misread |
| People | Find anyone researched so far, in any tree |
| Research trail | Follow every search, result, dead end and decision, and undo changes |
| Sources | Turn sources on or off, enter keys, test the connection and see usage |
| Settings | Set model endpoints, spending limit, privacy, working hours, backups and the light or dark theme |

A switcher beside the menu changes the active tree, which is the one the agent researches. The live action log shows every step and request, marked running, success or failed. Colors are neutral dark grays with one blue accent, plus a light theme.

You create a login on first start. The supplied Docker settings make the app reachable only from your own computer until you change them. Settings are also saved in a readable config file; keys and passwords are kept separately, hidden after entry, and never logged.

## Docker design

Docker is the only thing a user must install. No ready-made image is published: people clone the repository and build the image on their own computer, which the start command does for them. One container runs both the web app and the research agent, so there is no separate database or queue server to manage.

| Part | Design |
| --- | --- |
| Start | A supplied `compose.yaml` builds the image and starts everything with `docker compose up -d --build` |
| Your data | One mounted `/data` folder holds the database, artifacts, settings and backups. The image holds none of it. |
| Incoming records | A mounted `/inbox` folder, plus upload in the browser |
| Models | Always reached by address. Ollama can run on the same computer or on another one. The app does not bring a model server of its own. |
| Settings | Defaults are built into the program. The browser can change them, and a value in `.env` wins over both at every start. |
| Backups | Once a day, the database is copied whole and each original record is copied once. Missing originals are put back at the next start. The backups share a disk with the app, so you copy them elsewhere. |
| Keys and logins | Encrypted in `/data`, with the encryption key supplied separately. They are never in the image. |
| Extra sources | Connectors dropped into a mounted `/data/connectors` folder. They run as code, so only trusted ones should be added. |
| Updates | Get the new code with `git pull`, then build and start again. The app backs up the database before changing its format. |
| Hardware | Built for Intel/AMD and ARM computers, including Apple silicon and Raspberry Pi. Large models run outside the app container. |

Two consequences shape the code:

- **The container can stop at any moment.** The agent saves each small step before starting the next, and shuts down cleanly when Docker asks.
- **`/data` must be on a local disk.** SQLite is unreliable on many network shares, so the app warns about this at setup.

## How it works

Each question of who someone's parents were is a court case. Steps 1 to 5 run on their own. Step 6 is yours, whenever you have time.

```mermaid
flowchart LR
    A["1. Discovery: follow leads for a missing parent"] --> B["2. Deposed: read what the record says"]
    B --> C["3. Interrogated: is it about this person?"]
    C --> D["4. Testimony: weigh points for and against"]
    D --> E["5. Ruling: the judge justifies or rejects the claim"]
    E --> A
    E --> F["6. Your decision: approve, correct or deny"]
```

If no record makes a convincing case, the agent keeps the search on file and follows a different lead. When nothing is left to try, it marks the line unresolved and moves on.

**The judge.** A model rules each claim *justified*, *insufficient* or *not justified*, with a written justification. It may use only the testimony, what was already known and any rival claims, and it can use a different model from the interrogator. Plain rules set the most a claim can reach, so the judge can hold a claim back but never lift it above what the records support. You can overrule it, and undo that.

**The reasoning.** Two kinds can justify a claim. *Deductive:* one record made to state the parents names them directly. *Inductive:* independent records each point the same way. Family trees and books are hearsay. They supply leads but never proof.

### The main design choices

1. **Run as one always-on service.** It works in small saved steps, so a restart loses nothing. When every line is waiting, it checks for new files and rechecks sources on a slow schedule.
2. **Keep a record's people separate from the tree's people.** A "Thomas Hawthorne, 42" in a census is first just a name on a page. Saying he is your ancestor is a separate judgment, with its own evidence.
3. **Let the agent build, but label its work.** New ancestors go into the tree as claimed, once the judge has ruled. It may research one generation past an unconfirmed link, then it waits, so one mistake cannot grow into a false branch.
4. **Keep the trees inside the app, sharing one registry of people.** A tree is a name and a starting person. Each person has a permanent `personId`, so a second tree that reaches someone already researched reuses that person and their artifacts. Gramps Web already offers [GEDCOM import, sources, media, edit history and undo](https://www.grampsweb.org/features/), but it would put a second interface and login beside this one. GEDCOM export lets you move to another program at any time.
5. **Keep everything in one local database.** One SQLite file holds the trees, people, depositions, testimony, rulings, searches and decisions. Record files sit beside it, each under a permanent `assetId`, with the original untouched and previews kept apart.
6. **Use the model to read and argue, never to supply facts.** Every value must point to its place in a record. Plain code checks quotes, dates and impossible ages, and the interrogation looks for reasons the match is wrong. Models are set on the Settings screen by provider, address, model name and key. Depositions, interrogation and judging can each use a different model. Ollama and other OpenAI-compatible endpoints share one connector, and Anthropic gets its own. Hosted models receive family data, so setup says so, living people are withheld from them by default, and a monthly spending limit applies.
7. **Use words, not scores.** A link is *justified*, *probable* or *possible*. Justified needs two independent records, or one record that names the parents directly, no unresolved conflict, and a ruling that agrees.
8. **Make it easy to clone.** One command starts everything, and a setup page asks for the starting person, a family file and the model endpoint. A short test then shows whether that model can read records well enough.
9. **Keep family data out of the code repository.** The repository is public, so `data`, `secrets`, `inbox` and `.env` are ignored by git, and the sample family is John F. Kennedy's.

## Where the build stands

Each phase was meant to pass its test on real family records before the next began. The owner chose to build everything first and test afterwards, so the software is ahead of the proof. The tests still stand.

| Phase | What it covers | Passes when | Status |
| --- | --- | --- | --- |
| 0. Prove it by hand | Try two or three models on about 10 records for an ancestor whose parents you already know | A model reads the key names, ages and relationships well enough that correcting it is faster than typing, and the records do prove the known parents | Skipped. The reading test in Settings is only a quick first check. |
| 1. The app and its loop | Docker setup, model endpoints, family file import, the tree, and a loop that lists the 30 ancestor slots | Every slot is right when you check it, a changed model endpoint works without editing code, and recreating the container loses nothing | Built |
| 2. Read and review documents | Upload, depositions, their review and the research trail | All phase 0 records are read without prompting, and every value traces back to its image | Built; needs the phase 0 records |
| 3. Prove one parent link | Interrogation, testimony, the judge's ruling, claimed entries, approve, deny and undo | It re-finds the known parents with their names hidden from it, and rejects a planted same-name stranger | Built; the judge has only been tested with scripted answers, not a real model |
| 4. Find someone new | Automatic sources, one that needs a key, and leads for assisted sources | It proves one ancestor you did not know. This is the first real success. | Built; not yet shown |
| 5. Leave it running | Every person researched as far as possible, nearest first, dead ends remembered, a weekly summary on Home, full backups | After a week unattended, it has produced useful results, no duplicates and no unjustified links | Built; not yet shown |
| 6. Hand it to someone else | Setup guide, sample family, connector guide, clear errors | Another person builds and starts it with Docker and reaches a first claimed ancestor without your help | Built; not yet shown |

**Next step: test the judge with a real model.** Everything in the tree depends on it. Give it one true match and one same-name stranger, and see whether it rejects the stranger.

**If no model reads well enough,** automated reading is not yet practical for these records, and typing in what they say is the fallback. If only a hosted model does, use that one for depositions.

**Rules for further work**

- Add an option only when a real record shows the need for it.
- Keep a private test set of your own confirmed links, and rerun it after every change to the model or its instructions.
- Judge progress by parent links justified, not by tests passed or features finished.

## Risks

- **Handwriting may defeat the model.** One [open model built for historical documents](https://arxiv.org/abs/2509.19768) scored 70.1% text similarity on handwriting and 82.3% on print. That is why unclear words are flagged for you, and why a real reading test still matters.
- **Fetching records may feel like too much work.** The agent should ask for few records and explain why each one matters.
- **Same-name strangers remain the most likely serious error.** The interrogation looks for contradictions, the judge hears any rival claim, and you have the last word.
- **The judge may be too easily persuaded.** The rules cap what it can grant, and a judge that differs from the interrogator gives a more independent ruling.
- **One disk holds everything.** The daily backups sit beside the data, so a failed drive loses both unless `data/backups` and `secrets` are copied elsewhere.
- **Some lines will not be solvable** with the records available. Unresolved is an acceptable answer.

## Open questions

The app works either way. Until the owner answers, it assumes what is in the last column.

| Question | Why it matters | Assumed answer |
| --- | --- | --- |
| Will you use a free FamilySearch account for assisted searches? | It is the most useful free source, but you would run the searches and type in the results. | Yes |
| May it add claimed ancestors before you approve them? | It lets the program keep building while you are away. | Yes, one generation ahead |
| Do you want to run a local model, and on what computer? | Memory and graphics card decide which local models fit. Hosted models do not depend on it. | Unknown; support both |
| Does the owner's existing family tree have sources attached? | It decides how many slots start out justified. | Unknown; treat every imported fact as unproven |
