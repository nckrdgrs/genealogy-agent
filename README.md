# Genealogy agent

A research agent that works on your family tree around the clock, on your own computer, with the AI model you choose. It treats each open question about your family as a court case, such as who someone's parents were or where they were born: it follows leads, takes testimony from the records it finds, and an AI judge rules on the match with a written justification. You can overrule the judge.

You use it in your browser. Everything it learns stays in one folder on your computer.

## Start

You need [Docker](https://docs.docker.com/get-started/get-docker/) with Compose.

```sh
git clone https://github.com/nckrdgrs/genealogy-agent.git
cd genealogy-agent
mkdir -p data secrets inbox
docker compose up -d --build
```

Open <http://localhost:8080>, choose a password, then:

1. **Choose who to start with.** Type in one person, import a GEDCOM file, or load the sample: John F. Kennedy and his parents.
2. **Add an endpoint** in Settings and choose a model from its list. It must accept images.
3. **Press "Test reading".** It shows the model two made-up records and scores 12 details. Look for 10 or more.
4. **Press "Test judging"** on the model that will judge. It rules on ten made-up cases, some of them strangers with the right name. Do not let a model judge if it justifies one of those.
5. **Add records** you already have, in the browser or by dropping files into the `inbox` folder. Certificates, family Bible pages and obituaries are the best start.

**Finding your way.** Home lists what is waiting for you as plain questions, beside a chart of the ancestors found so far. In the menu, the first group is your family and its records, **Review** holds what needs your decision, and **Agent** shows and sets up the research. The foot of the menu says what the agent is doing on every screen, with a button to pause it.

The agent then works by itself. The action log has its own page. It shows every step and request as it happens, marked running, success or failed. Above them, a Queued section lists the searches and leads still waiting, soonest first. You can filter the page by step, person or words.

A model that already knows the Kennedys can give right answers without reading anything. Use the sample to learn the app, and the two tests or your own records to judge a model.

## What the cases ask

Cases open by themselves for the starting person and every direct ancestor you have confirmed, as far back as the generations set in Settings:

| Case | Answered when the tree has |
|---|---|
| Who were their parents? | Both parents, justified and approved |
| When and where were they born? | A birth with an exact year and a place |
| When and where did they die? | The same for the death. Not asked about anyone who may be living |
| Where did they live? | At least one residence |
| Did they have brothers or sisters? | At least one |
| Who did they marry? | At least one husband, wife or partner |

- **For anyone else in the active tree,** such as an aunt, choose **Open cases for them** on their page. The agent then looks for their parents too.
- **How answers are found.** The agent reads every deposition for what it says about the person, and searches for the kinds of record that would answer the question. Those searches come after the ones for the parents.
- **The judge rules on each answer** and may name the records to look for next. This takes one request per case, and another when a new record speaks to it. Hearsay alone is never put to the judge.
- **You accept or reject.** Only accepted answers enter the tree. A rejected one does not come back from the same deposition. Both can be undone from the research trail.
- **An answered case stops searching,** but a new home, brother, sister or marriage found in a later record is still put to you.
- **Close a case** when there is nothing to find, such as an only child. You can reopen it.

The question of the parents is held to a stricter test, described next.

## How the parents case works

| Stage | What happens |
|---|---|
| Discovery | The agent searches your sources for leads and collects the artifacts worth examining |
| Deposed | A model reads each artifact and writes down what it says |
| Interrogated | The agent questions the artifact against what is known: dates, places, relatives, and whether this could be someone else of the same name |
| Testimony | What the artifact says about the parents, with the points for and against |
| Review | When the searches run dry, a model looks at what was tried and suggests others |
| Ruling | The judge finds the claim justified, not justified, or short of evidence, and writes the justification |
| Next leads | The judge names up to three records that would settle the case, and the agent looks for those first |
| Your decision | Approve, correct or deny. Your word is final, and it can be undone |

Two kinds of reasoning can justify a claim. **Deductive:** one record made at the time names both the person and the parents. **Inductive:** independent records each point the same way. An index entry, the certificate it was made from and another copy of either count as one record. A death certificate whose informant was no relative, such as a hospital, does not count as direct proof. The judge can hold a claim back, but cannot justify one that meets neither test.

**Appeals.** You can appeal a ruling from its case, with grounds if you have any. The judge hears the same testimony afresh and writes a new ruling, and the earlier one is kept in the case. Until then the earlier ruling stands. Your own approvals and denials stand whatever the judge rules. After an update that changes what the judge is asked, the Cases screen offers to appeal the older rulings on open cases together. Each appeal is one more request to your judge model. An appeal waits while no judge can hear it, such as when the spending limit is reached.

When a person's own records do not name the parents, the agent also looks for the records of brothers and sisters, taken from the tree or from a record that lists the children together. A sibling's record can make a claim probable but never justified by itself, because half-siblings share only one parent. The agent does not add siblings to the tree by itself. You can, from the artifact that names them.

**When a case runs dry,** the interrogation model reads what is known and every search already made, and suggests up to six more, such as another spelling of the surname or a kind of record nobody looked for. A suggestion must fit the name already known and only aims searches. It is never evidence. The case shows what the last review said. It also keeps up to three theories about the case, each with what speaks for and against it, and tests them again when something new is found. This takes one request per case, and another only when something new is known about the person.

**What the judge is told besides the testimony.** Who gave the information in a record, which records are copies, which records should have been found and were not, and who else of the same name appears in the records. The app sorts everyone of one name into the separate people they seem to be, by dates, places and relatives, and the case page shows that sorting.

**A second judge.** You can choose another model in Settings to hear the claims that hang by a thread: those the judge justified on little, those that are disputed, and those of a kind where you often overruled the judge. It is not told the first ruling. The lower of the two verdicts stands, so a second judge can only hold a claim back.

**Family and friends.** A household that appears in two censuses, each person the right number of years older, speaks for both pages being the same family. So does a witness, sponsor or neighbor who turns up in more than one of the family's records. Once other searches are spent, the agent also looks for the wills of such people if they died long ago.

**Second thoughts.** When something new speaks against parents you approved, such as a better record that names others, the case says so and asks whether to keep your approval or open the case again. The tree does not change until you answer, and the same evidence is not brought up twice.

**What the agent does first.** It opens the leads that look most like the person before the rest, and leaves the other results of a search once three in a row were about strangers, until its fresh searches are done. Searches and model work go on side by side, so neither a slow model nor a large pile of records holds up the searches.

**A question for you.** When an answer from the family would help more than another search, such as whether someone has died, when they were born or a maiden name, the home page asks for the one that would help most. "I don't know" is an answer too, and it is not asked again.

**Where it looks.** Sources that delivered for people of about the same place and time come first, and those that keep finding nothing come last. The agent knows roughly when each US state began recording births and deaths, so for earlier years it looks for a baptism or a burial instead. It knows that West Virginia was Virginia until 1863, that Danzig is now Gdańsk, and other such changes. A spelling of the surname that a good record used is searched for as well, and a search that gives a full page of results is followed to the next page, up to three. Lines with a probable claim get every other turn, because one more record may settle them.

**Everything in a document is taken down,** not only what concerns the family. Names, dates and relationships have fields of their own. All else becomes a detail: burials, causes of death, churches, employers, regiments, land, ships, certificate numbers, and what a page says of places and events. A detail may be about someone the record names or about nobody. Each page is asked about by itself, and long text in parts. The app then looks for lines nothing was taken from and asks the model about those once more, so a document takes one or two requests a page. In a PDF, the text and ruled tables stored in the file are used beside the picture of the page. On a full newspaper page, items that name nobody, such as advertisements, give only their headline.

Details are used in the research. Those that are facts, such as a burial or a residence, come with a claim or can be added to a person's page from the artifact. The review of a case that has run dry sees the rest, because a lodge or a regiment left records too.

Records read before version 3.23 were not read this way. The Artifacts page says how many there are and what reading them again would cost, and waits for you. It only adds: corrections, claims and rulings stay.

**How it reads.** The reader is told what to mind in each kind of record, such as the ditto marks of a census. A file of seven pages or more is leafed through first, in its own text or with the small model, so that the pages naming the family are read before the rest. All pages are read in the end. Words the reader was unsure of are read again from an enlarged part of the page, and so are the names and dates that OCR read differently, if you use it. The first reading is kept in a note beside the new one. When you correct a deposition, the app remembers which letters were confused and tells the reader next time. It keeps no names, and nothing from records about living people.

**Women are searched for under their married name first,** then under their maiden name. The married name comes from the husband in the tree, the latest one if there were several. Censuses of children at home and Dutch, Belgian and Italian registers list women by their maiden name, so only that is used there. For a search you run yourself, the maiden name is prepared once you report that the married name found nothing.

## Results

The Results page tells how well the agent does its work:

- **Benchmark.** Parents that are already known are hidden, and a separate agent has to find them, from the first search to the last ruling. It runs on a made-up family with look-alikes planted beside it, or on a copy of your own tree with the depositions already taken. Your tree is not touched. Run it before and after changing a model. It uses your models, so a hosted one costs what it usually does.
- **Your decisions and the judge's.** How often you agreed with each judge model, by kind of record. A judge you often overrule is marked.
- **Cost of a proven link,** in model requests, requests to sources and dollars, by person and by source.
- **Week by week.** Each Monday the agent sums up the last week: what was justified, what is stuck, what it cost and what waits for you.

The home page raises an alarm when something has been stuck for long, such as a source that has not answered for days. Work that keeps failing is left alone for longer each time, also after a restart, until you ask for it to be tried again.

## Trees, people and artifacts

- **Trees.** Keep as many as you like. One is active, and that is the one the agent researches. Someone added without a relationship is only under People.
- **The tree page** has three layouts. **Vertical** shows everyone, with ancestors above and descendants below. **Horizontal** and **Fan** show ancestors alone. Drag to move, scroll to zoom, and use the arrows on a card to open or close a branch. Select anyone to see, edit or add to their family without leaving the tree, or to view the tree from them. Trees of more than 300 people open with only the nearest branches showing.
- **A married woman's card** shows her married name, with her maiden name smaller underneath when both are known.
- **People** are shared by every tree. Each has a `personId`. When a second tree reaches someone already researched, it uses that person with everything known about them.
- **Artifacts** are the evidence: scans, pages and typed records. Each has an `assetId` and links to the people it concerns.

**Add the relatives an artifact names.** An obituary often lists brothers, sisters, aunts and uncles. Open the artifact, or its testimony in a case, and choose **People this names**. Anyone not in the tree can be added there, filled in from the deposition and tied to your family by the relationships it gives. Check the names and relationships first, because you are the one confirming them. This works for hearsay too, and it can be undone from the research trail. An obituary deposed before version 3.3 may lack brothers, sisters and other relatives, so add those relationships to its deposition, or depose it again.

## Conflicts and deductions

**Conflicts** lists entries in the tree that cannot all be true, for you to settle:

- two different dates or places for one birth, baptism, death or burial
- dates out of order, such as a residence years after a death
- a parent too young, too old or no longer alive when the child was born
- relationships that contradict each other
- claims that name different parents, which you decide in the case

Say which entry is right or wrong, enter the true date or place, or keep them all if it is not a conflict. A fact that loses is **set aside**: it stays on the person's page with its source, but the tree, the searches and the models no longer use it. Dates that overlap, such as `1842` and `abt 1843`, are not a conflict, and neither is a state beside a town within it.

The agent helps with each one, but only you settle it:

- **The judge advises.** It weighs the sources behind each entry and says which is more likely right, or that it is not sure. This takes one request per conflict, and another when a new record speaks to it. Conflicts over a relationship, a rejected deduction or whether someone is living rest on your own word, so it does not advise on those.
- **It looks for the record that would settle it.** The judge names the records, and the agent searches for them in turn with its other work. Without a judge, it looks for a birth or death record around the disputed dates. Records only you can open are prepared under **Leads**.
- **Records you already hold are checked too.** Any that give the disputed date are listed, and you can go by one of them.

**Deductions** lists what must be true if the relationships in your tree are: the sister of your father must be your aunt. Accept or reject each one.

- **Accepted,** it is shown on both people's pages for as long as the relationships behind it stand. If a recorded brother or sister lacks a parent the other has, accepting adds that parent to the tree.
- **Rejected,** it becomes a conflict that lists everything it rests on, because one of those must be wrong.

Deductions follow fixed rules, not a model's opinion, and never rest on a claim you have not approved. The page starts with your starting person. Its other tab covers everyone in the tree, which can be a long list. Every decision on both pages can be undone from the research trail.

**Estimated dates,** the third tab, gives likely years for people whose dates are missing, worked out from their parents, brothers and sisters, marriage and children. They are marked as estimates on the person's page and the tree. They are never stored, never shown to a model or used as evidence, and go away once a date is known.

## Models

| Provider | Address | Notes |
|---|---|---|
| Ollama on this computer | `http://host.docker.internal:11434/v1` | Ollama must accept connections from Docker. On Linux, set `OLLAMA_HOST=0.0.0.0` for Ollama and keep port 11434 closed to your network. |
| Ollama in Docker | `http://ollama:11434/v1` | Start it with `docker compose --profile ollama up -d`, then `docker compose exec ollama ollama pull <model>`. It runs on the processor unless you add GPU access to `compose.yaml`. |
| OpenAI | filled in for you | Needs an API key. |
| Anthropic | filled in for you | Needs an API key. |
| Another endpoint | its `/v1` address | Anything that speaks the OpenAI chat format, such as LM Studio, vLLM or OpenRouter. |

For Ollama outside Docker, set `OLLAMA_CONTEXT_LENGTH=16384`. The usual default is too short for a page of records.

**Choose models** beside an endpoint lists what that endpoint offers. Tick a model to enable it, and it can then be given a job: taking depositions, interrogating or judging. If an endpoint does not list its models, type the name instead. Prices and the longest answer are set for each model.

One model can take depositions, another can interrogate, and a third can judge. A judge that differs from the interrogator gives a more independent ruling. Run "Test judging" again after you change the judge. Hosted models have a monthly spending limit, which you set in Settings along with each model's prices. It is shared out over the days of the month, so that a busy first week does not use it all: once a day's share is spent, hosted models rest until midnight UTC while the searches go on, and what a day leaves over goes to the later ones. Tests you start yourself need only the monthly limit. You can turn the sharing out off.

Each job can also have a backup model, which steps in when the first one is down, has spent its share, or may not be shown a private record. A local model as backup keeps the research going once a hosted one has reached its limit. A small, quick model can take the easy interrogations: those where the record states the parents, two or more things fit and nothing speaks against it. Any doubt it has goes to the main model. It also looks through long lists of leads, so that those clearly about someone else are opened last. None is dropped. OpenRouter's prices are filled in when you enable a model.

## OCR

OCR is an optional second reader for scans and photos, off by default. An OCR model copies the text of each image by itself, and the artifact's page then shows its copy and points out where a name, age or year differs from the deposition. A difference means one of the two is wrong, so look at the scan. OCR never changes a deposition or a ruling.

Turn it on under Settings, OCR, and choose a model. **Nothing is downloaded until you do both.** The model and the program that runs it ([llama.cpp](https://github.com/ggml-org/llama.cpp), about 25 MB) then go into the `models` volume, not into the image.

| Model | Download | Memory | License | Names right in our test |
|---|---|---|---|---|
| LightOnOCR-2 1B | 1.1 GB | 3 GB | Apache 2.0 | 18 of 38 |
| GLM-OCR | 1.4 GB | 3 GB | MIT | 23 of 38 |
| Chandra OCR 2 | 3.4 GB | 6 GB | Modified OpenRAIL-M: personal use, research and small companies | 21 of 38 |
| Churro 3B | 2.8 GB | 4 GB | Qwen Research License: non-commercial research only | 20 of 38 |

The test was one handwritten 1950 census sheet, so small differences mean little. You accept a model's license when you choose it, and it binds you even though this app is MIT.

- **It is slow without a graphics card.** Downloaded models run on the processor, and a census page can take a quarter of an hour or more. The agent carries on with its research meanwhile. OCR keeps to the working hours and stops while the agent is paused.
- **To use your graphics card,** enable an OCR model on an endpoint of yours, such as `glm-ocr` in Ollama, and choose it from the same list. Nothing is downloaded by the app then. On a Mac this is the only way to use the graphics chip, because Docker cannot reach it.
- **What it reads:** images that have a deposition you have not checked yet. Records kept away from models are left alone, and the privacy and spending rules apply to a hosted endpoint.
- **To free the space,** turn OCR off or switch model, then choose **Delete its files**.

## Sources

Turn each one on or off under Sources. Select a source's name for its key, usage rules and details.

| Source | How it works |
|---|---|
| Library of Congress newspapers | The agent searches it |
| National Archives Catalog | The agent searches it with your free key, and you open what it finds |
| WikiTree, Wikidata, Internet Archive books | The agent searches them for clues, which never count as proof |
| Digital Public Library of America | The agent searches it with your free key, and you open what it finds |
| Web search | The agent searches the web and reads what it finds, for clues. [Off until you turn it on](#web-search) |
| 1950 census | The agent searches the names and downloads the pages that fit |
| 1940 census | You look up where the family is listed, and the agent downloads the page |
| Your own papers, FamilySearch, Find a Grave | The agent prepares the search and you bring back the result |
| Old Fulton New York Postcards | The same, for people who died in New York |
| Ancestry, Newspapers.com, MyHeritage | The same, off until you turn them on, and always after the free ones |

These are used only for people with a place in that country:

| Country | Searched by the agent | Prepared for you |
|---|---|---|
| Netherlands, Belgium | Open Archives, whose records name both parents | |
| Australia | Trove newspapers, with your free key | |
| UK, Ireland | UK National Archives catalog | FreeREG, FreeBMD, Irish Genealogy, Irish census 1901 and 1911 |
| Canada | | Library and Archives Canada |
| Italy, Germany, Austria, Poland, Norway | | Antenati, Matricula, Geneteka, Digitalarkivet |
| Any of these in Europe | | Statue of Liberty passenger lists |

A login does not make the prepared sources automatic, because those sites do not permit programs or offer no connection for them. FamilySearch and Newspapers.com also bar AI use, so you [paste or type in](#bring-in-what-you-found) what those records say and it never goes to a model.

### Bring in what you found

Open a prepared search under Leads, find the record, then choose **Paste what I found**. A person's page has **Paste a link or record** for anything else you come across. There are five ways, and each fills in a form for you to check:

| Way | Best for |
|---|---|
| **One-click button.** Drag it from the paste page to your bookmarks bar once, then press it on any record page | FamilySearch and other sites that need a sign-in |
| **The copied page.** Select everything on the record's page, copy it and paste it | The same, in any browser |
| **A PDF.** Print the record's page with "Save as PDF" and drop it in. The PDF is kept with the record | The same, when you want to keep the page as it looked |
| **A file from the inbox.** Put the PDF into the [inbox folder](#the-inbox), then pick it from the list, latest first. It appears within about 10 seconds, even while the page is open | The same, without looking for the file in your browser |
| **The link** | Pages that open without a sign-in and let programs read them |

Plain code fills in the form, never a model, so this fits FamilySearch's rules on AI. Nothing is saved until you press **Save record**, which also links the record to the person and finishes the search. A scan or photo has no text for plain code to read. It is linked and the search finished all the same, and the agent deposes it. If the site you searched bars models, you type in what it says instead.

If a linked page is not laid out as a record, the part that names the person is kept as hearsay instead.

### Web search

Turn it on under Settings, Web search. It works with:

- **SearXNG**, your own or another. Enter its address, such as `http://host.docker.internal:8888` for one on this computer. SearXNG refuses programs by default, so add `json` to its `settings.yml` and restart it:

  ```yaml
  search:
    formats: [html, json]
  ```

  If SearXNG listens only on `127.0.0.1`, Docker cannot reach it on Linux. If you have none, run `docker compose --profile searxng up -d` and use `http://searxng:8080`.
- **Brave Search API**, with a key. Brave charges for searches beyond its free monthly credit.

The agent opens up to five pages from each search and keeps the part near the name. It follows each site's `robots.txt`, never opens addresses on your own network, and skips people-finder and social sites. Pages of a source whose rules keep programs out are left as links for you. A web page is hearsay and never proves a parent by itself.

### Override a source's usage rules

FamilySearch, Find a Grave, Ancestry, Newspapers.com, MyHeritage and the National Archives Catalog each have a switch under Sources, off by default. It shows what the site's terms ask and what changes:

- What you bring from the source can go to your model. This applies to what you add while the switch is on.
- The agent opens the prepared search itself and reads what it finds, as clues. If it gets anything, that search is not prepared for you.
- For the National Archives Catalog, it downloads the scans instead of only listing them.

It does not sign in, solve puzzles or hide that it is a program. Most of these sites need a sign-in or a real browser, so expect many searches to come back to you. The site may act on a breach of its terms, such as by blocking your address or closing your account, and that risk is yours.

To add a source, see [docs/CONNECTORS.md](docs/CONNECTORS.md).

## What it will and will not do

- Each link is marked possible, probable or justified, with the artifact, the testimony and the ruling.
- A claimed ancestor appears in the tree as claimed once the judge has ruled. The agent looks one generation past it and then waits for you.
- Clues never place anyone in the tree unless you approve them.
- Denied links are remembered. Approvals and denials can be undone from the research trail.
- It does not search online for people who may be living, siblings included, and it keeps them from hosted models unless you change that.
- You can allow research on one such person from their page. The agent then searches for them as widely as for someone who has died, web search included. The records it finds stay away from hosted models while that privacy setting is on, so they wait for a local model.
- Hosted models do receive the records and family details they are asked about. That includes published pages, such as the 1950 census, which can name strangers who are still living. Local models keep them on your network.

## Your files

| Folder | Holds |
|---|---|
| `data` | Trees, people, artifacts, settings and [daily backups](#backups). Keep it on a local disk, not a network share. |
| `secrets` | The key that unlocks your saved API keys. Back it up apart from `data`. |
| `inbox` | Drop scans, PDFs and text files here, in subfolders if you like. See [The inbox](#the-inbox). |

OCR models are kept in a Docker volume called `models`. They can be downloaded again, so they are not backed up.

Artifacts are filed by `assetId`, with the original untouched and previews kept apart:

```
data/library/originals/ab/cd/<assetId>.jpg
data/library/thumbs/ab/cd/<assetId>_thumbnail.jpg
```

### The inbox

A file dropped into `inbox` is moved into `data/library` within about 10 seconds, even while the agent is paused, and then waits to be deposed like any upload. It leaves the inbox only after the stored copy has been read back and found identical.

- **A file that cannot be added stays in the inbox**, because the app holds no copy of it. The Artifacts page lists each one and why.
- After that, the app holds the file. Deleting its artifact deletes it, apart from any [backup](#backups) already made.
- Subfolders are removed about a minute after they are emptied.
- Files that versions before 3.15 added and left behind are cleared the same way. If you deleted the artifact of one, the file stays, so that it is not lost.
- It takes JPEG, PNG, TIFF, WebP, GIF, PDF and plain text, up to 60 MB each. Hidden and half-downloaded files are skipped.
- The same file twice is kept once.
- A page printed to PDF from FamilySearch is read without a model, because FamilySearch bars AI use of its records. A scan or photo does not say where it came from, so upload those from FamilySearch in the browser and tick **Keep it from every model**.
- For a record that names someone who may be living, upload it in the browser too, where you can keep it from hosted models.

### Backups

Once a day the app backs up to `data/backups`:

- **Trees and research:** a full copy each day. The last 14 daily copies are kept.
- **Original records:** one copy of each, made once and checked against the original, so the records take up twice their size on disk. Previews are left out because the app makes them again.

A record you delete stays in the backups until every kept backup that mentions it is gone. Backups you make with **Back up now** are kept until you delete them from the folder.

The backups sit on the same disk as the app, so **copy `data/backups` and `secrets` to another drive** now and then, and store the two apart. `data/config.yaml` holds your settings and `data/connectors` any sources you added. Neither is in the backups, so copy them too if you want to keep them.

**Restore a backup:**

1. Run `docker compose down`.
2. On a new computer, first put your copies of `backups` and `secrets` in place, as `data/backups` and `secrets`.
3. Delete `data/genealogy.sqlite3-wal` and `data/genealogy.sqlite3-shm` if they exist.
4. Copy the file you want from `data/backups` to `data/genealogy.sqlite3`.
5. Run `docker compose up -d`. The app puts back any original record that is missing.

**Update:** run `docker compose down`, copy the `data` folder, then `git pull` and `docker compose up -d --build`.

**From version 2 to 3:** your tree, records and decisions carry over at the first start, and your tree becomes the active one. Uploaded files move into `data/library`, so version 2 can only be used again with the copy of `data` you made first.

**From version 3.1 to 3.2:** your endpoints, keys, models and their jobs carry over at the first start. Version 3.1 cannot read the settings file once 3.2 has saved it, so going back needs your copy of `data`.

**From version 3.2 to 3.3:** the database changes format at the first start, after a backup. Version 3.2 cannot open it afterwards, so going back needs your copy of `data`.

**From version 3.5 to 3.6:** the database changes format at the first start, after a backup. Version 3.5 cannot open it afterwards, so going back needs your copy of `data`.

**To version 3.23:** the database changes format at the first start, after a backup. Earlier versions cannot open it afterwards, so going back needs your copy of `data`.

**To version 3.8 or 3.9:** the database changes format at the first start, after a backup. Earlier versions cannot open it afterwards, so going back needs your copy of `data`.

## Settings in a .env file

The defaults are built into the program, so you need no file. To change some, copy the template and remove the `#` in front of the ones you want:

```sh
cp .env.example .env
```

`.env` wins over what was set in the browser, which wins over the program's default. The browser shows which settings `.env` has fixed. Run `docker compose up -d` to apply a change.

| Name | Use | Default |
|---|---|---|
| `PORT` | Port on your computer | 8080 |
| `PUID`, `PGID` | The user and group that own the files | 1000 |
| `GENEALOGY_HOSTS` | Names other devices use to reach the app | none |
| `MODEL_NAME` | One model for every job. The other `MODEL_` settings need it. | none |
| `MODEL_PROVIDER`, `MODEL_URL`, `MODEL_API_KEY` | `openai` for any OpenAI-style endpoint, or `anthropic` | `openai` |
| `MODEL_HOSTED` | Whether the privacy and spending rules apply | from the address |
| `MODEL_PRICE_IN`, `MODEL_PRICE_OUT` | US dollars per million tokens | 0 |
| `MODEL_MAX_TOKENS`, `MODEL_TIMEOUT` | Longest answer, and seconds to wait | 16000, 600 |
| `OCR`, `OCR_MODEL` | Turn OCR on, and the model to download: `lightonocr-2`, `glm-ocr`, `chandra-ocr-2` or `churro-3b`. Naming one accepts its license. | false, none |
| `MONTHLY_LIMIT` | US dollars a month for hosted models | 10 |
| `SPREAD_BUDGET` | Give each day an equal share of what is left of the monthly limit | true |
| `WITHHOLD_LIVING` | Keep people who may be living from hosted models | true |
| `TZ`, `WORK_FROM`, `WORK_TO` | Time zone and working hours | UTC, 0, 24 |
| `GENERATIONS` | Generations of ancestors to find | 4 |
| `RECHECK_DAYS` | Days before an old search is repeated. One that keeps finding nothing new waits twice as long each time, up to a year | 30 |
| `OPEN_REQUESTS` | Most prepared searches waiting for you | 5 |
| `SOURCES_ON`, `SOURCES_OFF` | Source ids, separated by commas | see `.env.example` |
| `SOURCES_OVERRIDE` | Source ids whose usage rules are set aside | none |
| `USER_AGENT` | The user-agent sent to the sites the app visits. `robots.txt` is still followed. | `genealogy-agent/` and the version |
| `NARA_API_KEY`, `TROVE_API_KEY`, `DPLA_API_KEY` | Free keys for those sources | none |
| `WEB_SEARCH` | Search the web | false |
| `WEB_SEARCH_PROVIDER`, `SEARXNG_URL`, `BRAVE_API_KEY` | `searxng` with its address, or `brave` with its key | `searxng` |

### Open it from another device

The app answers only on this computer. To open it from elsewhere, put it behind something that adds HTTPS, such as Tailscale Serve or Caddy, and set `GENEALOGY_HOSTS` to the name you use, for example `GENEALOGY_HOSTS=tree.example.net`. Avoid opening the port directly, because your password would travel unencrypted.

## If something goes wrong

- **"The app cannot write to…"**: set `PUID` and `PGID` to the numbers from `id -u` and `id -g`, then run `docker compose up -d`.
- **Forgot the password**: `docker compose exec app python -m genealogy_agent reset-password`
- **The model cannot be reached**: inside Docker, `localhost` means the container. Use `host.docker.internal`.
- **An endpoint refuses its key, is out of credit or does not know the model**: Home says so, and nothing is lost. The work waits and carries on once the endpoint answers. Work given to your other endpoints goes on meanwhile.
- **One record or search keeps failing**: it is set aside and the rest carries on. The research trail says which. A search or lead is given up only if its source answers others in the meantime.
- **Records were interrogated or judged by the rules alone**, because no model was set or the spending limit was reached: open claims are put to the model once it is available.
- **Anything else**: `docker compose logs app`

## Work on the code

Python 3.12 or newer.

```sh
python -m venv .venv && . .venv/bin/activate
pip install -e '.[dev]'
pytest && ruff check .
mkdir -p data inbox
GENEALOGY_DATA=data GENEALOGY_INBOX=inbox GENEALOGY_KEY_FILE=secrets/key python -m genealogy_agent
```

The reasoning behind the design is in [docs/REBUILD_PLAN.md](docs/REBUILD_PLAN.md).
