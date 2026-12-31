"""A small in-memory copy of open postings, so a request never re-reads the whole table.

Only boards whose rows changed are read again. Other processes' writes are seen on the next request,
because the check asks the database, not a timer.
"""
from __future__ import annotations

import datetime as dt
import sys
from threading import Lock
from typing import NamedTuple

from sqlalchemy import func

from .. import models


class Opening(NamedTuple):
    id: int
    board_key: str
    company: str
    title: str
    location: str
    cities: tuple[str, ...]
    remote: bool
    in_india: bool
    url: str
    skills: tuple[str, ...]
    level: str
    min_years: int | None
    posted_at: dt.datetime | None
    reposted_from: dt.datetime | None
    first_seen_at: dt.datetime
    last_seen_at: dt.datetime


_COLUMNS = [getattr(models.JobPosting, name) for name in Opening._fields]
_lock = Lock()
_boards: dict[str, tuple[tuple, tuple[Opening, ...]]] = {}


def _utc(value: dt.datetime | None) -> dt.datetime | None:
    if value is None:
        return None
    return value.replace(tzinfo=dt.timezone.utc) if value.tzinfo is None else value.astimezone(dt.timezone.utc)


def _opening(row) -> Opening:
    # Interning keeps one copy of each repeated word: thousands of postings share a few hundred.
    return Opening(*row)._replace(
        board_key=sys.intern(row.board_key), company=sys.intern(row.company), level=sys.intern(row.level),
        cities=tuple(map(sys.intern, row.cities)), skills=tuple(map(sys.intern, row.skills)),
        posted_at=_utc(row.posted_at), reposted_from=_utc(row.reposted_from),
        first_seen_at=_utc(row.first_seen_at), last_seen_at=_utc(row.last_seen_at),
    )


def by_board(db) -> dict[str, tuple[tuple, tuple[Opening, ...]]]:
    """Return {board: (version, open postings)}. The version changes whenever the board's rows do."""
    posting = models.JobPosting
    # Every successful read of a board stamps last_seen_at or closed_at on its rows.
    # Ask before taking the lock: whoever holds it must already have a database connection.
    versions = {
        row[0]: tuple(row[1:])
        for row in db.query(posting.board_key, func.count(posting.id), func.max(posting.id), func.max(posting.last_seen_at), func.max(posting.closed_at)).group_by(posting.board_key)
    }
    with _lock:
        changed = [key for key, version in versions.items() if key not in _boards or _boards[key][0] != version]
        fresh: dict[str, list[Opening]] = {key: [] for key in changed}
        for start in range(0, len(changed), 200):
            for row in db.query(*_COLUMNS).filter(posting.board_key.in_(changed[start:start + 200]), posting.closed_at.is_(None)):
                fresh[row.board_key].append(_opening(row))
        for key, rows in fresh.items():
            _boards[key] = (versions[key], tuple(rows))
        for key in _boards.keys() - versions.keys():
            del _boards[key]
        return dict(_boards)


def current(db, trusted_since: dt.datetime) -> list[Opening]:
    """Open postings an employer's board has confirmed since the given time."""
    return [row for _, rows in by_board(db).values() for row in rows if row.last_seen_at > trusted_since]
