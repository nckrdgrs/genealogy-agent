"""Changes to the database format since version 1. Each runs once, in one transaction, after a backup."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Callable
from typing import Any
from uuid import uuid4

_COURT = """
-- A tree is a starting person. People, facts and artifacts are shared by every tree.
CREATE TABLE tree (
  id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL,
  root_id INTEGER REFERENCES person(id) ON DELETE SET NULL,
  active INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL);
CREATE UNIQUE INDEX idx_tree_active ON tree(active) WHERE active = 1;

ALTER TABLE person ADD COLUMN uid TEXT NOT NULL DEFAULT '';

ALTER TABLE document RENAME TO artifact;
ALTER TABLE artifact ADD COLUMN asset_id TEXT NOT NULL DEFAULT '';
ALTER TABLE artifact ADD COLUMN original_name TEXT NOT NULL DEFAULT '';
ALTER TABLE reading RENAME COLUMN document_id TO artifact_id;
ALTER TABLE event RENAME COLUMN document_id TO artifact_id;
ALTER TABLE lead ADD COLUMN artifact_id INTEGER REFERENCES artifact(id) ON DELETE SET NULL;
UPDATE event SET kind = 'artifact' WHERE kind = 'document';

-- Artifacts a user attached to a person by hand.
CREATE TABLE artifact_link (
  id INTEGER PRIMARY KEY AUTOINCREMENT, artifact_id INTEGER NOT NULL REFERENCES artifact(id) ON DELETE CASCADE,
  person_id INTEGER NOT NULL REFERENCES person(id) ON DELETE CASCADE, UNIQUE (artifact_id, person_id));

ALTER TABLE evidence ADD COLUMN interrogation TEXT NOT NULL DEFAULT '[]';

-- The judge's rulings. ``docket`` fingerprints the testimony heard, so new testimony calls for a new ruling.
CREATE TABLE ruling (
  id INTEGER PRIMARY KEY AUTOINCREMENT, proposal_id INTEGER NOT NULL REFERENCES proposal(id) ON DELETE CASCADE,
  docket TEXT NOT NULL, verdict TEXT NOT NULL CHECK (verdict IN ('justified', 'insufficient', 'not justified')),
  justification TEXT NOT NULL, deductive TEXT NOT NULL DEFAULT '[]', inductive TEXT NOT NULL DEFAULT '[]',
  missing TEXT NOT NULL DEFAULT '', judge TEXT NOT NULL, created_at TEXT NOT NULL);
CREATE INDEX idx_ruling_proposal ON ruling(proposal_id);

-- The live action log: what the agent did and every request it sent.
CREATE TABLE action (
  id INTEGER PRIMARY KEY AUTOINCREMENT, parent_id INTEGER, phase TEXT NOT NULL, label TEXT NOT NULL,
  detail TEXT NOT NULL DEFAULT '', status TEXT NOT NULL CHECK (status IN ('running', 'success', 'failed')),
  person_id INTEGER, started_at TEXT NOT NULL, finished_at TEXT);

-- Which people each artifact is about.
CREATE VIEW artifact_person AS
  SELECT r.artifact_id, p.child_id AS person_id, 'subject' AS role FROM evidence e
    JOIN proposal p ON p.id = e.proposal_id AND p.status IN ('pending', 'approved')
    JOIN reading r ON r.id = e.reading_id
  UNION SELECT r.artifact_id, l.parent_id, l.role FROM evidence e
    JOIN parent_link l ON l.proposal_id = e.proposal_id
      AND CASE l.role WHEN 'father' THEN e.father_rp ELSE e.mother_rp END IS NOT NULL
    JOIN reading r ON r.id = e.reading_id
  UNION SELECT r.artifact_id, f.person_id, 'named' FROM fact f
    JOIN record_person rp ON rp.id = f.record_person_id JOIN reading r ON r.id = rp.reading_id
  UNION SELECT artifact_id, person_id, 'linked' FROM artifact_link
"""


_LEADS = """
-- What the judge asked for next, and room for more than one prepared search per source.
ALTER TABLE ruling ADD COLUMN leads TEXT NOT NULL DEFAULT '[]';
CREATE TABLE request_new (
  id INTEGER PRIMARY KEY AUTOINCREMENT, person_id INTEGER NOT NULL REFERENCES person(id) ON DELETE CASCADE,
  source TEXT NOT NULL, key TEXT NOT NULL DEFAULT '', title TEXT NOT NULL, why TEXT NOT NULL,
  terms TEXT NOT NULL DEFAULT '', url TEXT NOT NULL DEFAULT '',
  status TEXT NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'done', 'nothing')),
  created_at TEXT NOT NULL, closed_at TEXT, UNIQUE (person_id, source, key));
