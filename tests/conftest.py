"""Shared pytest fixtures. pytest loads this file automatically for every test in tests/."""

import psycopg
import pytest

from app.config import get_settings


@pytest.fixture
def db():
    """A connection whose changes are rolled back after the test."""
    url = get_settings().database_url
    if url is None:
        pytest.skip("DATABASE_URL is not set")
    try:
        conn = psycopg.connect(url.get_secret_value(), connect_timeout=3)
    except psycopg.OperationalError:
        pytest.skip("Postgres is not running")
    latest_column = conn.execute(
        "SELECT 1 FROM information_schema.columns WHERE table_name = 'bugfix_plans' AND column_name = 'test_summary'"
    ).fetchone()
    if latest_column is None:  # migration 008 adds this column
        conn.close()
        pytest.skip("Run migrations first: python -m scripts.migrate")
    try:
        yield conn
    finally:
        conn.rollback()
        conn.close()