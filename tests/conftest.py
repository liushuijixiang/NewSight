"""Shared fixtures. All offline: no network, no real credentials needed."""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from backend.app.config import Settings  # noqa: E402
from backend.app.db import Database  # noqa: E402
from backend.app.feed import FeedService  # noqa: E402
from backend.app.memory import ReadMemory  # noqa: E402
from backend.app.radar import Radar  # noqa: E402
from backend.app.topics import TopicStore  # noqa: E402
from backend.app.zhihu_api import ZhihuClient  # noqa: E402


@pytest.fixture()
def settings(tmp_path: Path) -> Settings:
    s = Settings(db_path=tmp_path / "test.sqlite3", access_secret="test-secret",
                 data_mode="fixture")
    s.cache_ttl_seconds = 0
    return s


@pytest.fixture()
def db(settings: Settings) -> Database:
    database = Database(settings.db_path)
    yield database
    database.close()


@pytest.fixture()
def client(settings: Settings, db: Database) -> ZhihuClient:
    class NoNet:
        def get(self, *a, **k):
            raise AssertionError("network access in offline test")

        post = get

    return ZhihuClient(settings, db, session=NoNet())


@pytest.fixture()
def memory(db: Database, settings: Settings) -> ReadMemory:
    return ReadMemory(db, ratio_gate=settings.substantive_change_ratio,
                      char_gate=settings.substantive_change_chars)


@pytest.fixture()
def topics(db: Database, settings: Settings) -> TopicStore:
    return TopicStore(db, settings)


@pytest.fixture()
def radar(settings: Settings, db: Database, client: ZhihuClient) -> Radar:
    return Radar(settings, db, client)


@pytest.fixture()
def feed(settings: Settings, db: Database, client: ZhihuClient,
         memory: ReadMemory, topics: TopicStore, radar: Radar) -> FeedService:
    return FeedService(db, settings, client, memory, topics, radar)


@pytest.fixture()
def fixtures_dir() -> Path:
    return ROOT / "tests" / "fixtures"


def load_fixture(name: str) -> dict:
    return json.loads((ROOT / "tests" / "fixtures" / name).read_text(encoding="utf-8"))
