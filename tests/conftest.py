"""Shared test setup.

Environment variables must be set before any project module is imported:
several modules read them at import time (e.g. ``ext.embeds`` reads
``COMMAND_PREFIX``) and ``database`` creates its engine from ``DATABASE_URL``
on import, so this runs before pytest collects any test module.
"""

import os
import tempfile
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest
from anthropic import RateLimitError

ROOT = Path(__file__).resolve().parent.parent

# ext.embeds resolves its data directory relative to the working directory
os.chdir(ROOT)

_SESSION_DB_DIR = tempfile.mkdtemp(prefix="anikethai-tests-")
os.environ["DATABASE_URL"] = "sqlite:///" + os.path.join(_SESSION_DB_DIR, "session.db")
os.environ.setdefault("COMMAND_PREFIX", "!")
os.environ.setdefault("ANTHROPIC_API_KEY", "sk-ant-test-not-a-real-key")
os.environ.setdefault("TIMEZONE", "UTC")

from discord import HTTPException, NotFound, TextChannel  # noqa: E402
from sqlalchemy import create_engine  # noqa: E402

import database  # noqa: E402


@pytest.fixture
def db(tmp_path, monkeypatch):
    """Point the database module at a fresh, migrated SQLite file."""
    engine = create_engine(f"sqlite:///{tmp_path / 'test.db'}")
    monkeypatch.setattr(database, "engine", engine)
    database.migrate_db()
    yield database
    engine.dispose()


def make_text_channel(channel_id: int = 1000) -> MagicMock:
    """A mock that passes ``isinstance(x, TextChannel)`` checks."""
    channel = MagicMock(spec=TextChannel)
    channel.id = channel_id
    channel.send = AsyncMock()
    channel.fetch_message = AsyncMock()
    return channel


def http_error(cls=HTTPException, status: int = 500):
    response = MagicMock()
    response.status = status
    response.reason = "error"
    return cls(response, "boom")


def not_found():
    return http_error(NotFound, 404)


def rate_limit_error(msg: str) -> RateLimitError:
    request = httpx.Request("POST", "https://api.anthropic.com/v1/messages")
    return RateLimitError(msg, response=httpx.Response(429, request=request), body=None)
