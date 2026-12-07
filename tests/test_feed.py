"""Module E: the feed must explain itself and degrade read content, not delete it."""
from __future__ import annotations

import json
import time

from backend.app.db import Database, now
from backend.app.feed import FeedService
from backend.app.memory import ReadMemory
from backend.app.quality import Answer
from backend.app.quality import QualityScore
from backend.app.zhihu_api import ApiResult

NOW = int(time.time())


def test_existing_answer_does_not_reactivate_stale_topic(feed, db, topics, monkeypatch):
    topics.upsert(topic_id='123', title='A topic')
    _seed_answer(db, '456', '123', 0.9, 'A', 'Existing answer')
    db.execute("UPDATE topics SET state='STALE' WHERE topic_id='123'")
    result = ApiResult({'Data': {'Items': [{
        'ContentID': '456', 'Url': 'https://www.zhihu.com/question/123/answer/456',
        'ContentText': 'Existing answer', 'Title': 'A topic',
    }]}}, 'live', 'search')
    monkeypatch.setattr(feed.client, 'zhihu_search', lambda *args, **kwargs: result)
    monkeypatch.setattr('backend.app.feed.score_answer', lambda a, **kwargs: QualityScore(a.answer_id, 0.9, 'A'))
    feed.ingest_question('123', 'A topic')
    assert topics.get('123')['state'] == 'STALE'


def _seed_answer(db: Database, aid: str, qid: str, quality: float, grade: str,
                 excerpt: str, age_h: float = 2.0, votes: int = 10) -> None:
    db.execute(
        """INSERT INTO answers_seen(answer_id, question_id, topic_id, author, title, url,
             excerpt, vote_count, comment_count, created_at, edited_at, authority, quality,
             quality_grade, quality_detail, first_seen_at, data_source)
           VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (aid, qid, qid, "作者甲", f"问题 {qid}", f"https://www.zhihu.com/question/{qid}/answer/{aid}",
         excerpt, votes, 3, int(NOW - age_h * 3600), int(NOW - age_h * 3600), "2", quality,
         grade, json.dumps({"features": {"information_gain": 0.72}}), NOW, "live"))


def test_feed_marks_read_answers_and_keeps_them_when_asked(feed: FeedService,
                                                           memory: ReadMemory, db: Database,
                                                           topics):
    topics.upsert(topic_id="q1", title="问题 q1", valid_new_answers=1, avg_quality=0.7)
    _seed_answer(db, "a1", "q1", 0.74, "A", "这是一段足够长的正文，包含数据 38 亿与结论。")
    memory.record_read(Answer(answer_id="a1", question_id="q1", title="问题 q1",
                              excerpt="这是一段足够长的正文，包含数据 38 亿与结论。", url="u"),
                       body="这是一段足够长的正文，包含数据 38 亿与结论。")

    visible = feed.build(include_read=False)
    assert all(not (i["read"] and i["change_kind"] != "substantive")
               for i in visible["items"])
    everything = feed.build(include_read=True)
    assert any(i["id"] == "a1" and i["read"] for i in everything["items"])

    row = next(i for i in everything["items"] if i["id"] == "a1")
    assert "已读" in " ".join(row["reasons"])
    assert row["quality_grade"] == "A"


def test_feed_resurfaces_substantively_updated_answer(feed: FeedService, memory: ReadMemory,
                                                     db: Database, topics):
    topics.upsert(topic_id="q1", title="问题 q1")
    body = "原始正文，说明三点事实，包含数据 12 万辆。" * 3
    _seed_answer(db, "a1", "q1", 0.70, "B", body)
    memory.record_read(Answer(answer_id="a1", question_id="q1", title="t", excerpt=body,
                              url="u"), body=body)
    new_body = body + "\n重大更新：" + "新增了两份财报数据与一个官方链接 https://e.com/x 。" * 4
    memory.record_read(Answer(answer_id="a1", question_id="q1", title="t", excerpt=new_body,
                              url="u"), body=new_body)

    out = feed.build(include_read=False)
    ids = [i["id"] for i in out["items"]]
    assert "a1" in ids
    row = next(i for i in out["items"] if i["id"] == "a1")
    assert "updated" in row["tags"]
    assert "实质更新" in " ".join(row["reasons"])


def test_feed_every_row_explains_and_links(feed: FeedService, db: Database, topics):
    topics.upsert(topic_id="q1", title="问题 q1", valid_new_answers=2, avg_quality=0.8)
    _seed_answer(db, "a1", "q1", 0.80, "A", "有数据 42% 和引用 https://e.com/a 的正文。" * 3)
    out = feed.build()
    row = out["items"][0]
    for key in ("title", "source", "published_at", "quality", "quality_grade", "read",
                "reasons", "url", "topic_state", "data_source"):
        assert key in row
    assert row["reasons"]
    assert row["url"].startswith("https://www.zhihu.com/")
    assert row["rank_components"]


def test_feed_sort_modes(feed: FeedService, db: Database, topics):
    topics.upsert(topic_id="q1", title="问题 q1")
    _seed_answer(db, "old_high", "q1", 0.90, "A", "旧但质量高的回答。" * 20, age_h=90)
    _seed_answer(db, "new_low", "q1", 0.50, "C", "新的低质量回答。" * 5, age_h=0.2)
    by_quality = feed.build(sort="quality")["items"]
    assert by_quality[0]["id"] == "old_high"
    by_fresh = feed.build(sort="freshness")["items"]
    assert by_fresh[0]["id"] == "new_low"


def test_feed_modes_filter_correctly(feed: FeedService, memory: ReadMemory, db: Database,
                                     topics):
    topics.upsert(topic_id="q1", title="问题 q1", valid_new_answers=1, avg_quality=0.8)
    _seed_answer(db, "a1", "q1", 0.80, "A", "未读的高质量回答。" * 10)
    _seed_answer(db, "a2", "q1", 0.40, "D", "已读的低质量回答。" * 10)
    memory.record_read(Answer(answer_id="a2", question_id="q1", title="t",
                              excerpt="已读的低质量回答。" * 10, url="u"),
                       body="已读的低质量回答。" * 10)
    assert [i["id"] for i in feed.build(mode="high_quality")["items"]] == ["a1"]
    assert [i["id"] for i in feed.build(mode="read", include_read=True)["items"]] == ["a2"]
    assert [i["id"] for i in feed.build(mode="filtered", include_read=True)["items"]] == ["a2"]
    assert feed.build(mode="external")["items"] == []


def test_feed_quality_is_independent_of_votes(feed: FeedService, db: Database, topics):
    topics.upsert(topic_id="q1", title="问题 q1")
    _seed_answer(db, "viral", "q1", 0.30, "D", "转发的短评。" * 5, votes=99999)
    _seed_answer(db, "deep", "q1", 0.86, "A", "带数据的深度分析。" * 20, votes=3)
    items = feed.build(sort="quality")["items"]
    assert items[0]["id"] == "deep"
    assert items[0]["votes"] < items[1]["votes"]


def test_digest_reports_real_counts(feed: FeedService, db: Database, topics):
    topics.upsert(topic_id="q1", title="问题 q1", valid_new_answers=1, avg_quality=0.7)
    d = feed.digest()
    assert d["topics"]["total"] >= 1
    assert "read" in d and "radar" in d and "api" in d