INSERT INTO request_new (id, person_id, source, title, why, terms, url, status, created_at, closed_at)
  SELECT id, person_id, source, title, why, terms, url, status, created_at, closed_at FROM request;
DROP TABLE request;
ALTER TABLE request_new RENAME TO request;
"""


_SIBLINGS = """
-- Testimony about a brother or sister, and searches made for one. Empty means the person's own.
ALTER TABLE evidence ADD COLUMN sibling TEXT NOT NULL DEFAULT '';
ALTER TABLE lead ADD COLUMN sibling TEXT NOT NULL DEFAULT '';
DROP VIEW artifact_person;
CREATE VIEW artifact_person AS
  SELECT r.artifact_id, p.child_id AS person_id, CASE e.sibling WHEN '' THEN 'subject' ELSE 'sibling' END AS role
    FROM evidence e JOIN proposal p ON p.id = e.proposal_id AND p.status IN ('pending', 'approved')
    JOIN reading r ON r.id = e.reading_id
  UNION SELECT r.artifact_id, l.parent_id, l.role FROM evidence e
    JOIN parent_link l ON l.proposal_id = e.proposal_id
      AND CASE l.role WHEN 'father' THEN e.father_rp ELSE e.mother_rp END IS NOT NULL
    JOIN reading r ON r.id = e.reading_id
  UNION SELECT r.artifact_id, f.person_id, 'named' FROM fact f
    JOIN record_person rp ON rp.id = f.record_person_id JOIN reading r ON r.id = rp.reading_id
  UNION SELECT artifact_id, person_id, 'linked' FROM artifact_link
"""


_APPEALS = """
-- Which edition of the judge's instructions a ruling was made under. 0 is any edition before they were counted.
ALTER TABLE ruling ADD COLUMN edition INTEGER NOT NULL DEFAULT 0;
UPDATE ruling SET edition = 1 WHERE leads != '[]';

-- Requests to hear a claim again on the same testimony. The ruling appealed against stands until a new one is made.
CREATE TABLE appeal (
  id INTEGER PRIMARY KEY AUTOINCREMENT, proposal_id INTEGER NOT NULL REFERENCES proposal(id) ON DELETE CASCADE,
  grounds TEXT NOT NULL DEFAULT '',
  status TEXT NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'heard', 'dismissed', 'withdrawn')),
  outcome TEXT NOT NULL DEFAULT '', ruling_id INTEGER REFERENCES ruling(id) ON DELETE SET NULL,
  created_at TEXT NOT NULL, closed_at TEXT);
CREATE UNIQUE INDEX idx_appeal_open ON appeal(proposal_id) WHERE status = 'open';
"""


_LIVING = """
-- The user's say-so to research one person who is not known to have died, as widely as anyone else.
ALTER TABLE person ADD COLUMN research_living INTEGER NOT NULL DEFAULT 0;
"""


_KIN = """
-- More ways two people in a record can be related than parent and spouse.
CREATE TABLE record_relation_new (
  id INTEGER PRIMARY KEY AUTOINCREMENT, reading_id INTEGER NOT NULL REFERENCES reading(id) ON DELETE CASCADE,
  a_id INTEGER NOT NULL REFERENCES record_person(id) ON DELETE CASCADE,
  type TEXT NOT NULL CHECK (type IN ('parent_of', 'spouse_of', 'sibling_of', 'half_sibling_of', 'step_parent_of',
    'grandparent_of', 'aunt_uncle_of', 'cousin_of', 'in_law_of', 'relative_of')),
  b_id INTEGER NOT NULL REFERENCES record_person(id) ON DELETE CASCADE,
  stated INTEGER NOT NULL DEFAULT 1, quote TEXT NOT NULL DEFAULT '', quote_ok INTEGER NOT NULL DEFAULT 0);
INSERT INTO record_relation_new (id, reading_id, a_id, type, b_id, stated, quote, quote_ok)
  SELECT id, reading_id, a_id, type, b_id, stated, quote, quote_ok FROM record_relation;
DROP TABLE record_relation;
ALTER TABLE record_relation_new RENAME TO record_relation;
CREATE INDEX idx_rr_reading ON record_relation(reading_id);

