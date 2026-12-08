from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session

from web import database, models


def test_effective_cache_migration_preserves_raw_and_distinguishes_unknown_from_zero(tmp_path, monkeypatch):
    engine = create_engine(f"sqlite:///{tmp_path / 'cache.db'}")
    monkeypatch.setattr(database, "engine", engine)
    models.Base.metadata.create_all(engine)
    with engine.begin() as conn:
        conn.execute(text("ALTER TABLE users DROP COLUMN current_effective_runs"))
        conn.execute(text("ALTER TABLE users DROP COLUMN term_effective_minutes"))
        conn.execute(text("""
            INSERT INTO users (id, username, current_qualified_runs, term_qualified_minutes)
            VALUES (1, 'existing', 2, '{"07:00": 2}')
        """))

    database.ensure_schema_compatibility()

    with Session(engine) as session:
        user = session.get(models.User, 1)
        assert (user.current_qualified_runs, user.term_qualified_minutes) == (2, {"07:00": 2})
        assert user.current_effective_runs is None and user.term_effective_minutes is None
        user.current_effective_runs = 0
        user.term_effective_minutes = {}
        session.add(models.User(id=2, username="new"))
        session.commit()

    database.ensure_schema_compatibility()

    with Session(engine) as session:
        synced_user = session.get(models.User, 1)
        new_user = session.get(models.User, 2)
        assert (synced_user.current_effective_runs, synced_user.term_effective_minutes) == (0, {})
        assert new_user.current_effective_runs is None and new_user.term_effective_minutes is None
