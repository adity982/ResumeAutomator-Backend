import pytest
from sqlalchemy import event

from app.database import SessionLocal, engine
from app.services import job_boards, openings
from tests.test_feed import greenhouse, store


def titles(db):
    return sorted(row.title for _, rows in openings.by_board(db).values() for row in rows)


def test_only_changed_boards_are_read_again():
    store(greenhouse(1))
    store(greenhouse(1, "Data Engineer"), board="greenhouse:glance")
    statements = []

    def record(connection, cursor, statement, parameters, context, many):
        statements.append((statement, parameters))

    with SessionLocal() as db:
        assert titles(db) == ["Backend Engineer", "Data Engineer"]
        event.listen(engine, "before_cursor_execute", record)
        try:
            titles(db)
            assert len(statements) == 1  # Only the check for changes.
            store(greenhouse(2, "Platform Engineer"))
            statements.clear()
            db.rollback()
            assert titles(db) == ["Data Engineer", "Platform Engineer"]  # The closed job is gone.
        finally:
            event.remove(engine, "before_cursor_execute", record)
        reads = [str(parameters) for statement, parameters in statements if "job_postings.title" in statement]  # A tuple on SQLite, a dict on Postgres.
        assert len(reads) == 1 and "greenhouse:groww" in reads[0] and "greenhouse:glance" not in reads[0]


def test_a_board_whose_jobs_all_close_is_emptied():
    store(greenhouse(1))
    with SessionLocal() as db:
        assert titles(db) == ["Backend Engineer"]
        store()
        db.rollback()
        assert titles(db) == []


@pytest.mark.parametrize("title,expected", [
    ("Software Engineer", True), ("Embedded Software Engineer - FPGA", True), ("Firmware Engineer, Hardware Platform", True),
    ("Analog IC Design Engineer", False), ("Junior HVAC Engineer", False), ("Structural Engineer", False), ("Associate Materials Engineer", False),
    ("Hardware Deployment Engineer", False), ("Field Service Engineer 1", False), ("Technical Support Engineer", True),
])
def test_other_kinds_of_engineering_are_left_out(title, expected):
    assert job_boards.is_tech(title) is expected


def test_board_names_are_readable_and_unique():
    assert all(name.strip() and "_" not in name for name in job_boards.BOARDS.values())
    assert len({key.lower() for key in job_boards.BOARDS}) == len(job_boards.BOARDS)
