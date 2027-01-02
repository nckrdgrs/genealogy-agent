# Feature plan: Knowing when each detail was true

- **Tag:** timing-7c1e
- **Date:** 2027-01-02
- **Based on:** main @ 9b8cc89 (clean)
- **Status:** Ready
- **Run with:** ask a session to "carry out phase <n> of `docs/plans/when_details_were_true.md`", one pull request per phase

> Self-contained: carry it out in order without the conversation that produced it. Tick a step only after its Verify check passes. If the code no longer matches a step, stop and revise the plan first.

## Goal

The app keeps the time a detail belongs to: the year a record gives for an event, or else that it was true by the day the record was made. It then follows what changes in a life, such as single, married and widowed, and says so when records cannot all be right.

**Done when:**
- [x] A year a record gives for an event is the date of that event, and not its detail.
- [x] An event that a record only looks back on, such as "Veteran: yes", is dated "before" the record.
- [x] A status that says an event has not happened, such as "Alien" under citizenship, gives no fact.
- [x] Facts already in the tree get their dates once, in one step that History shows and that can be undone.
- [x] Marital status is followed from record to record. "Widowed" gives the latest the husband or wife can have died.
- [x] Records that cannot all be right about marital status, or that put someone in two distant homes at once, become a conflict.

**Out of scope:**
- Changing any date the user entered.
- Deciding which of two records is right. That stays with the user.
- Having a model judge times. Plain code does all of it.

## How the code works today

- `proposals.as_fact()` turns a detail of a record (a row of `record_detail`) into a fact: kind, date, place and detail. Everything that shows or stores such a fact goes through it. Only occupation takes the record's date if it has none of its own.
- `pasted.py` files "Immigration year: 1925" as a detail with the value "1925" and no date. The fact then has no date, so the profile puts it last, and `conflicts._life()`, which compares dates, passes over it.
- `conflicts.py` checks the order of birth, baptism, death and burial, events before birth or after death, and the ages of parents. It does not look at marital status or at two homes at once.
- Marital status is kept with the record as a detail of the kind `other`. Nothing reads it. A model gives it inside one detail, "Other columns", as "Marital status: widowed; Can read: yes".
- `dates.py` reads "bef 6 April 1950", and `waiting.spoken()` says it as "before 6 April 1950".

## Decisions

| Decision | Decided by | If wrong |
|---|---|---|
| "True by then" is written as the date "bef <record date>" | planner | It needs no new column, and family files and every comparison already know it. A column of its own would be needed to tell it from a "before" that a record states itself |
| Only for military service, moving, citizenship and divorce | planner | Burial, baptism and wills have records of their own, and a guess there would stand beside the real date |
| Not for a record of the event itself, such as a muster roll | planner | A muster roll is from the time of service, not after it |
| Old facts are dated once, in one change that can be undone | planner | Undoing it leaves them as they were, and it is not done again |
| Phases 2 and 3 raise conflicts and never change a fact | `CLAUDE.md` | - |

## Open questions

none for phase 1. Before phase 2: whether "widowed" should also narrow the searches for the husband's or wife's death. The plan assumes it should.

## Action plan

### Phase 1: The time of a detail

- [x] **1.1** Date details in `as_fact()` in `genealogy_agent/proposals.py`
  - Details: add a third argument `record_type: str = ""`, and have `detail_facts()` take and pass it. In this order, after a "No" is turned away:
    1. For `naturalization`, turn away what says that they were not a citizen yet, or were one from birth: "Al", "Alien", "Pa", "Papers", "First papers", "Not naturalized", "Native", "Am Cit" and "American citizen born abroad".
    2. For every kind but residence and occupation, if there is no date and the value is a date by `parse_date()` from 1500 on, it becomes the date and the value is emptied.
    3. For `military`, `immigration`, `naturalization` and `divorce`, if there is still no date, the record has one that names a year, and `record_type` is not that same kind, the date is `bef <record_date>`. If the record's own date is rough, such as "abt 1950", use the year after its last, because something true in 1950 need not have been so before that year began.
    4. "Na" under citizenship is the census's word for naturalized. Everywhere else it means "not applicable".
  - Callers, each passing the record's kind: `detail_facts()` in `proposals._add_facts()`, `questions._dates()` twice, `routes/__init__.py`, and `details_for()` and `use_detail()` in `routes/records.py`, whose query must fetch `record_type`.
  - Verify: new cases in `tests/test_extraction.py`, `test_which_details_are_facts` -> pass

