"""Radar must persist the answer it links to, or the UI cannot open it in-app."""
from __future__ import annotations

import json
import time

import pytest

from backend.app.radar import Radar

NOW = int(time.time())

RICH = (
    "我们用 hybrid X25519MLKEM768 在边缘节点做了压测：握手延迟增加 1.8 ms，"
    "包体积增加 1.2 KB。完整数据在 https://example.org/pq-bench ，"
    "与官方博客量级一致。另外补一组 TLS 1.3 对照实验，结论相同。"
)

ARTICLE_ITEM = {
    "Title": "Post-quantum migration in practice",
    "ContentType": "Article",
    "ContentID": "-2311037182067199866",
    "ContentText": RICH,
    "Url": "https://zhuanlan.zhihu.com/p/2112215769207645479",
    "VoteUpCount": 40,
    "CommentCount": 12,
    "AuthorName": "安全研究员",
    "AuthorityLevel": "1",
    "EditTime": NOW - 3600,
    "CreateTime": NOW - 7200,
}


@pytest.fixture()
def wired(settings, db, monkeypatch):
    from backend.app.radar import ExternalItem
    from backend.app.zhihu_api import ApiResult
    from backend.app.config import EP_ZHIHU_SEARCH

    item = ExternalItem(
        event_id="hn:1", title="Post-quantum migration in practice",
        category="tech_ai", source_name="Hacker News",
        source_url="https://example.org/hn", published_at=NOW - 3600,
        discovered_at=NOW, points=400, comments=120)

    entry = {"item": item, "corroborations": 1, "importance": 0.9,
             "why": ["test"], "official_hit": False, "official_topic": None,
             "cluster": [item]}

    client = type("C", (), {})()
    client.zhihu_search = lambda q=None, count=10, force=False: ApiResult(
        {"Data": {"Items": [ARTICLE_ITEM]}}, "live", EP_ZHIHU_SEARCH)
    client.hot_list = lambda limit=30, force=False: ApiResult(
        {"Data": {"Items": []}}, "live", "/api/v1/content/hot_list")

    radar = Radar(settings, db, client)
    return radar, entry


def test_linked_article_answer_is_persisted(wired, db):
    radar, entry = wired
    result = radar._evaluate_event(entry, 1)
    assert result["decision"] == "inject"
    assert result["topic_id"].startswith("article:")

    radar._persist_decision(result, entry)

    row = db.query_one("SELECT * FROM answers_seen WHERE answer_id=?",
                       (result["best_answer"]["answer_id"],))
    assert row is not None, "linked answer must be stored for in-app reading"
    assert row["topic_id"] == result["topic_id"]
    assert "hybrid" in row["excerpt"]
    assert row["quality"] > 0

    topic = db.query_one("SELECT * FROM topics WHERE topic_id=?", (result["topic_id"],))
    assert topic is not None


def test_rejected_event_still_records_link_but_does_not_inject(wired, db):
    radar, entry = wired
    entry = dict(entry, item=type(entry["item"])(
        event_id="hn:2", title="Post-quantum migration in practice",
        category="tech_ai", source_name="Hacker News",
        source_url="https://example.org/hn2", published_at=NOW - 3600,
        discovered_at=NOW, points=5, comments=1))
    result = radar._evaluate_event(entry, 1)
    result["decision"] = "reject"
    result["reason"] = "test reject"
    radar._persist_decision(result, entry)
    ev = db.query_one("SELECT * FROM external_events WHERE event_id='hn:2'")
    assert ev["injected"] == 0
    assert ev["decision"].startswith("reject")