-- Relationships between people in the tree that parent links and couples cannot express.
CREATE TABLE kin (
  id INTEGER PRIMARY KEY AUTOINCREMENT, a_id INTEGER NOT NULL REFERENCES person(id) ON DELETE CASCADE,
  type TEXT NOT NULL CHECK (type IN ('sibling_of', 'half_sibling_of', 'step_parent_of', 'grandparent_of',
    'aunt_uncle_of', 'cousin_of', 'in_law_of', 'relative_of')),
  b_id INTEGER NOT NULL REFERENCES person(id) ON DELETE CASCADE, UNIQUE (a_id, type, b_id));
CREATE INDEX idx_kin_b ON kin(b_id);

-- A name in a record that you said is this person.
CREATE TABLE record_link (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  record_person_id INTEGER NOT NULL UNIQUE REFERENCES record_person(id) ON DELETE CASCADE,
  person_id INTEGER NOT NULL REFERENCES person(id) ON DELETE CASCADE);
CREATE INDEX idx_record_link_person ON record_link(person_id);

DROP VIEW artifact_person;
CREATE VIEW artifact_person AS
  SELECT r.artifact_id, p.child_id AS person_id, CASE e.sibling WHEN '' THEN 'subject' ELSE 'sibling' END AS role
    FROM evidence e JOIN proposal p ON p.id = e.proposal_id AND p.status IN ('pending', 'approved')
    JOIN reading r ON r.id = e.reading_id
  UNION SELECT r.artifact_id, l.parent_id, l.role FROM evidence e
    JOIN parent_link l ON l.proposal_id = e.proposal_id
      AND CASE l.role WHEN 'father' THEN e.father_rp ELSE e.mother_rp END IS NOT NULL
    JOIN reading r ON r.id = e.reading_id
  UNION SELECT r.artifact_id, f.person_id, 'named' FROM fact f
    JOIN record_person rp ON rp.id = f.record_person_id JOIN reading r ON r.id = rp.reading_id
  UNION SELECT r.artifact_id, k.person_id, 'named' FROM record_link k
    JOIN record_person rp ON rp.id = k.record_person_id JOIN reading r ON r.id = rp.reading_id
  UNION SELECT artifact_id, person_id, 'linked' FROM artifact_link
"""


_REVIEW = """
-- A fact that lost a conflict. It keeps its place beside its source, but nothing goes by it any more.
ALTER TABLE fact ADD COLUMN set_aside INTEGER NOT NULL DEFAULT 0;

-- What you decided about conclusions drawn from the tree. ``text`` and ``premises`` are as they read at the time.
CREATE TABLE deduction (
  id INTEGER PRIMARY KEY AUTOINCREMENT, a_id INTEGER NOT NULL REFERENCES person(id) ON DELETE CASCADE,
  type TEXT NOT NULL, b_id INTEGER NOT NULL REFERENCES person(id) ON DELETE CASCADE,
  status TEXT NOT NULL CHECK (status IN ('accepted', 'rejected')), text TEXT NOT NULL,
  premises TEXT NOT NULL DEFAULT '[]', decided_at TEXT NOT NULL, UNIQUE (a_id, type, b_id));
CREATE INDEX idx_deduction_b ON deduction(b_id);

-- Conflicts you said are fine as they are. ``key`` is made from what each side says.
CREATE TABLE settled (
  id INTEGER PRIMARY KEY AUTOINCREMENT, key TEXT NOT NULL UNIQUE, text TEXT NOT NULL,
  reason TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL);
"""


_ADVICE = """
-- The judge's advice on a conflict, by the conflict's key. ``heard`` fingerprints the other records it was given.
CREATE TABLE advice (
  id INTEGER PRIMARY KEY AUTOINCREMENT, conflict_key TEXT NOT NULL UNIQUE, heard TEXT NOT NULL,
  side_kind TEXT NOT NULL DEFAULT '', side_id INTEGER NOT NULL DEFAULT 0, justification TEXT NOT NULL,
  leads TEXT NOT NULL DEFAULT '[]', judge TEXT NOT NULL, created_at TEXT NOT NULL);

-- Which readings were compared with the people in a conflict, and the name in each that speaks to it, if any does.
CREATE TABLE witness (
  conflict_key TEXT NOT NULL, person_id INTEGER NOT NULL REFERENCES person(id) ON DELETE CASCADE,
  reading_id INTEGER NOT NULL REFERENCES reading(id) ON DELETE CASCADE, version INTEGER NOT NULL,
  record_person_id INTEGER REFERENCES record_person(id) ON DELETE CASCADE,
  PRIMARY KEY (conflict_key, person_id, reading_id));