- [x] **1.2** Date the facts already in the tree, in `genealogy_agent/timing.py` (new)
  - Details: `date_old_facts(db) -> int` does nothing if `db.get("facts_dated")` is set. It takes each fact that came from a record (`record_person_id`), has no date, and matches what the older rules gave for a detail of that person: the same kind, place and value. If `as_fact()` now gives a date, it updates date and value through one `db.change("app", "edit", ...)`, whose message says how many. It sets the flag in any case. `Services` in `app.py` calls it after opening the database.
  - Verify: tests in `tests/test_timing.py` (new): a fact from a record is dated, one the user typed in is not touched, a second run does nothing, and undo brings the old fact back for good -> pass

- [x] **1.3** Update `README.md` and raise the version
  - Verify: the whole test suite -> passes

### Phase 2: Marital status over time

- [x] **2.1** Read it: in `timing.py`, `statuses(db, person_id)` gives what each record says, as record, date and one of `single`, `married`, `widowed`, `divorced`. It uses only records whose person the user approved or linked, which `relatives.identified()` tells. It reads the label "Marital status" and the same words within "Other columns".
- [x] **2.2** Find what cannot be: in `conflicts.py`, a new kind `status` with the title "Was <name> married?" for: single after married, widowed or divorced in an earlier record. Married after widowed is a second marriage and no conflict, and neither is a year's difference between two records. Each side names its record. It can be settled only as "both are fine", because no fact is behind it.
- [x] **2.3** Use "widowed": where someone with one known husband or wife is widowed in a record, and that one has no date of death, `estimates.py` gives the record's year as the latest for it, with the reason in words. It is shown as an estimate and never stored.
- [x] **2.4** Show it on the profile, under "Their life in general": "Widowed by 1930, from the 1930 census".
  - Verify, for all: tests with invented families for each rule, and one for each case that is no conflict

### Phase 3: Two homes at once

- [x] **3.1** In `conflicts.py`, a conflict of the kind `order` where two homes with a day each are less than two days apart and `places_differ()` says that they are different towns. Same state and no town given is no conflict, and neither are homes known only by year, because people move.
  - Verify: tests for two towns on one day, for one year, and for a renamed town

## Risks

| Risk | Affects | Mitigation |
|---|---|---|
| "bef" is taken for the time of the event | questions, the profile | `_sureness()` already counts it as rough, and it reads "before" |
| A detail added earlier is offered again, because its fact looks different now | the record page | 1.2 brings the old facts in line |
| Undoing an older approval is refused, because 1.2 changed its fact | History | The refusal says to undo the later change first, which works |
| Ages and marital status in a census are often wrong | phase 2 | A conflict asks the user, and nothing is changed |

## Rollback

Revert the pull request. For phase 1, first undo "Dated ... facts" in History.

## Review

Self-checked against the code, and not independently.

## Change log

- 2027-01-02: Plan created
- 2027-01-02: Phase 1 written. Trying it showed that "Na" has two meanings
- 2027-01-02: Phase 2 written, in `marital.py` and not in `timing.py`, because `timing.py` needs `proposals.py`. Changes from the plan:
  - A record that has someone single beside their own husband or wife says nothing. A real census index has this slip.
  - "Widowed" counts only where the one marriage is known to be older than the record, and not in a record of a marriage, which may be of the next one.
  - Further conflicts: widowed before the other died, and "never married" in the tree against a record.
  - The user can say that a record is wrong. This is kept among the settled conflicts and can be undone.
  - "Widowed" narrows the search for the other's death only where the user said that someone was widowed, because only then is it searched for on their account.
- 2027-01-02: Phase 3 written. `places_differ()` takes two streets of one town, and two boroughs of New York City, for different towns, so `far_apart()` is stricter. The conflict has a kind of its own, `homes`, because "dates out of order" would be the wrong words for it
