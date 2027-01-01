"""What each site's own terms say about programs, AI and bulk downloads, as read on the site itself.

These are claims about other people's rules, so each one names the page it was read on and the day. Where a page could
not be read, the source is left at "not checked" rather than guessed at. Update ``READ`` when reading them again.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

# "silent" means the terms were read and do not mention it. "training" bars only the training of models.
Stand = Literal["allowed", "approval", "training", "barred", "silent", "unchecked"]
READ = "2026-12-31"


@dataclass(frozen=True)
class Policy:
    ai: Stand = "unchecked"
    programs: Stand = "unchecked"
    bulk: Stand = "unchecked"
    also: tuple[str, ...] = ()  # keys of ALSO
    note: str = ""  # what the terms say, in a sentence or two without the last full stop
    url: str = ""  # where that was read
    read: str = ""  # the day it was read

    @property
    def checked(self) -> bool:
        return {self.ai, self.programs, self.bulk} != {"unchecked"}


ALSO = {"personal": "Personal use only", "store": "No storing of results", "public": "Public domain"}

# Added to what was taken from the owner's list of sources, whose terms the app's makers have not read.
LISTED = ". This is from a list made in December 2026, not from its terms themselves"

_FAMILYSEARCH = Policy(
    "barred", "barred", "barred", ("personal",), "Its terms bar bulk downloads, scraping and harvesting without "
    "written permission. Its developer rules bar AI use of its content",
    "https://www.familysearch.org/en/legal/terms", READ)

_ANCESTRY = Policy(
    "training", "barred", "barred", (), "Ancestry's terms cover this site. They bar any automated or programmatic use "
    "beyond that of a person, and using its content to train AI", "https://www.ancestry.com/c/legal/termsandconditions",
    READ)

_CONGRESS = Policy(
    "silent", "allowed", "silent", (), "Open to programs without a key, up to 20 searches a minute",
    "https://www.loc.gov/apis/json-and-yaml/working-within-limits/", READ)

POLICIES: dict[str, Policy] = {
    "familysearch": _FAMILYSEARCH,
    "pension-index": _FAMILYSEARCH,
    "draft-1917": _FAMILYSEARCH,
    "draft-1942": _FAMILYSEARCH,
    "army-enlistments": _FAMILYSEARCH,
    "census-1950": Policy(
        "silent", "allowed", "allowed", ("public",), "A US Government work, offered whole for download without an "
        "account", "https://registry.opendata.aws/nara-1950-census/", READ),
    "census-1940": Policy(
        "silent", "allowed", "allowed", ("public",), "A US Government work, offered whole for download without an "
        "account. The name search is FamilySearch's, whose own terms apply there",
        "https://registry.opendata.aws/nara-1940-census/", READ),
    "find-a-grave": _ANCESTRY,
    "ancestry": _ANCESTRY,
    "newspapers-com": Policy(
        "barred", "barred", "barred", (), "Ancestry's terms cover this site. They bar any automated or programmatic "
        "use beyond that of a person, and training AI. Its own copyright page bars using AI on it",
        _ANCESTRY.url, READ),
    "myheritage": Policy(
        "barred", "barred", "barred", (), "Its terms bar AI agents and bots from reading the site, and using its "
        "content to train or operate any AI model", "https://www.myheritage.com/terms-and-conditions", READ),
    "loc-newspapers": _CONGRESS, "loc-directories": _CONGRESS, "loc-histories": _CONGRESS,
    "nara-catalog": Policy(
        "silent", "allowed", "allowed", ("store",), "Programs may search with a key, up to 10,000 times a month, but "
        "are asked not to store what they get. The whole catalog is offered for download elsewhere",
        "https://www.archives.gov/research/catalog/help/api", READ),
    "wikitree": Policy(
        "silent", "allowed", "barred", ("personal",), "Programs may use its connection for them. Its terms bar "
        "copying a substantial part of the site", "https://www.wikitree.com/about/terms.html", READ),
    "internet-archive": Policy(
        "allowed", "allowed", "allowed", (), "It has a guide for bots and AI agents. Its collections are for "
        "scholarship and research, and each book has its own copyright", "https://archive.org/developers/bots.html",
        READ),
    "irish-census": Policy(
        "silent", "silent", "barred", ("personal",), "Free to view and download for personal use. Copying it into "
        "another database is barred", "https://nationalarchives.ie/site-usage-policy/", READ),
    "freereg": Policy(
        "silent", "barred", "barred", ("personal",), "Searches may only be typed in by hand on its own page",
        "https://www.freereg.org.uk/terms-and-conditions", READ),
    "freebmd": Policy(
        "silent", "barred", "barred", ("personal",), "Searches may only be typed in by hand on its own page",
        "https://www.freebmd.org.uk/terms.html", READ),
    "antenati": Policy(
        "silent", "silent", "silent", ("personal",), "Its images are strictly for personal use and may not be "
        "published elsewhere", "https://antenati.cultura.gov.it/legal-notes/?lang=en", READ),
    "matricula": Policy(
        "barred", "barred", "barred", (), "Its terms bar scripts, crawlers and AI agents, bulk downloads, and text "
        "and data mining. Pages may only be viewed one at a time",
        "https://data.matricula-online.eu/en/nutzungsbedingungen/", READ),
    "ellis-island": Policy(
        "silent", "silent", "silent", (), "Its terms mention neither programs, AI nor bulk downloads",
        "https://www.statueofliberty.org/terms-of-use/", READ),
    "open-archives": Policy(
        "allowed", "allowed", "allowed", (), "It offers a connection for programs, instructions for AI assistants, "
        "and all its data as files", "https://www.openarchieven.nl/api/docs/", READ),
    "trove": Policy(
        "approval", "allowed", "approval", ("personal",), "A key is free for non-commercial use. The application "
        "asks what it is for, and AI and bulk downloads are reviewed",
        "https://trove.nla.gov.au/about/create-something/using-api", READ),
    "uk-archives": Policy(
        "silent", "allowed", "silent", (), "Programs may make up to 3,000 requests a day, one a second",
        "https://www.nationalarchives.gov.uk/help/discovery-for-developers-about-the-application-programming-"
        "interface-api/", READ),
    "dpla": Policy(
        "silent", "allowed", "allowed", (), "Programs may use it with a free key and it is not usually limited. All "
        "its data can be downloaded", "https://pro.dp.la/developers/policies", READ),
    "wikidata": Policy(
        "allowed", "allowed", "allowed", ("public",), "Its data is in the public domain, with a connection made for "
        "AI", "https://www.wikidata.org/wiki/Wikidata:Data_access", READ),
    "web-search": Policy(
        "training", "allowed", "barred", ("store",), "These are the terms of Brave's search. SearXNG is your own. "
        "Each site found has rules of its own, and the agent leaves the ones alone that turn programs away",
        "https://api-dashboard.search.brave.com/terms-of-service", READ),
}
