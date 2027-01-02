# Genealogy agent

A research agent that works on your family tree around the clock, on your own computer, with the AI model you choose. It takes the open questions about your family one by one, such as who someone's parents were or where they were born: it searches for records, reads them, checks that they are about the right person, and gives an answer with its reasons. You approve or reject each answer.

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
4. **Press "Test deciding"** on the model that will decide the answers. It answers ten made-up questions, some of them about strangers with the right name. A model that accepts one of those, or gets more than two wrong, does not decide. If you skip this, the agent runs the test itself once there is something to decide.
5. **Add records** you already have, in the browser or by dropping files into the `inbox` folder. Certificates, family Bible pages and obituaries are the best start.

**Finding your way.** The bar at the top has one link for each part of the app, and it says on every screen what the agent is doing.

| Page | What it is for |
|---|---|
| **Home** | What waits for you, the ancestors found so far, and what the agent did last |
| **Review** | **For you** has everything that needs you, sorted by what you have to do. Questions, Conflicts, Relationships and To look up show one kind each, and **With the agent** shows what it is still working on. Decide from a list, or [go through them one at a time](#reviewing) |
| **Tree, People, Records** | Your family, and the scans, pages and typed records about them |
| **Agent** | Activity, History, Results, Sources and [Logs](#logs) |
| **Settings** | Models, research, privacy, spending and the rest |

The agent then works by itself. **Agent, Activity** shows each job as it happens, with the ones still waiting above the finished ones. Click a heading in the list to fold that group away. Select a job to see its steps, and click a step to open it. For each request to a model, the page shows **what was sent to the model** beside **the model's answer**, laid out for reading or as the exact text. The answer page of a question links to the job behind it. The app keeps this for the latest 1,000 requests, in your `data` folder. It never keeps API keys, and it says how many pictures went along without storing them again. Deleting a record also deletes what was sent about it.

A model that already knows the Kennedys can give right answers without reading anything. Use the sample to learn the app, and the two tests or your own records to judge a model.

## What the agent asks

Questions open by themselves for the starting person and every direct ancestor you have confirmed, as far back as the generations set in Settings:

| Question | Answered when the tree has |
|---|---|
| Who were their parents? | Both parents, whether you entered, imported or approved them |
| When and where were they born? | A birth with an exact year and a place |
| When and where did they die? | The same for the death. Not asked about anyone who may be living |
| Where did they live? | At least one residence |
| Did they have brothers or sisters? | At least one |
| Who did they marry? | At least one husband, wife or partner |

- **For anyone else in the active tree,** such as an aunt, choose **Research them** on their page. The agent then looks for their parents too.
- **How answers are found.** The agent checks every record it has read for what it says about the person, and searches for the kinds of record that would answer the question. Those searches come after the ones for the parents.
- **A model decides on each answer** and may name the records to look for next. This takes one request per question, and another when a new record speaks to it. Secondhand sources alone are never put to it.
- **You approve or reject.** Only approved answers enter the tree. A rejected one does not come back from the same record or a copy of it. Both can be undone under History.
- **What you put in is taken as known.** If you enter a person's parents, the agent does not search for them, ask about them or prepare searches to prove them, and it removes any that were waiting. With one parent entered, it looks only for the other. The same goes for a birth, death, home, brother, sister or marriage you enter. To have it look for proof of parents you entered as well, turn that on under Settings, Research.
- **It still looks for the rest.** A person whose parents are known is searched for only while another question about them is open, and whatever else the records say, such as a brother of their father, is put to you.
- **A record that says something else** than you entered, such as other parents or another birth date, is put to you as a conflict. Nothing changes until you choose.
- **An answered question stops the searching,** but a new home, brother, sister or marriage found in a later record is still put to you.
- **Close a question** when there is nothing to find, such as an only child. You can reopen it.

The question of the parents is held to a stricter test, described next.

## How the parents are found

| Stage | What happens |
|---|---|
| Search | The agent searches your sources and collects the records worth examining |
| Read | A model reads each record and writes down what it says |
| Double-check | A model compares the record with what is known: dates, places, relatives, and whether this could be someone else of the same name |
| What the records say | What each record says about the parents, with the points for and against |
| Second plan | When the searches run dry, a model looks at what was tried and suggests others |
| The agent's answer | A model finds the parents well supported, not proven enough yet, or not supported, and writes why |
| Records to look for next | It names up to three records that would settle the question, and the agent looks for those first |
| Your decision | Approve, correct or reject both parents, or decide on one. Your word is final, and it can be undone |

**What proves a parent.** It takes two independent records that agree. One must state the parents and be surely about this person: it shares at least two things with them that few others of the name would, such as the day of birth, a town, or a husband, wife or child. One such record alone makes the parents likely, not proven. A record that shares only a name, a year and a state could be about someone else, so its parents are shown on the question but not put in the tree. The rules set the most an answer can reach, and without a model to weigh the records nothing is proven. An index entry, the certificate it was made from and another copy of either count as one record. A death certificate whose informant was no relative, such as a hospital, cannot be the one that states the parents. The model can hold an answer back, but cannot lift one above what these rules allow.

**Deciding.** Choose "Decide on one parent" to approve or reject the father or the mother alone. The other stays a question of its own. "Not sure yet" takes a suggestion off your lists until another record speaks to it, while the search goes on. If you reject, you can say what is wrong:

- **The record is about someone else:** it is not used for this person again.
- **Right person, but not their parents:** what else it says about them, such as a date of birth, can still be used.
- **The record was misread:** the agent reads it again, and nothing is held against the parents.
- **I know who the parents were:** add them on the person's page.

When 20 suggested parents wait for you, the agent researches nobody new and looks for more about those people only. You can change the number in Settings.

**A second look.** You can ask the agent to look at a question again, and say why if you like. The model weighs the same records afresh and writes a new answer, and the earlier one is kept with the question. Until then the earlier answer stands. Your own approvals and rejections stand whatever the model says. After an update that changes what the model is asked, the Questions page offers to take a second look at the older answers together. Each one is one more request to your model. A second look waits while no model can take it, such as when the spending limit is reached.

When a person's own records do not name the parents, the agent also looks for the records of brothers and sisters, taken from the tree or from a record that lists the children together. A sibling's record can make an answer probable but never well supported by itself, because half-siblings share only one parent. The agent does not add siblings to the tree by itself. You can, from the record that names them.

**When the searches run dry,** the model that double-checks reads what is known and every search already made, and suggests up to six more, such as another spelling of the surname or a kind of record nobody looked for. A suggestion must fit the name already known and only aims searches. It is never evidence. The question's page shows what the last review said. It also keeps up to three theories, each with what speaks for and against it, and tests them again when something new is found. This takes one request per question, and another only when something new is known about the person.

**What the model is told besides what the records say.** Who gave the information in a record, which records are copies, which records should have been found and were not, and who else of the same name appears in the records. The app sorts everyone of one name into the separate people they seem to be, by dates, places and relatives, and the question's page shows that sorting.

**A second opinion.** You can choose another model in Settings to weigh the answers that hang by a thread: those accepted on little evidence, those that are disputed, and those of a kind you often rejected. It is not told the first answer. The more careful of the two stands, so a second opinion can only hold an answer back.

**Family and friends.** A household that appears in two censuses, each person the right number of years older, speaks for both pages being the same family. So does a witness, sponsor or neighbor who turns up in more than one of the family's records. Once other searches are spent, the agent also looks for the wills of such people if they died long ago.

**Second thoughts.** When something new speaks against parents you approved, such as a better record that names others, the question's page says so and asks whether to keep your approval or open the question again. The tree does not change until you answer, and the same evidence is not brought up twice.

**One person at a time.** The agent researches one person as far as it can before it goes on to the next, starting with those nearest to the starting person. That means every search its sources allow, opening what they find, reading and weighing it, and following up on what it says. It then prepares the searches only you can do and moves on without waiting for you.

- It waits with the same person while a source pauses for up to half an hour, or while records found for them can still be read. If a source is down for longer, has reached a limit you set, or no model can read, it goes on to the next person.
- What was left undone is taken up again after the person it has moved on to, nearest first.
- Old searches are repeated only once everyone has had their turn.
- A restart does not change whose turn it is. **Up next** in the Action log shows the order.

**What the agent does first.** It opens the search results that look most like the person before the rest, and leaves the other results of a search once three in a row were about strangers, until its fresh searches are done.

**Reading and searching keep step.** Searches and model work go on side by side, but a fast search could bury a slow model in records. So while any wait to be read, the agent reads three before each new search. A long file counts once for each part read. With 50 waiting, it stops searching and downloading until 25 are left. If nothing can be read, for example because the model is down or the spending limit is reached, it goes on searching until 50 are waiting. Records you add yourself are always accepted and are read first, then those found for the person being researched. Yours count toward the 50 too. Change both numbers under Settings, Research, or in `.env`.

**A question for you.** When an answer from the family would help more than another search, such as whether someone has died, when they were born or a maiden name, the home page asks for the one that would help most. "I don't know" is an answer too, and it is not asked again.

**Where it looks.** Sources that delivered for people of about the same place and time come first, and those that keep finding nothing come last. Finds you have yet to open do not count against a source. The agent knows roughly when each US state began recording births and deaths, so for earlier years it looks for a baptism or a burial instead. It knows that West Virginia was Virginia until 1863, that Danzig is now Gdańsk, and other such changes. A spelling of the surname that a good record used is searched for as well, and a search that gives a full page of results is followed to the next page, up to three. Of two people equally near to the starting person, the one with a probable answer goes first, because one more record may settle it.

**Everything in a document is taken down,** not only what concerns the family. Names, dates and relationships have fields of their own. All else becomes a detail: burials, causes of death, churches, employers, regiments, land, ships, certificate numbers, and what a page says of places and events. A detail may be about someone the record names or about nobody. Each page is asked about by itself, and long text in parts. The app then looks for lines nothing was taken from and asks the model about those once more, so a document takes one or two requests a page. In a PDF, the text and ruled tables stored in the file are used beside the picture of the page. On a full newspaper page, items that name nobody, such as advertisements, give only their headline.

Details are used in the research. Those that are facts, such as a burial or a residence, come with the suggested parents or can be added to a person's page from the record. The review of a question whose searches have run dry sees the rest, because a lodge or a regiment left records too.

Records read before version 3.23 were not read this way. The Records page says how many there are and what reading them again would cost, and waits for you. It only adds: corrections, suggestions and answers stay.

**How it reads.** The reader is told what to mind in each kind of record, such as the ditto marks of a census. A file of seven pages or more is leafed through first, in its own text or with the small model, so that the pages naming the family are read before the rest. All pages are read in the end. Words the reader was unsure of are read again from an enlarged part of the page, and so are the names and dates that OCR read differently, if you use it. The first reading is kept in a note beside the new one. When you correct what was read, the app remembers which letters were confused and tells the reader next time. It keeps no names, and nothing from records about living people. A date or age that is not in the text it copied is shown with a note, and does not count until you have checked it.

**Letting the model choose (off by default).** The agent plans its searches by fixed rules and works through them in order. If you turn on "Let the model choose what to search next" in Settings, the model picks up to three steps from that list, and is asked again when they are done or something new is found. It cannot write searches of its own, so every limit and rule still holds. If it fails or gives no usable answer, the usual order goes on. Whether this helps depends on your model, and it takes more requests. Run the benchmark "Choosing searches" first, which tries both ways.

**It knows which records should exist.** For each country the app holds when births and deaths were registered, which censuses can be searched and who keeps the records. It looks for a baptism where there were no birth records yet. A question's page lists the records that should exist under "Where the records are", with the sources that cover each one. If no source you have turned on covers one, it says "Not searchable here" and whom to ask, which is not the same as having looked and found nothing. So far it knows the United States, Canada, Australia, Ireland, England, Wales, Scotland, the Netherlands, Belgium, Germany, Austria, Poland, Italy and Norway.

**Women are searched for under their married name first,** then under their maiden name. The married name comes from the husband in the tree, the latest one if there were several. Censuses of children at home and Dutch, Belgian and Italian registers list women by their maiden name, so only that is used there. For a search you run yourself, the maiden name is prepared once you report that the married name found nothing.

## Results

The Results page tells how well the agent does its work:

- **The models you use now.** For each job, whether its model passed its last test. A model that decides must not accept a stranger even once, and Home warns you while yours has not shown that.
- **Benchmark.** Parents that are already known are hidden, and a separate agent has to find them, from the first search to the last answer. It runs on a made-up family with look-alikes planted beside it, on that family with few searches allowed, to see whether your model chooses them well, or on a copy of your own tree with the records already read. Your tree is not touched. Run it before and after changing a model. It uses your models, so a hosted one costs what it usually does.
- **Your decisions and the agent's.** How often you agreed with each model that decides, by kind of record. One you often overrule is marked.
- **Cost of a proven link,** in model requests, requests to sources and dollars, by person and by source.
- **Week by week.** Each Monday the agent sums up the last week: what was well supported, what is stuck, what it cost and what waits for you.

The home page raises an alarm when something has been stuck for long, such as a source that has not answered for days. Work that keeps failing is left alone for longer each time, also after a restart, until you ask for it to be tried again.

## Trees, people and records

- **Trees.** Keep as many as you like. One is active, and that is the one the agent researches. Someone added without a relationship is only under People.
- **The tree page** has three layouts. **Vertical** shows everyone, with ancestors above and descendants below. **Horizontal** and **Fan** show ancestors alone. Drag to move, scroll to zoom, and use the arrows on a card to open or close a branch. Select anyone to see, edit or add to their family without leaving the tree, or to view the tree from them. Trees of more than 300 people open with only the nearest branches showing.
- **A married woman's card** shows her married name, with her maiden name smaller underneath when both are known.
- **People** are shared by every tree. Each has a `personId`. When a second tree reaches someone already researched, it uses that person with everything known about them.
- **Records** are the evidence: scans, pages and typed records. Each has an `assetId` and links to the people it concerns.
- **Addresses** name everything by its full ID, such as `#/leads/person/<personId>`, `#/artifacts/item/<assetId>` and `#/tree/<treeId>`. A row number in an address opens nothing.

### Family files

Import a GEDCOM (`.ged`) file when you start a tree, and export or print a tree under **Trees**.

- **What comes in:** people, names, events with their sources and notes, causes of death, marriages with their source and notes, relationships such as cousins, and every set of parents. An event the app has no type for becomes "Something else", with its name. Whatever is left out is listed after the import.
- **Photos:** a family file only names them. Put the file and the photos together in one zip and import that. Papers such as certificates are not photos, so add those under Records, where the agent reads them.
- **The family report** is a page with someone's ancestors, generation by generation, with photos and numbered sources. Print it, or save it as a PDF from your browser. People who may be living are left out unless you tick them.

### One person entered twice

**People** lists pairs that may be one person: names that fit, and births within three years of each other. Choose **Merge them**, or **Two people** and the pair is not offered again. For any other pair, use **More, Merge with another entry** on a profile.

- Facts, names, records, photos and relatives of both are kept. Where the two disagree, both facts stay and become a conflict for you to settle.
- If they have different parents in the tree, merge the parents first, or remove the wrong one.
- It can be undone under History. The searches already made then stay with the one who was kept, so the other is searched for again.

### More than one set of parents

Under **Family** on a profile, add an adoptive, foster, step or other parent beside the father and mother. All are shown on the tree and exported, but only one line is researched. **Research this line** changes which. From a family file, the parents by birth are the ones researched. A record that names a parent you already have beside that line is not a conflict.

**Add the relatives a record names.** An obituary often lists brothers, sisters, aunts and uncles. Open the record, or what it says in a question, and choose **People this names**. Anyone not in the tree can be added there, filled in from the record and tied to your family by the relationships it gives. Check the names and relationships first, because you are the one confirming them. This works for secondhand sources too, and it can be undone under History. An obituary read before version 3.3 may lack brothers, sisters and other relatives, so add those relationships yourself, or have it read again.

**People found in records are suggested on the tree page.** When a record ties someone to your family who is not in the tree, they appear there on a dashed card marked **Add to the tree?**, and the person icon in the tree tools shows how many are waiting. Choose the icon for the list. Opening a card or a name shows what the record says, ready to correct and add, with the relationships it gives.

- Nobody is added until you press **Add to the tree**, and it can be undone under History.
- **Don't suggest again** keeps someone away, whichever record names them next.
- A record the agent fetched counts only once someone in it is matched to your family, because it may be about a namesake.
- One person named in several records is one suggestion. Someone who may already be here under another name is only in the list, with the question of whether it is the same person.
- **Show them on the tree** in the list turns the dashed cards off.

### A person's profile

Each person has a profile with three tabs. **Facts** has their life in order of time, with the sources and the family beside it. **Records** has what is linked to them, and **Research** has the questions the agent is working on.

What you save here decides what the agent looks for:

- **The round picture** opens their photos. Add some and choose the portrait, which also shows on the tree. Photos are saved again without the data a camera adds, such as the place, and no model ever sees them.
- **Edit facts** changes the name, sex, birth, death and notes, and has a menu for each of these:

  | Menu | Choices besides "Not known" |
  |---|---|
  | Marriage | Never married; had a partner, never married; married; divorced; widowed; remarried; divorced and remarried; widowed and remarried |
  | Children | No children; had children; had more than your tree shows; all are in your tree |
  | Brothers and sisters | None, an only child; had some; had more than your tree shows; all are in your tree |
  | Military service | Never served; registered for the draft only; served; served and drew a pension; died in service |
  | Moving to another country | Never moved; moved; moved and became a citizen; moved, never became a citizen; moved away and came back |
  | Baptism | Never baptized; baptized as a baby; baptized when older |
  | Grave | No grave; cremated, no grave; lost at sea or never found; cremated, ashes buried; buried; buried without a gravestone |
  | Obituary | No obituary; had an obituary; you already have it |
  | Will or estate | No will or estate; left a will; left no will, but an estate was settled; you already have the papers |

  A choice that something never happened drops the searches and questions it rules out, and a found record that says otherwise counts as a sign of someone else. A choice that it did happen opens a question under Research and searches for the record that answers it, such as the divorce record, the pension file or a second marriage.
- **Add a fact** enters something that did happen, such as a home, a job, a marriage or another name. Its dates and places narrow the searches.
- Changing a fact that came from a record sets the record's version aside and enters yours.

Setting something back to "Not known" lets the agent look for it again. If you save "Never married" for someone the tree has married, both are kept and the contradiction is listed under Conflicts. Only you or a file you import can make these choices, never the agent.

## Conflicts and relationships

**Conflicts** lists entries in the tree that cannot all be true, for you to settle:

- two different dates or places for one birth, baptism, death or burial
- dates out of order, such as a residence years after a death
- homes in two different towns on the same day or the next, which often means that two people of one name were mixed up
- a parent too young, too old or no longer alive when the child was born
- marriages that do not fit, such as a record that has someone single after they married, or widowed before the husband or wife died
- relationships that contradict each other
- suggestions that name different parents, which you decide on the question's page

Say which entry is right or wrong, enter the true date or place, or keep them all if it is not a conflict. A fact that loses is **set aside**: it stays on the person's page with its source, but the tree, the searches and the models no longer use it. Dates that overlap, such as `1842` and `abt 1843`, are not a conflict, and neither is a state beside a town within it.

The agent helps with each one, but only you settle it:

- **It says which it believes.** It weighs the sources behind each entry and says which is more likely right, or that it is not sure. This takes one request per conflict, and another when a new record speaks to it. Conflicts over a marriage, a relationship, a rejected relationship or whether someone is living rest on your own word, so it does not advise on those.
- **It looks for the record that would settle it.** A model names the records, and the agent searches for them when it researches that person. Without a model, it looks for a birth or death record around the disputed dates. Records only you can open are prepared under **To look up**.
- **Records you already hold are checked too.** Any that give the disputed date are listed, and you can go by one of them.

The agent follows **single, married, widowed and divorced** from record to record, and their page lists what each record says. Only records you linked to someone or approved count. One that has someone single beside their own husband or wife contradicts itself, which is common in the indexes of censuses, so it is passed over. Marrying again is no conflict. Where the only person they married is known, “widowed” also tells by when that one had died. That is shown as an estimate, and ends the search for the death in that year. If you say that a record is wrong, it stays, but nothing goes by what it says of this.

**Relationships** lists what must be true if your tree is right: the sister of your father must be your aunt. Say whether each one is right or wrong.

- **Right:** it is shown on both people's pages for as long as the relationships behind it stand. If a recorded brother or sister lacks a parent the other has, this adds that parent to the tree.
- **Wrong:** it becomes a conflict that lists everything it rests on, because one of those must be wrong.

These follow fixed rules, not a model's opinion, and never rest on parents you have not approved. The page starts with your starting person. Another tab covers everyone in the tree, which can be a long list. Every decision on both pages can be undone under History.

**Estimated dates,** the third tab, gives likely years for people whose dates are missing, worked out from their parents, brothers and sisters, marriage and children. They are marked as estimates on the person's page and the tree. They are never stored, never shown to a model or used as evidence, and go away once a date is known.

## Reviewing

Nothing enters your tree until you approve it. **Review** opens on **For you**, which says how many things need you and puts the quickest first:

1. **Approve or reject:** the agent is sure. Decide on the spot, or approve all the ones shown at once.
2. **Look and decide:** the agent is not sure, so open it and look at the record.
3. **Settle what disagrees:** choose which side is right.
4. **Look up yourself:** records on sites the agent cannot search.

Beside the list is what the agent is doing by itself. If it is paused or held up until you do something, that stands at the top. **With the agent** has the rest: who is stuck without your help, who is being researched, and the next searches.

**Start with the first**, or **Review one at a time** on Home and above each list, shows one decision per screen: what the record says, how it compares with your tree, the record with the matching words highlighted, and only the details that are new or different. What already matches, the reasoning and the research notes are folded away. After each decision the next one opens. To take a decision back, press **Undo** in the message that follows it, or go to **Agent, History** later.

| Key | What it does |
|---|---|
| **A** | Approve |
| **R** | Reject, or "Found nothing" under To look up |
| **S** | Skip, which leaves it waiting |
| **P** | Go back to the previous one that still waits |
| **U** | Undo what you just decided, while the message shows |
| **1, 2, 3** | Choose a side of a conflict |

Each item says how sure the agent is, and why in a few words:

- **Strong:** the records are clear and nothing speaks against them, or a relationship follows from your tree. Only these can be approved or rejected from the list, or approved several at once.
- **Likely:** probably right, but something is missing, such as a second record.
- **Weak:** not enough to go on yet.
- **Disagrees:** sources, or your tree, say something else. Open it and compare.

The lists can be put in order (easiest first, closest family first, or by name) and cut down to one label, such as only what disagrees. **By person**, on For you, puts everything that needs you about someone on one card.

A “No” in a record, such as “Veteran: No”, is kept with the record but is never taken as a sign that something happened.

A record often only looks back on something, as when the 1950 census has “Veteran: yes”. That is dated “before” the record, and a year the record gives for the event, such as the year of immigration, is its date. Facts that older versions took from records without a date were given one when you updated. History shows that as one step, which you can undo.

The highlight sits on the page itself for a PDF that holds text. For a picture of a record, the words read from it are shown above it and highlighted there.

## Models

| Provider | Address | Notes |
|---|---|---|
| Ollama | `http://host.docker.internal:11434/v1` on this computer, or the address of another one | Ollama must accept connections from Docker. On Linux, set `OLLAMA_HOST=0.0.0.0` for Ollama and keep port 11434 closed to your network. |
| OpenAI | filled in for you | Needs an API key. |
| Anthropic | filled in for you | Needs an API key. |
| Another endpoint | its `/v1` address | Anything that speaks the OpenAI chat format, such as LM Studio, vLLM or OpenRouter. |

The app does not come with a model server, so run your own or use a hosted service. For Ollama, set `OLLAMA_CONTEXT_LENGTH=16384`. The usual default is too short for a page of records.

**Reading scans needs a model that accepts images.** The app asks Ollama which of your models do, and marks the others "Text only" in Settings. Such a model still reads typed records, but scans, photos and PDFs go to the backup model for reading, or wait until you choose one that can. To check by hand, run `ollama show <model>` and look for `vision` under Capabilities. If a model that should have it does not, or Ollama answers "image input is not supported", its copy lacks the part that sees images (mmproj). Pull it from Ollama's own library, for example `ollama pull gemma4:12b-it-qat`.

**Choose models** beside an endpoint lists what that endpoint offers. Tick a model to enable it, and it can then be given a job: reading records, double-checking matches or deciding the answer. If an endpoint does not list its models, type the name instead. Prices and the longest answer are set for each model.

One model can read, another can double-check, and a third can decide. Deciding with a different model from the one that double-checks gives a more independent answer. A model decides only once it has passed "Test deciding". The agent tests a new one by itself, with ten requests, and again when an update changes the questions. Until one passes, fixed rules decide, and nothing is proven by them alone. One that failed is tested again only when you ask. You can let it decide anyway in Settings, Research. Hosted models have a monthly spending limit, which you set in Settings along with each model's prices. It is shared out over the days of the month, so that a busy first week does not use it all: once a day's share is spent, hosted models rest until midnight UTC while the searches go on, and what a day leaves over goes to the later ones. Tests you start yourself need only the monthly limit. You can turn the sharing out off.

Each job can also have a backup model, which steps in when the first one is down, has spent its share, or may not be shown a private record. A local model as backup keeps the research going once a hosted one has reached its limit. A small, quick model can take the easy double-checks: those where the record states the parents, two or more things fit and nothing speaks against it. Any doubt it has goes to the main model. It also looks through long lists of search results, so that those clearly about someone else are opened last. None is dropped. OpenRouter's prices are filled in when you enable a model.

**A decision model to sort search results (optional).** A decision model writes no text. It only says how likely something is, which makes it quick and cheap. Choose one in Settings beside "Sorts search results", and it looks through the long lists of search results instead of the small model. A result it finds less than 20% likely to help with the person's family is opened last. None is dropped. If it gives no answer, the small model sorts them. It has no other job: it never double-checks a match or decides an answer.

- **On your computer:** Ollama 0.35 or later runs them, for example `ollama pull nimble`. In a small test on made-up results, Nimble sorted all 28 rightly, while the much smaller `tev1:0.8b` was too unsure to put any last. Any server that answers at `/v1/systemone` will do, such as llama.cpp. Ollama models whose names end in `cloud` run on Ollama's servers, so put those on an endpoint marked as hosted.
- **Hosted:** OpenRouter and TypeSafe (`https://api.typesafe.ai/v1`) offer them. The privacy and spending rules apply.

## OCR

OCR is an optional second reader for scans and photos, off by default. An OCR model copies the text of each image by itself, and the record's page then shows its copy and points out where a name, age or year differs from what the first model read. A difference means one of the two is wrong, so look at the scan. OCR never changes what was read or an answer.

Turn it on under Settings, OCR, and choose a model. **Nothing is downloaded until you do both.** The model and the program that runs it ([llama.cpp](https://github.com/ggml-org/llama.cpp), about 25 MB) then go into the `models` volume, not into the image.

| Model | Download | Memory | License | Names right in our test |
|---|---|---|---|---|
| LightOnOCR-2 1B | 1.1 GB | 3 GB | Apache 2.0 | 18 of 38 |
| GLM-OCR | 1.4 GB | 3 GB | MIT | 23 of 38 |
| Chandra OCR 2 | 3.4 GB | 6 GB | Modified OpenRAIL-M: personal use, research and small companies | 21 of 38 |
| Churro 3B | 2.8 GB | 4 GB | Qwen Research License: non-commercial research only | 20 of 38 |

The test was one handwritten 1950 census sheet, so small differences mean little. You accept a model's license when you choose it, and it binds you even though this app is MIT.

- **It is slow without a graphics card.** Downloaded models run on the processor, and a census page can take a quarter of an hour or more. The agent carries on with its research meanwhile. OCR keeps to the working hours and stops while the agent is paused.
- **To use your graphics card,** enable an OCR model on an endpoint of yours, such as `glm-ocr` in Ollama, and choose it from the same list. Nothing is downloaded by the app then. On a Mac this is the only way to use the graphics chip, because Docker cannot reach it. OCR and the agent send their requests side by side, so a server that keeps both models loaded runs them at the same time.
- **What it reads:** images whose reading you have not checked yet. Records kept away from models are left alone, and the privacy and spending rules apply to a hosted endpoint.
- **To free the space,** turn OCR off or switch model, then choose **Delete its files**.

## Sources

Agent, Sources lists every source on one line with a switch, grouped by how it is used. Select a line for its key, terms, limits and details, which open beside the list. Select a heading to collapse or expand its group, which your browser remembers. Two start collapsed: sites used only when a record is needed, and those for you to open. The list keeps up with what the agent does while it is open.

- **Access:** your own records, free and open, free with an account, free with an API key, or paid.
- **Usage policy:** whether the site's terms allow AI, programs and bulk download, each taken from the site's own terms, with a link and the date they were read. "Terms not checked" means nobody has read them for this app, and "not mentioned" means they say nothing about it. Terms change, so read them yourself before you rely on a tag.
- **Good for:** the kinds of record it holds, such as death, marriage or immigration records.
- **Status:** working, slow, blocked, having trouble, needs a key or limit reached. **Test** tries it now.
- **Track record:** searches run, records found, how many you accepted a fact or parent from, and when it last worked.
- **Your tree:** how many people each source fits, and **Coverage gaps**, which lists the birth, marriage, death and census records no source you have on covers, with the sources that could.

Filter with the menus above the list, whose numbers follow what you have chosen, or select a tag beside it. The list can also be grouped by access, kind of record, country, usage policy or status.

| To | Do this |
|---|---|
| Change many at once | Choose a set (**Free only**, **No AI restrictions**, **Everything I have access to**), or **Turn all on** or **off** above a group. That changes the sources shown, so filter first to change fewer |
| Decide what is tried first | Group by the order they are tried in, choose **My own order**, then drag. Otherwise the track record decides |
| Limit one source | Open it and set the most searches a day, the hours, and whether it is for everyone, one branch (a person and their ancestors) or one person |
| Add a site of your own | **Add a source**. Give its address, what it holds and its rules, and the agent prepares searches there for the people it fits |

| Source | How it works |
|---|---|
| Library of Congress newspapers | The agent searches it, copies the text and downloads the scan of each page that names the person |
| US town directories | The agent finds the city, county and telephone directories of the towns a person lived in, and keeps the pages that name them. They give a home, and often a job, between two censuses |
| Library of Congress histories | The agent looks inside published family, town and county histories for clues, which never count as proof |
| National Archives Catalog | The agent searches it with your free key, and you open what it finds |
| WikiTree, Wikidata, Internet Archive books | The agent searches them for clues, which never count as proof |
| Digital Public Library of America | The agent searches it with your free key and [copies what it finds](#copies-from-the-library-of-congress-and-the-dpla) |
| Web search | The agent searches the web and reads what it finds, for clues. [Off until you turn it on](#web-search) |
| 1950 census | The agent searches the names, of children and grown people alike, and downloads the pages that fit. A wife is looked for under her married name |
| 1940 census | You look up where the family is listed, and the agent downloads the page |
| Your own papers, FamilySearch, Find a Grave | The agent prepares the search and you bring back the result |
| US military records on FamilySearch | The same, in the collection that fits when the person was born. First World War draft cards are looked for once for every man born from 1873 to 1900. The pension index, the 1942 draft cards and the Army enlistments are searched only when a question needs a military record |
| Old Fulton New York Postcards | The same, for people who died in New York |
| Ancestry, Newspapers.com, MyHeritage | The same, off until you turn them on, and always after the free ones |

These are used only for people with a place in that country:

| Country | Searched by the agent | Prepared for you |
|---|---|---|
| Netherlands, Belgium | Open Archives, whose records name both parents | |
| Australia | Trove newspapers, with your free key | |
| New Zealand | Papers Past newspapers | |
| Sweden | Swedish birth registers, most of which name both parents | |
| England, for people with a place in London | Old Bailey Proceedings | |
| Most of Europe | Europeana, with your free key. You open what it finds | |
| UK, Ireland | UK National Archives catalog | FreeREG, FreeBMD, Irish Genealogy, Irish census 1901 to 1926 |
| Canada | | Library and Archives Canada |
| Italy, Germany, Austria, Poland, Norway | | Antenati, Matricula, Geneteka, Digitalarkivet |
| Any of these in Europe | | Statue of Liberty passenger lists |

**Sixty-six more sites** are listed in files, such as state archives, newspapers of one state, the national archives of the Nordic countries, ScotlandsPeople, Geneanet, old maps and archive catalogs. They would be too many to search for everyone, so they are used in two ways:

- **When a record is needed.** Once the usual searches are done, the agent works out which birth, marriage, death, census, obituary and probate records should exist. It prepares a search on a listed site that covers that place and time, two at most for each record.
- **When you like.** A person's page, under Research, has **Search other sites yourself**, with every site that fits them. Where the site allows it, the link opens with the name filled in.

What these sites hold and allow was taken from a list made on December 31, 2026. Some search addresses have not been tried, so a link may open the wrong page. The files are in `genealogy_agent/catalog`, and [docs/CONNECTORS.md](docs/CONNECTORS.md) explains how to add a site to them.

A login does not make the prepared sources automatic, because those sites do not permit programs or offer no connection for them. FamilySearch, Newspapers.com, MyHeritage, Matricula, Geni, GEDmatch and the DAR also bar AI use, so you [paste or type in](#bring-in-what-you-found) what those records say and it never goes to a model.

### Bring in what you found

Open a prepared search under To look up, find the record, then choose **Paste what I found**. A person's page has **Paste a link or record** for anything else you come across. There are five ways, and each fills in a form for you to check:

| Way | Best for |
|---|---|
| **One-click button.** Drag it from the paste page to your bookmarks bar once, then press it on any record page | FamilySearch and other sites that need a sign-in |
| **The copied page.** Select everything on the record's page, copy it and paste it | The same, in any browser |
| **A PDF.** Print the record's page with "Save as PDF" and drop it in. The PDF is kept with the record | The same, when you want to keep the page as it looked |
| **A file from the inbox.** Put the PDF into the [inbox folder](#the-inbox), then pick it from the list, latest first. It appears within about 10 seconds, even while the page is open | The same, without looking for the file in your browser |
| **The link** | Pages that open without a sign-in and let programs read them |

Plain code fills in the form, never a model, so this fits FamilySearch's rules on AI. Nothing is saved until you press **Save record**, which also links the record to the person and finishes the search. A scan or photo has no text for plain code to read. It is linked and the search finished all the same, and the agent reads it. If the site you searched bars models, you type in what it says instead.

A FamilySearch page is taken down whole: every label with its value, the citation, and the relatives listed below the record. Before you print or copy one, open the arrow beside each relative. Their own ages, birthplaces, jobs and other answers are then on the page and come along, each kept with the right person. A relative left closed still gives a name, relationship, sex, age and birthplace.

If an update reads such pages better than before, open a page you already saved and press **Read the file again**. It fills in the form anew, and nothing changes until you save it.

If a linked page is not laid out as a record, the part that names the person is kept as a secondhand source instead.

### Copies from the Library of Congress and the DPLA

Paste a link to a newspaper page at `loc.gov` or to an item at `dp.la`, and the app copies it. The agent copies every page it finds in these two by itself, also when the text does not name the person, because the name may have been misread:

| Source | What is saved |
|---|---|
| Library of Congress newspapers | The part of the text that names the person, for the agent to read. Beside it, the scan of the page as an image and the text of the whole page. The site keeps its PDFs for people, so for one of those choose **Open the source**. If the text does not name the person, the scan itself is the record, for the agent to read |
| Digital Public Library of America | The item's scans as one file, with the library's description beside them. If there are none to download, the description alone, as a secondhand source |

- A record's page lists its **Files**. Copy the text or download any of them. Newspaper records saved before version 4.11 have **Download the scan** there.
- The DPLA lists items that thousands of libraries hold. Each file comes from the library's own site, so it is saved only if the DPLA lists it or the item's page is the file, the site needs no sign-in, and its `robots.txt` lets programs open it. Items of more than 40 pages, such as a whole yearbook, are left for you to open.
- The rights the library states are kept with the description. Read them before you publish a copy.
- A newspaper scan is often several megabytes, and [backups](#backups) hold a second copy.

### Web search

Turn it on under Settings, Web search. It works with:

- **SearXNG**, your own or another. Enter its address, such as `http://host.docker.internal:8888` for one on this computer. SearXNG refuses programs by default, so add `json` to its `settings.yml` and restart it:

  ```yaml
  search:
    formats: [html, json]
  ```

  If SearXNG listens only on `127.0.0.1`, Docker cannot reach it on Linux. If you have none, run `docker compose --profile searxng up -d` and use `http://searxng:8080`.

  If yours is behind a proxy that asks for a key, such as nginx, enter it as **SearXNG API key**. It is sent with each search in the `X-API-Key` header, and only to that address. Leave it empty otherwise.
- **Brave Search API**, with a key. Brave charges for searches beyond its free monthly credit.

The agent opens up to five pages from each search and keeps the part near the name. It follows each site's `robots.txt`, never opens addresses on your own network, and skips people-finder and social sites. Pages of a source whose rules keep programs out are left as links for you, and those of a source that bars AI, one you added included, are kept from every model. A web page is a secondhand source and never proves a parent by itself.

### Pages that need a browser

Some pages are empty until their scripts run. The agent can open those in a real browser, headless Chromium, which runs in a container of its own beside the app. It is optional and off until you turn it on. Without it the app reads pages as it always has.

1. Start the container. It takes up to 1.5 GB of memory.

   ```sh
   docker compose --profile web-scrape up -d --build web-scrape
   ```
2. In Settings, Web search, turn on **Use the browser container** and press **Save and test**. The address is right already, unless the container runs elsewhere.

The app still fetches every page itself. Only if the page lacks what was looked for, and has scripts, does it go to the browser. That holds for web search, for links you paste, for the libraries of the DPLA and for sources whose rules you have overridden. Agent, Logs says when a page's scripts were run and whether that helped.

- It does not sign in, solve puzzles or hide that it is a program, and it follows `robots.txt` for what a page loads as well.
- Pages in the browser cannot reach your own network.
- Other companies whose scripts are on a page can see that page's address.
- If the container is not running, the agent goes on with the page as it was.
- Under the switch, Settings shows how many pages had their scripts run, how often that helped, and the same for each site. Only the site is kept, not the page's address.
- Pages that web search gave up on earlier, because they did not name the person, can have another try: press **Try again** there. Sites that turned the agent away are left out. The pages are opened in their turn, at the usual pace, and a page is offered again only if the container did not answer.

More is in [web-scrape/README.md](web-scrape/README.md).

### Override a source's usage rules

Every source whose terms bar AI or programs has a switch for each under Sources, off by default. That includes sites you added. It shows what the site's terms ask and what changes:

- **Let models read its records.** What you bring from the source can go to your model. This applies to what you add while the switch is on.
- **Let the agent open it by itself.** The agent opens the prepared search and reads what it finds, as clues. If it gets anything, that search is not prepared for you. Where the site has no address that opens a search, as with FreeBMD, this only lets web search and the links you paste open its pages.
- For the National Archives Catalog, it downloads the scans instead of only listing them.

It does not sign in, solve puzzles or hide that it is a program. On the listed sites and those you added it also follows `robots.txt`, whatever you override. Most of these sites need a sign-in or a real browser, and the [browser container](#pages-that-need-a-browser) helps only with the second, so expect many searches to come back to you. The site may act on a breach of its terms, such as by blocking your address or closing your account, and that risk is yours.

To add a source the agent searches by itself, see [docs/CONNECTORS.md](docs/CONNECTORS.md).

## What it will and will not do

- A census, marriage, baptism or arrival from after someone's death is never taken for theirs, whatever a model says.
- It looks only for what can exist. Nobody living is looked for on Find a Grave or in death records, obituaries or wills. Records must be from years the person lived in, someone who died as a child has no marriage to find, and no census after 1950 is open. A source is used only if it covers their years and, for some sources, their country.
- Prepared searches that no longer fit are removed when you change what is known, such as marking someone as living or adding their parents. History says which and why. They come back if they fit again.
- Each link is marked possible, probable or well supported, with the record, what it says and the agent's answer.
- A suggested ancestor appears in the tree, marked as suggested, once the agent has given its answer. The agent looks one generation past it and then waits for you.
- Clues never place anyone in the tree unless you approve them.
- Rejected links are remembered. Approvals and rejections can be undone under History.
- It does not search online for people who may be living, siblings included, and it keeps them from hosted models unless you change that.
- You can allow research on one such person from their page. The agent then searches for them as widely as for someone who has died, web search included. If you also set Living to Yes, graves, death records, obituaries and wills are left out. The records it finds stay away from hosted models while that privacy setting is on, so they wait for a local model.
- When a hosted model is asked about someone who has died, a husband, wife or child who may be living is left out of what it is told.
- Hosted models do receive the records and family details they are asked about. That includes published pages, such as the 1950 census, which can name strangers who are still living. Local models keep them on your network.

## Your files

| Folder | Holds |
|---|---|
| `data` | Trees, people, records, settings and [daily backups](#backups). Keep it on a local disk, not a network share. |
| `secrets` | The key that unlocks your saved API keys. Back it up apart from `data`. |
| `inbox` | Drop scans, PDFs and text files here, in subfolders if you like. See [The inbox](#the-inbox). |

OCR models are kept in a Docker volume called `models`. They can be downloaded again, so they are not backed up.

Records are filed by `assetId`, with the original untouched and previews kept apart:

```
data/library/originals/ab/cd/<assetId>.jpg
data/library/thumbs/ab/cd/<assetId>_thumbnail.jpg
```

### The inbox

A file dropped into `inbox` is moved into `data/library` within about 10 seconds, even while the agent is paused, and then waits to be read like any upload. It leaves the inbox only after the stored copy has been read back and found identical.

- **A file that cannot be added stays in the inbox**, because the app holds no copy of it. The Records page lists each one and why.
- After that, the app holds the file. Deleting its record deletes it, apart from any [backup](#backups) already made.
- Subfolders are removed about a minute after they are emptied.
- Files that versions before 3.15 added and left behind are cleared the same way. If you deleted the record of one, the file stays, so that it is not lost.
- It takes JPEG, PNG, TIFF, WebP, GIF, PDF and plain text, up to 60 MB each. Hidden and half-downloaded files are skipped.
- The same file twice is kept once.
- A page printed to PDF from FamilySearch is read without a model, because FamilySearch bars AI use of its records. A scan or photo does not say where it came from, so upload those from FamilySearch in the browser and tick **Keep it from every model**.
- A record whose title, file name or own text names someone in your tree who may be living is kept from hosted models, however you add it. So is one the agent finds. A scan can only be told by its name, so for one of those, upload it in the browser and tick the box. You can change either choice on the record's page, under More.

### Backups

Once a day the app backs up to `data/backups`:

- **Trees and research:** a full copy each day. The last 14 daily copies are kept.
- **Original records and photos:** one copy of each, made once and checked against the original, so the records take up twice their size on disk. Previews are left out because the app makes them again.
- **Settings and added sources:** the newest `data/config.yaml` and the files in `data/connectors`, in `data/backups/settings`. A `config.yaml` with a mistake in it does not replace the last good copy. Keys are not in it. They are stored encrypted with your trees and research.

A record you delete stays in the backups until every kept backup that mentions it is gone. Backups you make with **Back up now** are kept until you delete them from the folder.

The backups sit on the same disk as the app, so **copy `data/backups` and `secrets` to another drive** now and then, and store the two apart.

**Restore a backup:**

1. Run `docker compose down`.
2. On a new computer, first put your copies of `backups` and `secrets` in place, as `data/backups` and `secrets`.
3. Delete `data/genealogy.sqlite3-wal` and `data/genealogy.sqlite3-shm` if they exist.
4. Copy the file you want from `data/backups` to `data/genealogy.sqlite3`.
5. To bring back your settings and added sources as well, copy `config.yaml` and the `connectors` folder from `data/backups/settings` to `data`.
6. Run `docker compose up -d`. The app puts back any original record that is missing.

**Update:** run `docker compose down`, copy the `data` folder, then `git pull` and `docker compose up -d --build`.

**From version 2 to 3:** your tree, records and decisions carry over at the first start, and your tree becomes the active one. Uploaded files move into `data/library`, so version 2 can only be used again with the copy of `data` you made first.

**From version 3.1 to 3.2:** your endpoints, keys, models and their jobs carry over at the first start. Version 3.1 cannot read the settings file once 3.2 has saved it, so going back needs your copy of `data`.

**From version 3.2 to 3.3:** the database changes format at the first start, after a backup. Version 3.2 cannot open it afterwards, so going back needs your copy of `data`.

**From version 3.5 to 3.6:** the database changes format at the first start, after a backup. Version 3.5 cannot open it afterwards, so going back needs your copy of `data`.

**To version 3.23:** the database changes format at the first start, after a backup. Earlier versions cannot open it afterwards, so going back needs your copy of `data`.

**To version 3.8 or 3.9:** the database changes format at the first start, after a backup. Earlier versions cannot open it afterwards, so going back needs your copy of `data`.

**To version 4.0:** the pages are arranged differently and use plain words, so a case is now a question, a deposition is what was read, and a ruling is the agent's answer. Links you saved still work, and entries made in History before the update keep the old words. The database changes format at the first start, after a backup. Earlier versions cannot open it afterwards, so going back needs your copy of `data`.

**To version 4.5:** the database changes format at the first start, after a backup. Earlier versions cannot open it afterwards, so going back needs your copy of `data`. Records from MyHeritage and Matricula are now kept from models, because their terms bar AI, and web search leaves the pages of FreeREG, FreeBMD and Matricula for you to open.

**To version 4.11:** the database changes format at the first start, after a backup. Earlier versions cannot open it afterwards, so going back needs your copy of `data`. Pages from the Digital Public Library of America that were left for you to open go back to the agent, which now saves them.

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
| `CHECK_KNOWN` | Look for proof of parents you entered, imported or approved as well | false |
| `GUIDED` | Let the model choose what to search next, among the searches the agent has planned | false |
| `UNTESTED_JUDGE` | Let a model decide that has not passed "Test deciding" | false |
| `RECHECK_DAYS` | Days before an old search is repeated. One that keeps finding nothing new waits twice as long each time, up to a year | 30 |
| `OPEN_REQUESTS` | Most prepared searches waiting for you | 5 |
| `MOST_SUGGESTIONS` | Suggested parents waiting for you at which nobody new is researched, until you decide on some. 0 means no limit | 20 |
| `READS_PER_SEARCH` | Records read for each new search while any are waiting. 0 lets searches run freely | 3 |
| `UNREAD_LIMIT` | Records waiting to be read that stop new searches and downloads, until half of them are left. 0 means no limit | 50 |
| `SOURCES_ON`, `SOURCES_OFF` | Source ids, separated by commas | see `.env.example` |
| `SOURCES_OVERRIDE` | Source ids whose usage rules are set aside. Add `:ai` or `:programs` to set only one aside | none |
| `USER_AGENT` | The user-agent sent to the sites the app visits. `robots.txt` is still followed. | `genealogy-agent/` and the version |
| `NARA_API_KEY`, `TROVE_API_KEY`, `DPLA_API_KEY`, `EUROPEANA_API_KEY` | Free keys for those sources | none |
| `WEB_SEARCH` | Search the web | false |
| `WEB_SEARCH_PROVIDER`, `SEARXNG_URL`, `SEARXNG_API_KEY`, `BRAVE_API_KEY` | `searxng` with its address, and its key if it asks for one, or `brave` with its key | `searxng` |
| `BROWSER`, `BROWSER_URL` | Use the [browser container](#pages-that-need-a-browser), and its address | false, `http://web-scrape:8090` |

### Open it from another device

The app answers only on this computer. To open it from elsewhere, put it behind something that adds HTTPS, such as Tailscale Serve or Caddy, and set `GENEALOGY_HOSTS` to the name you use, for example `GENEALOGY_HOSTS=tree.example.net`. Avoid opening the port directly, because your password would travel unencrypted.

## If something goes wrong

- **"The app cannot write to…"**: set `PUID` and `PGID` to the numbers from `id -u` and `id -g`, then run `docker compose up -d`.
- **Forgot the password**: `docker compose exec app python -m genealogy_agent reset-password`
- **The model cannot be reached**: inside Docker, `localhost` means the container. Use `host.docker.internal`.
- **An endpoint refuses its key, is out of credit or does not know the model**: Home says so, and nothing is lost. The work waits and carries on once the endpoint answers. Work given to your other endpoints goes on meanwhile.
- **One record or search keeps failing**: it is set aside and the rest carries on. History says which. A search is given up only if its source answers others in the meantime.
- **Records were checked or answers given by the rules alone**, because no model was set or the spending limit was reached: open suggestions are put to the model once it is available.
- **Anything else**: open [**Agent, Logs**](#logs), and show only warnings and errors. If the app does not start, use `docker compose logs app`.

### Logs

**Agent, Logs** shows what the app itself does, as it happens: every job and how long it took, every request to a model or a site, each change to the database, what was set aside and when it is tried again, sign-ins, settings, and every error with the place in the code. Choose how much to see and which part of the app, or search. **Hold still** stops new lines from moving the page, and **Download** saves the lines you chose as a text file.

- The page shows the latest 20,000 lines. They are also in `data/logs`, in at most three files of 5 MB, and are not in the backups.
- The lines name people and records, so look through a file before you share it. Saved keys are blanked out. Passwords, and what was sent to a model, are never in it. For the latter, see **Agent, Activity**.
- What open pages ask for every few seconds is left out, unless it fails or is slow.
- Errors also go to `docker compose logs app`.

## Work on the code

Python 3.12 or newer.

```sh
python -m venv .venv && . .venv/bin/activate
pip install -e '.[dev]'
pytest && ruff check . && mypy genealogy_agent
mkdir -p data inbox
GENEALOGY_DATA=data GENEALOGY_INBOX=inbox GENEALOGY_KEY_FILE=secrets/key python -m genealogy_agent
```

How the agent should work is in [docs/AGENT_SPEC.md](docs/AGENT_SPEC.md), and where it differs from that today is in [docs/agent_spec_comparison.md](docs/agent_spec_comparison.md).
