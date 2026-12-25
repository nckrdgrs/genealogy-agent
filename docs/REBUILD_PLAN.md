# Genealogy agent rebuild plan

Status: built as version 2.0.0, December 25, 2026. Phase 0, the model comparison, was skipped at the owner's request, so how well any model reads handwritten records is still unproven. The reading test in Settings is a quick first check.

Version 3.0.0 changed the following, so where this plan differs, the [README](../README.md) is right:

- Each parent link is a court case: discovery, deposition, interrogation, testimony, a ruling by an AI judge with a written justification, then your decision.
- There can be many trees, one of them active. People and artifacts are shared by all of them.
- The Review screen became Cases and Artifacts, and Requests became Leads. A live action log shows every request.
- Environment variables override saved settings at every start, not just the first.

In this plan, "you" means the person running the app.

Rebuild it as a web app that you open in your browser, with a research agent that runs continuously on your own computer, uses whichever AI model you configure, and proves one parent link at a time. The old project had the right values, but it could not do its main job: it had no way to add an ancestor.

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

## Why the first version cannot get there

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

## What to build instead

The new version is an always-on service that keeps asking one question: **who were this person's parents, and what proves it?** It researches, checks and builds the tree without waiting for you. It keeps going until each of the 30 ancestor slots is proven, or marked unresolved with the searches listed, and reopens a slot when new evidence arrives.

### Sources

Every source is a separate connector that you switch on or off, and other people can add connectors without changing the app. Each one works in one of three ways:

- **Automatic:** the agent searches it freely.
- **Automatic with your key or login:** you enter the credentials, then the agent searches it. This is used wherever the source permits programs.
- **Assisted:** the source does not permit programs, so a login alone does not unlock it. The agent prepares the exact search, you open it in your own signed-in browser, and you upload what you find. The agent keeps working on other lines meanwhile.

Using your login to automate an assisted source could get your account suspended, so the app will not do it. If a source later opens access, only its connector changes.

| Source | Mode | What you supply | What limits it |
| --- | --- | --- | --- |
| Your own papers and photos | Automatic | The files | Readability |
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
| Find a Grave | Assisted until its terms are checked | Nothing | Terms not yet confirmed |

**Build order for sources: most useful first, and free before paid.** Nothing in the first release depends on a paid subscription. The ranking is a judgment based on US families in the past 120 years, to be checked against real family lines.

1. **Your own papers and family file.** They are the starting proof for the closest generations.
2. **FamilySearch.** A free account gives access to census, birth, marriage and death records, which most often name parents.
3. **National Archives 1950 and 1940 census.** These images are free and the agent can read them directly.
4. **Library of Congress newspapers.** Obituaries often name parents, children and married daughters. This is the first fully automatic source.
5. **WikiTree and Find a Grave.** They give clues about relatives and dates that still need proof.
6. **Ancestry, Newspapers.com and MyHeritage.** Their connectors come later. The app suggests one only when several unsolved lines need records it holds. Many public libraries offer free access to Ancestry on site.

The FamilySearch rules are written for developers. Whether they cover a record you download yourself is unclear, so the plan keeps those images away from the model until that is settled.

### In the first release

- A service that runs continuously, survives restarts, and shows what it is doing and why
- Finding the next missing parents and working out what record would name them
- Searching open sources, and listing the records only you can fetch
- Reading documents with the configured model, then showing its reading beside the image
- Adding a parent, the family link and the supporting facts to the tree as one provisional bundle
- A written argument for every link, including what counts against it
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
| Home | See what the agent is working on now and why, pause or resume it, and see what is waiting for you |
| Tree | Browse the tree, with confirmed and provisional people clearly different, and open any person to see every fact and its proof |
| Review | Compare the record image, its reading and the argument, then approve, correct or deny the evidence |
| Research trail | Follow every search, result, dead end and decision, filtered by person or source, and undo changes |
| Requests | Open the prepared searches for assisted sources and upload the records you find |
| Sources | Turn sources on or off, enter keys or logins, test the connection and see usage |
| Settings | Set model endpoints, spending limit, privacy, working hours and backups |

You create a login on first start. The supplied Docker settings make the app reachable only from your own computer until you change them. Settings are also saved in a readable config file; keys and passwords are kept separately, hidden after entry, and never logged.

## Docker design

The product ships as one Docker image, and Docker is the only thing a user must install. One container runs both the web app and the research agent, so there is no separate database or queue server to manage.

| Part | Design |
| --- | --- |
| Start | A supplied `compose.yaml` starts everything with `docker compose up -d` |
| Your data | One mounted `/data` folder holds the database, documents, settings and backups. The image holds none of it. |
| Incoming records | A mounted `/inbox` folder, plus upload in the browser |
| Models | Always reached by address. Ollama can run on the same computer, on another one, or in an optional second container. |
| Settings | Changed in the browser. Environment variables can set the first-start values. |
| Keys and logins | Encrypted in `/data`, with the encryption key supplied separately. They are never in the image. |
| Extra sources | Connectors dropped into a mounted `/data/connectors` folder. They run as code, so only trusted ones should be added. |
| Updates | Pull the new image and restart. The app backs up the database before changing its format. |
| Hardware | Built for Intel/AMD and ARM computers, including Apple silicon and Raspberry Pi. Large models run outside the app container. |

Two consequences shape the code:

- **The container can stop at any moment.** The agent saves each small step before starting the next, and shuts down cleanly when Docker asks.
- **`/data` must be on a local disk.** SQLite is unreliable on many network shares, so the app warns about this at setup.

## How it works