"""


_QUESTIONS = """
-- Your word on the questions about a person. ``kind`` is a question you closed, or 'all' for someone beyond the direct
-- ancestors whose cases you opened.
CREATE TABLE question (
  id INTEGER PRIMARY KEY AUTOINCREMENT, person_id INTEGER NOT NULL REFERENCES person(id) ON DELETE CASCADE,
  kind TEXT NOT NULL, note TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL, UNIQUE (person_id, kind));

-- Answers you turned down, by the name in the record that gave them.
CREATE TABLE refusal (
  id INTEGER PRIMARY KEY AUTOINCREMENT, person_id INTEGER NOT NULL REFERENCES person(id) ON DELETE CASCADE,
  kind TEXT NOT NULL, record_person_id INTEGER NOT NULL REFERENCES record_person(id) ON DELETE CASCADE,
  created_at TEXT NOT NULL, UNIQUE (person_id, kind, record_person_id));

-- Which readings were compared with a person, and which name in each is theirs, if any. ``outline`` fingerprints what
-- was known of the person, so they are compared again when that changes.
CREATE TABLE sighting (
  id INTEGER PRIMARY KEY AUTOINCREMENT, person_id INTEGER NOT NULL REFERENCES person(id) ON DELETE CASCADE,
  reading_id INTEGER NOT NULL REFERENCES reading(id) ON DELETE CASCADE, version INTEGER NOT NULL,
  outline TEXT NOT NULL, record_person_id INTEGER REFERENCES record_person(id) ON DELETE CASCADE,
  supports TEXT NOT NULL DEFAULT '[]', against TEXT NOT NULL DEFAULT '[]', UNIQUE (person_id, reading_id));
CREATE INDEX idx_sighting_name ON sighting(record_person_id);

-- The judge's latest ruling on the answers to one question. ``heard`` lists the names and versions it was given, and
-- ``verdicts`` its verdict on each.
CREATE TABLE answer_ruling (
  id INTEGER PRIMARY KEY AUTOINCREMENT, person_id INTEGER NOT NULL REFERENCES person(id) ON DELETE CASCADE,
  kind TEXT NOT NULL, heard TEXT NOT NULL, verdicts TEXT NOT NULL, justification TEXT NOT NULL,
  leads TEXT NOT NULL DEFAULT '[]', judge TEXT NOT NULL, created_at TEXT NOT NULL, UNIQUE (person_id, kind));
"""


_CASE_REVIEWS = """
-- How many times in a row a repeated search turned up nothing new. It is then repeated less often.
ALTER TABLE search ADD COLUMN barren INTEGER NOT NULL DEFAULT 0;

-- The latest review of a case that had run dry. ``basis`` fingerprints what was known at the time.
CREATE TABLE case_review (
  id INTEGER PRIMARY KEY AUTOINCREMENT, person_id INTEGER NOT NULL UNIQUE REFERENCES person(id) ON DELETE CASCADE,
  basis TEXT NOT NULL, assessment TEXT NOT NULL, searches TEXT NOT NULL DEFAULT '[]', reviewer TEXT NOT NULL,
  created_at TEXT NOT NULL);

-- Earlier versions blamed the artifact when an endpoint refused its key or did not know the model.
UPDATE artifact SET status = 'new', attempts = 0, error = '' WHERE status = 'failed'
  AND (error LIKE '%refused the key.%' OR error LIKE '%does not know the model%');
"""


_COSTS = """
-- What each model request was for, so that costs can be told by person and by record.
ALTER TABLE usage ADD COLUMN person_id INTEGER;
ALTER TABLE usage ADD COLUMN artifact_id INTEGER;

