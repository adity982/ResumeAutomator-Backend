import datetime as dt

from app.worker import lease_utc


def test_postgres_lease_in_india_timezone_matches_the_original_utc_claim():
    claim = dt.datetime(2026, 11, 1, 7, 0, tzinfo=dt.timezone.utc)
    database_value = claim.astimezone(dt.timezone(dt.timedelta(hours=5, minutes=30)))
    assert database_value.replace(tzinfo=dt.timezone.utc) != claim
    assert lease_utc(database_value) == claim


def test_sqlite_naive_utc_lease_retains_its_meaning():
    value = dt.datetime(2026, 11, 1, 7, 0)
    assert lease_utc(value) == value.replace(tzinfo=dt.timezone.utc)
