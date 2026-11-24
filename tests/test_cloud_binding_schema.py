from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.exc import IntegrityError

from core.cloud_accounts import ACCOUNT_WHITESPACE, CLOUD_ACCOUNT_DUPLICATE
from web import database, models


@pytest.fixture
def binding_db(tmp_path, monkeypatch):
    engine = create_engine(f"sqlite:///{tmp_path / 'bindings.db'}")
    monkeypatch.setattr(database, "engine", engine)
    models.Base.metadata.create_all(engine)
    yield engine
    engine.dispose()


def _insert(conn, name, school, cloud_username):
    conn.execute(text("""
        INSERT INTO users (username, school_id, yun_username) VALUES (:name, :school, :cloud)
    """), {"name": name, "school": school, "cloud": cloud_username})


def _binding_index_sql(conn):
    return conn.scalar(text("SELECT sql FROM sqlite_master WHERE name = 'ux_users_cloud_account_key'"))


def test_clean_database_installs_partial_unique_index_and_rejects_complete_duplicates(binding_db):
    database.ensure_schema_compatibility()
    database.ensure_schema_compatibility()

    with binding_db.begin() as conn:
        statement = _binding_index_sql(conn)
        assert "CREATE UNIQUE INDEX" in statement and "WHERE" in statement
        _insert(conn, "first", "01", "SchoolId")
        with pytest.raises(IntegrityError, match=CLOUD_ACCOUNT_DUPLICATE):
            _insert(conn, "duplicate", f"{ACCOUNT_WHITESPACE}01", f"SchoolId{ACCOUNT_WHITESPACE}")
        _insert(conn, "another-school", "02", "SchoolId")
        _insert(conn, "different-case", "01", "schoolid")
        with pytest.raises(IntegrityError, match=CLOUD_ACCOUNT_DUPLICATE):
            conn.execute(text("UPDATE users SET school_id = :school WHERE username = 'another-school'"), {
                "school": "01\u3000",
            })

        _insert(conn, "incomplete", "01", None)
        _insert(conn, "also-incomplete", "01", ACCOUNT_WHITESPACE)
        _insert(conn, "no-school", None, "SchoolId")
        _insert(conn, "also-no-school", ACCOUNT_WHITESPACE, "SchoolId")
        assert conn.scalar(text("SELECT count(*) FROM users")) == 7


def test_legacy_duplicates_survive_and_unmodified_identity_stays_editable(binding_db):
    with binding_db.begin() as conn:
        _insert(conn, "first", "01", "SchoolId")
        _insert(conn, "second", "01\u3000", "\tSchoolId")
        _insert(conn, "unrelated", "09", "SchoolId")

    database.ensure_schema_compatibility()
    database.ensure_schema_compatibility()

    with binding_db.begin() as conn:
        assert _binding_index_sql(conn) is None
        assert conn.scalar(text("SELECT count(*) FROM users")) == 3
        conn.execute(text("UPDATE users SET daily_run_limit = 1 WHERE username = 'first'"))
        conn.execute(text("""
            UPDATE users SET school_id = :school, yun_username = :cloud WHERE username = 'second'
        """), {"school": "\r01", "cloud": "SchoolId\u3000"})

        with pytest.raises(IntegrityError, match=CLOUD_ACCOUNT_DUPLICATE):
            _insert(conn, "third", "01", "SchoolId")
        with pytest.raises(IntegrityError, match=CLOUD_ACCOUNT_DUPLICATE):
            conn.execute(text("UPDATE users SET school_id = '01' WHERE username = 'unrelated'"))
        conn.execute(text("UPDATE users SET yun_username = 'another-account' WHERE username = 'second'"))

    database.ensure_schema_compatibility()

    with binding_db.connect() as conn:
        assert _binding_index_sql(conn) is not None
        assert conn.scalar(text("SELECT daily_run_limit FROM users WHERE username = 'first'")) == 1


def test_triggers_prevent_concurrent_inserts_even_before_legacy_duplicates_are_cleaned(binding_db):
    with binding_db.begin() as conn:
        _insert(conn, "legacy-1", "01", "legacy")
        _insert(conn, "legacy-2", "01", "legacy")
    database.ensure_schema_compatibility()
    barrier = Barrier(2)

    def write(name):
        try:
            with binding_db.begin() as conn:
                barrier.wait(timeout=5)
                _insert(conn, name, "01", "new")
            return "inserted"
        except IntegrityError as exc:
            assert CLOUD_ACCOUNT_DUPLICATE in str(exc)
            return "duplicate"

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(write, ("left", "right"))) == ["duplicate", "inserted"]

    with binding_db.connect() as conn:
        assert _binding_index_sql(conn) is None
        assert conn.scalar(text("SELECT count(*) FROM users WHERE yun_username = 'new'")) == 1
