# Add a source

If you only want searches prepared on a site, use **Add a source** on the Sources page. It needs no code.

A source is one Python class. Put it in a file in `data/connectors/`, restart the app, and it appears under Sources. A connector is ordinary code with full access to your data, so only add ones you trust.

There are two kinds:

- **Automatic**: the agent searches it. Use this only where the site's terms permit programs.
- **Assisted**: the agent prepares a search and you open it. Use this for everything else.

## A site in the catalog

A site that needs only a description goes in a file of `genealogy_agent/catalog`, without any code:

```toml
[[source]]
id = "ohio-deaths"              # never change this once used
name = "Ohio death index"
website = "https://records.example.org/"
search = "https://records.example.org/?q=%22{name}%22"   # leave out if there is none
about = "Deaths from 1908 on."
records = ["death"]
places = ["ohio"]
years = [1908, 1970]
programs = "barred"
note = "Its terms bar automated use"
```

With `records`, the agent prepares a search there when someone needs such a record and the place and years fit. Without it, as for maps and family trees, the site is only offered on a person's page, and `holds` says what it is good for. `search` takes `{given}`, `{surname}`, `{name}`, `{birth_year}`, `{death_year}` and `{place}`. `sites` lists its addresses if it has more than those given. The other fields mean what they do below.

## Assisted

```python
from urllib.parse import urlencode

from genealogy_agent.connectors.base import Connector


class CountyDeaths(Connector):
    id = "county-deaths"          # never change this once used
    name = "County death index"
    mode = "assisted"
    about = "Deaths from 1890 to 1950."
    limits = "Free account"
    website = "https://records.example.org/"
    order = 25                    # lower comes first

    def applies(self, person):
        """Why this could name the parents, or an empty string to skip it."""
        died = person.death_year
        return "A death record often names both parents." if died and 1890 <= died <= 1950 else ""

    def link(self, person):
        return self.website + "?" + urlencode({"first": person.given, "last": person.surname})


CONNECTOR = CountyDeaths
```

Set `records` to the kinds of record the site holds, such as `records = ("death",)`, and the agent also prepares a search there when the agent's answer asks for one of them. The kinds are listed as `RECORDS` in `genealogy_agent/court.py`. `link` then receives whoever the record is about, who may be a claimed parent.

Set `ai_allowed = False` if the site bars AI use. You then type in what its records say and nothing goes to a model.

Write `covers(self, person)` if the site only holds some places or people, and return `False` for the rest.

The agent leaves a source out when it can hold nothing on a person, so tell it what the source has:

- `records`: a site with only `("death", "burial")` is never used for someone living. `person.living` is `"yes"`, `"no"` or `"unknown"`.
- `years = (1890, 1950)`: the first and last year its records are from.
- `american = True`: it is only about the United States, so it is skipped for people who lived and died elsewhere.
- `shows_living = False`: it hides everyone who is living.

These fill in its tags on the Sources page:

- `holds = ("death", "burial")`: the kinds of record it has, if that is more than `records`, which also decides what is searched there.
- `places = ("ohio", "ireland")`: the states or countries it covers, in lower case. Leave it out if it covers anywhere.
- `policy = Policy(ai="barred", programs="silent", bulk="unchecked", note="What the terms say", url="https://…", read="2026-12-31")`, from `genealogy_agent.connectors.policies`: what the site's terms say about AI, programs and bulk download. Each is `allowed`, `approval`, `training` (no AI training), `barred`, `silent` or `unchecked`. Without it the source is tagged "Terms not checked". It only informs: to keep records from models, also set `ai_allowed = False`.

Set `general = False` to have a search prepared only for a record someone needs, and not once for everyone.

Set `cost` to `"open"`, `"free"` (needs an account or key) or `"paid"`. Paid sources come after all others.

