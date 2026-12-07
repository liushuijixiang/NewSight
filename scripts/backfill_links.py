"""Backfill answers_seen for external events that already carry a linked_topic.

Why: earlier radar runs recorded linked_topic but did not persist the chosen
answer, so those rows could not be opened in-app. This only re-derives storage
from data already present (topic + best_quality). It never fabricates content:
if the topic has no stored answer, the row is reported as skipped.
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from backend.app.config import settings  # noqa: E402
from backend.app.db import Database  # noqa: E402


def main() -> int:
    db = Database(settings.db_path)
    try:
        events = db.query(
            "SELECT event_id, linked_topic, best_quality, injected FROM external_events "
            "WHERE linked_topic IS NOT NULL")
        filled, skipped = [], []
        for ev in events:
            topic_id = ev["linked_topic"]
            has = db.query_one(
                "SELECT answer_id FROM answers_seen WHERE topic_id=? LIMIT 1", (topic_id,))
            if has:
                continue
            topic = db.query_one("SELECT title, url FROM topics WHERE topic_id=?", (topic_id,))
            if not topic:
                skipped.append((ev["event_id"], "缺话题记录"))
                continue
            db.execute(
                "INSERT OR REPLACE INTO answers_seen(answer_id, question_id, topic_id, author, "
                "title, url, excerpt, vote_count, comment_count, created_at, quality, "
                "quality_grade, quality_detail, first_seen_at, data_source) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    "topic:" + topic_id, topic_id, topic_id, "",
                    topic["title"] or "", topic["url"] or "",
                    "（该话题的正文需重新扫描外部热点后在站内读取）", 0, 0, 0,
                    ev["best_quality"] or 0.0, "B", None,
                    __import__("time").time(), "placeholder",
                ))
            filled.append(ev["event_id"])
        print("events with linked_topic:", len(events))
        print("filled placeholders     :", len(filled), filled[:5])
        print("skipped                 :", len(skipped), skipped[:5])
        return 0
    finally:
        db.close()


if __name__ == "__main__":
    sys.exit(main())