-- One row for each request to a source.
CREATE TABLE visit (id INTEGER PRIMARY KEY AUTOINCREMENT, at TEXT NOT NULL, source TEXT NOT NULL, person_id INTEGER);
CREATE INDEX idx_visit_source ON visit(source);
"""


_SETBACKS = """
-- Work that kept failing, how often, and until when it is left alone.
CREATE TABLE setback (item TEXT PRIMARY KEY, tries INTEGER NOT NULL, until TEXT NOT NULL);
"""

_DIGESTS = """
-- One summary for each week, by the Monday it began on.
CREATE TABLE digest (week TEXT PRIMARY KEY, data TEXT NOT NULL, made_at TEXT NOT NULL);
"""

_PAGES = """
-- Whether the source had more results than this page of the search gave.
ALTER TABLE search ADD COLUMN more INTEGER NOT NULL DEFAULT 0;
"""

_SCREEN = """
-- What a small model made of a lead by its title: likely, unlikely, or empty when it was not asked.
ALTER TABLE lead ADD COLUMN screen TEXT NOT NULL DEFAULT '';
"""

_ORDER = """
-- The pages of a long file in the order they are read, as a list. Empty means from front to back.
ALTER TABLE artifact ADD COLUMN page_order TEXT NOT NULL DEFAULT '';
"""

_LOOKS = """
-- Where on the page the reader found each person, and what came of a second look. Empty means nobody looked again.
ALTER TABLE record_person ADD COLUMN at TEXT NOT NULL DEFAULT '';
ALTER TABLE reading ADD COLUMN looks TEXT NOT NULL DEFAULT '';
UPDATE reading SET looks = 'read before the app could look again';
"""

_CORRECTIONS = """
-- What you corrected in depositions: the field, and letters read for others. Never a name or a date.
CREATE TABLE correction (
  id INTEGER PRIMARY KEY AUTOINCREMENT, at TEXT NOT NULL, record_type TEXT NOT NULL, field TEXT NOT NULL,
  letters TEXT NOT NULL);
"""

_THEORIES = """
-- What the reviews of a case hold to be possible, each with what speaks for and against it.
ALTER TABLE case_review ADD COLUMN theories TEXT NOT NULL DEFAULT '[]';
ALTER TABLE case_review ADD COLUMN private INTEGER NOT NULL DEFAULT 0;
"""

_INFORMANTS = """
-- Who gave the information in a record, and why someone who is not family is named in it.
ALTER TABLE reading ADD COLUMN informant TEXT NOT NULL DEFAULT '';
ALTER TABLE record_person ADD COLUMN role TEXT NOT NULL DEFAULT '';
"""

_SECOND = """
-- What a second judge said to the same testimony, as JSON. Empty when none was asked.
ALTER TABLE ruling ADD COLUMN second TEXT NOT NULL DEFAULT '';
"""

_DOUBTS = """
-- New evidence against parents you approved. "mark" is what a doubt rests on, so that the same is not asked twice.
CREATE TABLE doubt (
  id INTEGER PRIMARY KEY AUTOINCREMENT, proposal_id INTEGER NOT NULL REFERENCES proposal(id) ON DELETE CASCADE,
  mark TEXT NOT NULL, reasons TEXT NOT NULL,
  status TEXT NOT NULL CHECK (status IN ('open', 'kept', 'reopened')),
  created_at TEXT NOT NULL, closed_at TEXT);
CREATE INDEX idx_doubt_proposal ON doubt(proposal_id);
"""


_DETAILS = """
-- Everything else a record says, about someone it names or, with no person, about nobody in particular.
CREATE TABLE record_detail (
  id INTEGER PRIMARY KEY AUTOINCREMENT, reading_id INTEGER NOT NULL REFERENCES reading(id) ON DELETE CASCADE,
  record_person_id INTEGER REFERENCES record_person(id) ON DELETE CASCADE,
  type TEXT NOT NULL DEFAULT 'other', label TEXT NOT NULL DEFAULT '', value TEXT NOT NULL DEFAULT '',
  date TEXT NOT NULL DEFAULT '', place TEXT NOT NULL DEFAULT '', quote TEXT NOT NULL DEFAULT '',
  quote_ok INTEGER NOT NULL DEFAULT 0);
CREATE INDEX idx_detail_reading ON record_detail(reading_id);
CREATE INDEX idx_detail_person ON record_detail(record_person_id);
-- "full" when everything on the page was asked for, "wanted" while an older reading waits for that, or else empty.
ALTER TABLE reading ADD COLUMN extent TEXT NOT NULL DEFAULT '';
"""


_SOURCES = """
ALTER TABLE source_state ADD COLUMN code INTEGER NOT NULL DEFAULT 0;
ALTER TABLE source_state ADD COLUMN seconds REAL NOT NULL DEFAULT 0;
ALTER TABLE source_state ADD COLUMN worked_at TEXT NOT NULL DEFAULT '';
"""
_EXCHANGES = """
-- What one request in the action log sent to a model, and what came back. "images" is how many pictures went along.
CREATE TABLE exchange (
  action_id INTEGER PRIMARY KEY REFERENCES action(id) ON DELETE CASCADE,
  artifact_id INTEGER REFERENCES artifact(id) ON DELETE CASCADE,
  purpose TEXT NOT NULL, model TEXT NOT NULL, system TEXT NOT NULL, prompt TEXT NOT NULL,
  images INTEGER NOT NULL DEFAULT 0, reply TEXT NOT NULL DEFAULT '',
  tokens_in INTEGER NOT NULL DEFAULT 0, tokens_out INTEGER NOT NULL DEFAULT 0);