If the site's terms keep the agent out, say so in `rules`, say in `unlocks` what changes when they are set aside, and list the site's names in `sites`, such as `sites = ("ancestry",)`. A name stands for that site under any ending and its subdomains. For one host alone, give it in full, such as `"catalog.archives.gov"`. The user then gets a switch to override the rules, and another for AI if `ai_allowed` is `False`, and web search leaves the site's pages alone until they do. While it is on, `self.overridden` is true and the agent opens `link` by itself.

If the source is one collection of a site that has a source of its own, set `part_of` to that source's id. The rules for the site's pages are then decided by the switches of that source alone. The collection's own switches decide only about its own searches.

## Countries

A source is matched with people by its `places`, `years` and `records`, so write down only what it really covers. What each country kept, and from when, is in a file of its own in `genealogy_agent/atlas/`. To add a country, copy one of those files. No code needs to change. If one of its `forms` also takes in other countries, as "United Kingdom" does, list it in `wider`, so that the country written before it counts. `birth` and `death` hold the earliest year anywhere there and the year from which every place kept such records, or 0 if you do not know it. Say in `basis` where each fact comes from, and leave out what you could not confirm.

## Automatic

```python
from genealogy_agent.connectors.base import Connector, Credential, Found, Lead, Query


class StateArchive(Connector):
    id = "state-archive"
    name = "State archive"
    about = "Marriage registers."
    website = "https://archive.example.org/"
    interval = 5.0                # seconds between requests
    credentials = (Credential("key", "API key"),)

    def plan(self, person):
        """Every search worth trying for this person's parents, best first."""
        return [Query(f"{person.surname}|{person.given}".lower(), f"Marriages of {person.name}",
                      {"q": person.name})]

    def search(self, query):
        data = self.http.json(self.website + "api", query.params, {"X-Key": self.secrets["key"]})
        return [Lead(str(x["id"]), x["title"], x["url"]) for x in data["items"]]

    def fetch(self, lead, person):
        return Found(lead.title, lead.url, text=self.http.get(lead.url).decode())

    def test(self):
        self.http.get(self.website)
        return "The archive answered."


CONNECTOR = StateArchive
```

- A query's `key` identifies it for good. The agent never repeats a key it has finished, so the same search must always give the same key.
- For a woman with a married name, `plan` and `link` are called once for each surname, the married one first, with `person.surname` set to it. If the source lists women under their name at birth, set `birth_name = True` and only that name is used.
- To look for a record the agent's answer asked for, add `follow(self, person, wanted)`, which returns searches like `plan` does. `wanted` has `record`, `given`, `surname`, `low` and `high` (years, or `None`) and `place`. Without it, only `plan` is used.
- `Found` takes `text`, or `file` with the bytes of an image or PDF. Return `None` if the agent may only show you the link.
- To keep files beside a record for the user to download, such as the scan of a page whose text you give, pass `attached=[Attached("Scan of the page", data, url)]`. No model reads them.
- To let the user save an item from its link, write `item(self, url)`, which returns a `Lead` for a link to this source and `None` for any other, and `save(self, lead, person)`, which returns a `Found`. `person` may be `None`.
- Set `same_for_everyone = True` if a lead holds the same content no matter who it was found for, such as a census page. The agent then reuses the record instead of fetching it again.
- To leave what a search finds for the user to open, do not write `fetch`, or return `False` from `can_open`.
- Set `kind = "clue"` for family trees and published books. Clues never count as proof.
- If its code fails while searches are planned, History says so once, the Sources page shows it as having trouble, and the other sources carry on.
- Use `self.http` for requests. It sets a timeout and a size limit, and turns failures into errors the agent waits out. Raise `SourceError` for anything else that goes wrong.
- To read an ordinary web page, use `open_page(self.http, url, allowed, lacks)` from `genealogy_agent.connectors.pages`. `allowed(url)` raises to refuse an address. `lacks(page)` is optional and says whether the page is without what you need. If so, and the user turned on the browser container, the page comes back with its scripts run.

The built-in ones are in `genealogy_agent/connectors/`.