Steps 1 to 5 run on their own. Step 6 is yours, whenever you have time.

```mermaid
flowchart LR
    A["1. Pick a missing parent"] --> B["2. Find the record"]
    B --> C["3. Read the record"]
    C --> D["4. Validate the match"]
    D --> E["5. Add it as provisional"]
    E --> A
    E --> F["6. You confirm, correct or reject it"]
```

If step 4 finds no convincing candidate, the agent records the search and looks for a different record. When nothing is left to try, it marks the line unresolved and moves on.

### The main design choices

1. **Run as one always-on service.** It works in small saved steps, so a restart loses nothing. When every line is waiting, it checks for new files and rechecks sources on a slow schedule.
2. **Keep a record's people separate from the tree's people.** A "Thomas Hawthorne, 42" in a census is first just a name on a page. Saying he is your ancestor is a separate judgment, with its own evidence.
3. **Let the agent build, but label its work.** New ancestors go into the tree as provisional. It may research one generation past an unconfirmed link, then it waits, so one mistake cannot grow into a false branch.
4. **Keep the tree inside the app.** Gramps Web already offers [GEDCOM import, sources, media, edit history and undo](https://www.grampsweb.org/features/), but it would put a second interface and login beside this one. Existing open-source libraries can draw the tree, and GEDCOM export lets you move to another program at any time.
5. **Keep everything in one local database.** One SQLite file holds the tree, questions, documents, readings, candidates, searches and decisions.
6. **Use the model to read and argue, never to supply facts.** Every value must point to its place in a document. Plain code checks quotes, dates and impossible ages, and a second pass looks for reasons the match is wrong. Models are set on the Settings screen by provider, address, model name and key. Reading images and reasoning can use different models. Ollama and other OpenAI-compatible endpoints share one connector, and Anthropic gets its own. Hosted models receive family data, so setup says so, living people are withheld from them by default, and a monthly spending limit applies.
7. **Use words, not scores.** A link is *proven*, *probable* or *possible*. Proven needs two independent records, or one record that names the parents directly, and no unresolved conflict.
8. **Make it easy to clone.** One command starts everything, and a setup page asks for the starting person, a family file and the model endpoint. A short test then shows whether that model can read records well enough.
9. **Keep family data out of the code repository.** The current repository is public and still tracks `config.yaml`, despite listing it as ignored.

## Build order

Each phase must pass its test on real family records before the next begins. The riskiest assumption comes first.

| Phase | What gets built | Passes when |
| --- | --- | --- |
| 0. Prove it by hand | No app. Take one ancestor whose parents you already know, gather about 10 records, and try two or three models on them, at least one local and one hosted. | A model reads the key names, ages and relationships well enough that correcting it is faster than typing, and the records do prove the known parents. |
| 1. The app and its loop | The Docker image and its compose file, setup in the browser, model endpoints, family file import, a simple tree, and a loop that lists the 30 ancestor slots as proven, unproven or missing. | Every slot is right when you check it, a changed model endpoint works without editing code, and deleting and recreating the container loses nothing. |
| 2. Read and review documents | Upload, automatic reading, the Review screen and the start of the research trail. | All phase 0 records are read without prompting, and every value traces back to its image. |
| 3. Prove one parent link | Candidate comparison, the second checking pass, the written argument, provisional entries, approve, deny and undo. | It re-finds the known parents with their names hidden from it, and rejects a planted same-name stranger. |
| 4. Find someone new | The Sources screen, two automatic connectors, one that needs a key, and Requests for assisted sources. | Sources switch on and off as shown, and it proves one ancestor you did not know. This is the first real success. |
| 5. Leave it running | All lines worked in turn, dead ends remembered, more connectors, a short progress report. | After a week unattended, it has produced useful results, no duplicates and no unsupported links. |
| 6. Hand it to someone else | A published image for Intel/AMD and ARM, setup guide, sample family, connector guide, clearer errors. | Another person starts it with Docker and reaches a first provisional ancestor without your help. |

**Stop rule:** if no model passes phase 0, do not build the app, because automated reading is not yet practical for these records. If only the hosted model passes, build it and recommend that model for reading handwriting.

**Rules for the build**

- Write the new version from scratch. Treat the existing code as reference, and carry over only the parts listed above.
- Add an option only when a real record shows the need for it.
- Keep a private test set of your own proven links, and rerun it after every change to the model or its instructions.
- Judge progress by parent links proven, not by tests passed or features finished.

## Risks

- **Handwriting may defeat the model.** One [open model built for historical documents](https://arxiv.org/abs/2509.19768) scored 70.1% text similarity on handwriting and 82.3% on print. That is why unclear words are flagged for you, and why phase 0 comes first.
- **Fetching records may feel like too much work.** The agent should ask for few records and explain why each one matters.
- **Same-name strangers remain the most likely serious error.** Each proposal must name the other candidates and say why they were ruled out.
- **Some lines will not be solvable** with the records available. Unresolved is an acceptable answer.

## Open questions

The plan assumes the answer in the last column until the owner decides otherwise.

| Question | Why it matters | Assumed answer |
| --- | --- | --- |
| Will you use a free FamilySearch account for assisted searches? | It is the most useful free source, but you would run the searches and type in the results. | Yes |
| May it add provisional ancestors before you approve them? | It lets the program keep building while you are away. | Yes, one generation ahead |
| Do you want to run a local model, and on what computer? | Memory and graphics card decide which local models fit. Hosted models do not depend on it. | Unknown; support both |
| Does the owner's existing family tree have sources attached? | It decides how many slots start out proven. | Unknown; treat every imported fact as unproven |