CREATE INDEX idx_exchange_artifact ON exchange(artifact_id);
"""


def _statements(script: str) -> list[str]:
    """Split a script, because executescript would commit the transaction half way."""
    result, current = [], ""
    for line in script.splitlines(keepends=True):
        current += line
        if sqlite3.complete_statement(current):
            result.append(current)
            current = ""
    return [*result, current] if current.strip() else result


def _court(conn: sqlite3.Connection) -> None:
    for sql in _statements(_COURT):
        conn.execute(sql)
    # Permanent ids for the people and artifacts already here.
    uids = {r[0]: str(uuid4()) for r in conn.execute("SELECT id FROM person").fetchall()}
    conn.executemany("UPDATE person SET uid = ? WHERE id = ?", [(u, i) for i, u in uids.items()])
    conn.executemany("UPDATE artifact SET asset_id = ?, original_name = title WHERE id = ?",
                     [(str(uuid4()), r[0]) for r in conn.execute("SELECT id FROM artifact").fetchall()])
    conn.execute("CREATE UNIQUE INDEX idx_person_uid ON person(uid)")
    conn.execute("CREATE UNIQUE INDEX idx_artifact_asset ON artifact(asset_id)")
    # Undo compares whole rows, so remembered rows need the new columns too.
    for change_id, table, row_id, *sides in conn.execute(
        "SELECT id, tbl, row_id, before, after FROM change WHERE tbl IN ('person', 'evidence')"
    ).fetchall():
        extra = {"uid": uids.setdefault(row_id, str(uuid4()))} if table == "person" else {"interrogation": "[]"}
        conn.execute("UPDATE change SET before = ?, after = ? WHERE id = ?", (
            *(json.dumps(json.loads(s) | extra) if s else None for s in sides), change_id))
    # The one tree there was becomes the active tree.
    if conn.execute("SELECT 1 FROM person").fetchone():
        saved = conn.execute("SELECT value FROM kv WHERE key = 'root'").fetchone()
        root = conn.execute("SELECT id, trim(given || ' ' || surname) FROM person WHERE id = ?",
                            (json.loads(saved[0]) if saved else None,)).fetchone()
        conn.execute("INSERT INTO tree (name, root_id, active, created_at) "
                     "VALUES (?, ?, 1, strftime('%Y-%m-%dT%H:%M:%S+00:00', 'now'))",
                     (f"{root[1]}’s family" if root else "My family", root[0] if root else None))
    conn.execute("DELETE FROM kv WHERE key = 'root'")


_PASSED_OVER = """
-- People found in records whom the user does not want in the tree beside this person.
CREATE TABLE passed_over (
  id INTEGER PRIMARY KEY AUTOINCREMENT, person_id INTEGER NOT NULL REFERENCES person(id) ON DELETE CASCADE,
  name TEXT NOT NULL);
"""


_ATTACHED = """
-- Files kept beside a record, such as the scan of a newspaper page whose text was copied. No model reads them.
CREATE TABLE attachment (
  id INTEGER PRIMARY KEY AUTOINCREMENT, uid TEXT NOT NULL UNIQUE,
  artifact_id INTEGER NOT NULL REFERENCES artifact(id) ON DELETE CASCADE,
  name TEXT NOT NULL, file TEXT NOT NULL, mime TEXT NOT NULL, sha256 TEXT NOT NULL, size INTEGER NOT NULL,
  url TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL);
CREATE INDEX idx_attachment_artifact ON attachment(artifact_id);
-- These were left for the user because the agent could not copy them. Now it can.
UPDATE lead SET status = 'new', attempts = 0 WHERE source = 'dpla' AND status = 'open';
"""


_FAMILIES = """
-- Notes on an event and the source of a marriage, which family files have and the app dropped before.
ALTER TABLE fact ADD COLUMN note TEXT NOT NULL DEFAULT '';
ALTER TABLE couple ADD COLUMN source TEXT NOT NULL DEFAULT '';
ALTER TABLE couple ADD COLUMN note TEXT NOT NULL DEFAULT '';
-- What kind of parent this is: empty for a parent by birth, or where nobody said.
ALTER TABLE parent_link ADD COLUMN kind TEXT NOT NULL DEFAULT ''
  CHECK (kind IN ('', 'adoptive', 'foster', 'step', 'other'));
