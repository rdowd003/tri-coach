"""Shared pytest fixtures.

`db` gives a transaction-scoped SQLAlchemy Session bound to the local tri_coach Postgres. Every
test runs inside a transaction that is rolled back at teardown, so DB tests never pollute real
data. If the database isn't reachable (Docker down), DB-backed tests skip rather than fail —
the pure-function suite stays green either way.
"""

from __future__ import annotations

import pytest
from sqlalchemy.orm import sessionmaker

from tri.db import get_engine


@pytest.fixture
def db():
    try:
        engine = get_engine()
        conn = engine.connect()
    except Exception as e:  # pragma: no cover - environment-dependent
        pytest.skip(f"Postgres unavailable: {e}")

    trans = conn.begin()
    session = sessionmaker(bind=conn, expire_on_commit=False)()
    try:
        yield session
    finally:
        session.close()
        trans.rollback()
        conn.close()