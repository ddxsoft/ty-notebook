import pytest
from sqlalchemy.engine import make_url

from app.infrastructure.database.settings import resolve_profile


def test_server_connection_preserves_auth_and_options(tmp_path):
    url = "postgresql+asyncpg://tester:p%40ss%25word@localhost/demo?ssl=require"
    settings = resolve_profile({"DATABASE_URL": url}, root=tmp_path)
    assert make_url(settings.url) == make_url(url)
    assert "p@ss" not in repr(settings)


def test_reject_unverified_test_database():
    from tests.m1.pg_guard import verify_target

    with pytest.raises(RuntimeError):
        verify_target("postgresql+asyncpg://someone@localhost/demo", {})