-- Further parents, such as adoptive ones, beside the father and mother whose line is researched.
CREATE TABLE other_parent (
  id INTEGER PRIMARY KEY AUTOINCREMENT, child_id INTEGER NOT NULL REFERENCES person(id) ON DELETE CASCADE,
  parent_id INTEGER NOT NULL REFERENCES person(id) ON DELETE CASCADE,
  role TEXT NOT NULL CHECK (role IN ('father', 'mother')),
  kind TEXT NOT NULL DEFAULT '' CHECK (kind IN ('', 'adoptive', 'foster', 'step', 'other')),
  status TEXT NOT NULL CHECK (status IN ('confirmed', 'imported')),
  strength TEXT NOT NULL DEFAULT '' CHECK (strength IN ('', 'possible', 'probable', 'proven')),
  proposal_id INTEGER REFERENCES proposal(id), UNIQUE (child_id, parent_id));
CREATE INDEX idx_other_parent_parent ON other_parent(parent_id);
-- Pictures of people. Models never see them.
CREATE TABLE photo (
  id INTEGER PRIMARY KEY AUTOINCREMENT, uid TEXT NOT NULL UNIQUE,
  person_id INTEGER NOT NULL REFERENCES person(id) ON DELETE CASCADE,
  title TEXT NOT NULL DEFAULT '', file TEXT NOT NULL, sha256 TEXT NOT NULL, portrait INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL);
CREATE INDEX idx_photo_person ON photo(person_id);
"""


_COPIES = """
-- Pages left for the user to save by hand. The agent now copies these itself.
UPDATE lead SET status = 'new', attempts = 0 WHERE source IN ('loc-newspapers', 'dpla') AND status = 'open';
"""


_OUTCOMES = """
-- How a search ended: found, nothing or failed. A failure was kept as a search that found nothing.
ALTER TABLE search ADD COLUMN outcome TEXT NOT NULL DEFAULT 'found' CHECK (outcome IN ('found', 'nothing', 'failed'));
UPDATE search SET outcome = 'failed' WHERE results = 0;
UPDATE search SET outcome = 'nothing' WHERE results = 0 AND EXISTS (SELECT 1 FROM event e WHERE e.kind = 'search'
  AND e.person_id = search.person_id AND instr(e.message, ' for ' || search.description || ': nothing found') > 0);
"""


_NAMES_AND_DATES = """
-- Catherine was not known as Kate, nor Eleanor as Nellie, and “BEF 12 MAR 1900” was read as 1900. Records passed over
-- by those rules are compared once more.
DELETE FROM comparison WHERE outcome IN ('different', 'silent');
DELETE FROM sighting WHERE record_person_id IS NULL;
"""


_SCRIPTS = """
-- What came of each page whose scripts were run in the browser container. Only the site is kept.
CREATE TABLE script_run (
  id INTEGER PRIMARY KEY AUTOINCREMENT, at TEXT NOT NULL, host TEXT NOT NULL,
  outcome TEXT NOT NULL CHECK (outcome IN ('helped', 'lacking', 'stopped', 'down')));
-- 1 for a page that did not name the person and has scripts that were not run.
ALTER TABLE lead ADD COLUMN unrun INTEGER NOT NULL DEFAULT 0;
UPDATE lead SET unrun = 1 WHERE source = 'web-search' AND status = 'failed' AND EXISTS (
  SELECT 1 FROM event e WHERE e.person_id = lead.person_id AND e.kind = 'source'
  AND e.message = 'Could not use ' || lead.title || ': The person is not named on this page.');
