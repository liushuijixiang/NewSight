"""Scene: default 'latest' view must fade read items, not drop them."""
from __future__ import annotations

import json
import time

from backend.app.feed import FeedService
from backend.app.memory import ReadMemory
from backend.app.quality import Answer
from backend.app.db import Database

NOW = int(time.time())
BODY = "一条包含数据 38 亿与结论的回答，用于验证淡出行为。" * 4


def _seed(db: Database, aid: str, qid: str) -> None:
    db.execute(
        """INSERT INTO answers_seen(answer_id, question_id, topic_id, author, title, url,
             excerpt, vote_count, comment_count, created_at, edited_at, authority, quality,
             quality_grade, quality_detail, first_seen_at, data_source)
           VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (aid, qid, qid, "作者", f"问题 {qid}",
         f"https://www.zhihu.com/question/{qid}/answer/{aid}", BODY, 10, 2,
         NOW - 3600, NOW - 3600, "2", 0.7, "B", json.dumps({"features": {}}), NOW, "live"))


def test_latest_view_removes_read_items(feed: FeedService, memory: ReadMemory,
                                        db: Database, topics):
    topics.upsert(topic_id="q1", title="问题 q1")
    _seed(db, "a1", "q1")
    memory.record_read(Answer(answer_id="a1", question_id="q1", title="t", excerpt=BODY,
                              url="u"), body=BODY)
    # once read, it leaves the default feed entirely
    latest = feed.build(mode="latest")
    assert [i["id"] for i in latest["items"]] == []
    # but is still reachable via the explicit "全部候选" (include_read) view
    full = feed.build(mode="latest", include_read=True)
    assert [i["id"] for i in full["items"]] == ["a1"]
    assert full["items"][0]["read"] is True


def test_new_answers_view_excludes_read(feed: FeedService, memory: ReadMemory,
                                        db: Database, topics):
    topics.upsert(topic_id="q1", title="问题 q1")
    _seed(db, "a1", "q1")
    memory.record_read(Answer(answer_id="a1", question_id="q1", title="t", excerpt=BODY,
                              url="u"), body=BODY)
    assert feed.build(mode="new_answers")["items"] == []


def test_digest_exposes_mode_counts(feed: FeedService, db: Database, topics):
    topics.upsert(topic_id="q1", title="问题 q1")
    _seed(db, "a1", "q1")
    counts = feed.digest()["counts"]
    assert set(counts) >= {"latest", "external", "all", "new_answers",
                           "high_quality", "topic_updates"}
    assert counts["all"] >= 1