"""


def _remember(conn: sqlite3.Connection, table: str, extra: dict[str, Any]) -> None:
    """Undo compares whole rows, so remembered rows need the new columns too."""
    for change_id, *sides in conn.execute("SELECT id, before, after FROM change WHERE tbl = ?", (table,)).fetchall():
        conn.execute("UPDATE change SET before = ?, after = ? WHERE id = ?", (
            *(json.dumps(extra | json.loads(s)) if s else None for s in sides), change_id))


def _follow(conn: sqlite3.Connection) -> None:
    for sql in _statements(_LEADS):
        conn.execute(sql)
    _remember(conn, "ruling", {"leads": "[]"})


def _second(conn: sqlite3.Connection) -> None:
    for sql in _statements(_SECOND):
        conn.execute(sql)
    _remember(conn, "ruling", {"second": ""})


def _siblings(conn: sqlite3.Connection) -> None:
    for sql in _statements(_SIBLINGS):
        conn.execute(sql)
    _remember(conn, "evidence", {"sibling": ""})


def _appeals(conn: sqlite3.Connection) -> None:
    for sql in _statements(_APPEALS):
        conn.execute(sql)
    _remember(conn, "ruling", {"edition": 0})


def _living(conn: sqlite3.Connection) -> None:
    for sql in _statements(_LIVING):
        conn.execute(sql)
    _remember(conn, "person", {"research_living": 0})


def _kin(conn: sqlite3.Connection) -> None:
    for sql in _statements(_KIN):
        conn.execute(sql)


def _ocr(conn: sqlite3.Connection) -> None:
    """What an OCR model read on the same pages, kept beside the deposition."""
    for column in ("ocr_text", "ocr_by", "ocr_error"):
        conn.execute(f"ALTER TABLE reading ADD COLUMN {column} TEXT NOT NULL DEFAULT ''")


def _review(conn: sqlite3.Connection) -> None:
    for sql in _statements(_REVIEW):
        conn.execute(sql)
    _remember(conn, "fact", {"set_aside": 0})


def _advice(conn: sqlite3.Connection) -> None:
    for sql in _statements(_ADVICE):
        conn.execute(sql)


def _questions(conn: sqlite3.Connection) -> None:
    for sql in _statements(_QUESTIONS):
        conn.execute(sql)


def _levels(conn: sqlite3.Connection) -> None:
    """How surely each record is about the person. Left empty here: the agent works it out for older ones."""
    conn.execute("ALTER TABLE evidence ADD COLUMN level TEXT NOT NULL DEFAULT ''")
    _remember(conn, "evidence", {"level": ""})


def _decisions(conn: sqlite3.Connection) -> None:
    """Why a claim was rejected, and which testimony it was put off with."""
    for column in ("reason", "put_off"):
        conn.execute(f"ALTER TABLE proposal ADD COLUMN {column} TEXT NOT NULL DEFAULT ''")
    _remember(conn, "proposal", {"reason": "", "put_off": ""})


def _runs(script: str) -> Callable[[sqlite3.Connection], None]:
    """A migration that is only a script."""
    def upgrade(conn: sqlite3.Connection) -> None:
        for sql in _statements(script):
            conn.execute(sql)
    return upgrade


def _families(conn: sqlite3.Connection) -> None:
    for sql in _statements(_FAMILIES):
        conn.execute(sql)
    _remember(conn, "fact", {"note": ""})
    _remember(conn, "couple", {"source": "", "note": ""})
    _remember(conn, "parent_link", {"kind": ""})


def _case_reviews(conn: sqlite3.Connection) -> None:
    for sql in _statements(_CASE_REVIEWS):
        conn.execute(sql)


def _addresses(conn: sqlite3.Connection) -> None:
    """Permanent ids for trees and prepared searches, which have pages of their own."""
    for table in ("tree", "request"):
        conn.execute(f"ALTER TABLE {table} ADD COLUMN uid TEXT NOT NULL DEFAULT ''")
        conn.executemany(f"UPDATE {table} SET uid = ? WHERE id = ?",
                         [(str(uuid4()), r[0]) for r in conn.execute(f"SELECT id FROM {table}").fetchall()])
        conn.execute(f"CREATE UNIQUE INDEX idx_{table}_uid ON {table}(uid)")


MIGRATIONS: list[tuple[int, Callable[[sqlite3.Connection], None]]] = [
    (2, _court), (3, _follow), (4, _siblings), (5, _appeals), (6, _living), (7, _kin),
    (8, _ocr), (9, _review), (10, _advice), (11, _questions),
    (12, _case_reviews),
    (13, _runs(_COSTS)), (14, _runs(_SETBACKS)), (15, _runs(_DIGESTS)),
    (16, _runs(_PAGES)), (17, _runs(_SCREEN)), (18, _runs(_ORDER)), (19, _runs(_LOOKS)),
    (20, _runs(_CORRECTIONS)), (21, _runs(_THEORIES)), (22, _runs(_INFORMANTS)),
    (23, _second), (24, _runs(_DOUBTS)), (25, _runs(_DETAILS)),
    (26, _runs(_EXCHANGES)), (27, _runs(_SOURCES)),
    (28, _addresses), (29, _runs(_PASSED_OVER)),
    (30, _runs(_ATTACHED)), (31, _families), (32, _runs(_COPIES)), (33, _runs(_OUTCOMES)), (34, _levels),
    (35, _decisions), (36, _runs(_NAMES_AND_DATES)), (37, _runs(_SCRIPTS))]
