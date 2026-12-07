"""Seed deterministic demo data, explicitly labelled as test data.

With no Access Secret the dashboard would be empty, and a demo needs something
on screen. The honest way is to mark every synthetic row as ``fixture``, so the
UI prints the badge and nobody mistakes it for live data.

Never called by the API -- only by ``scripts/seed_demo.py`` -- so a live
deployment cannot silently show fake rows.
"""
from __future__ import annotations

import json
from pathlib import Path

from .db import now
from .memory import ReadMemory
from .quality import Answer, score_answer

DATA_FILE = Path(__file__).with_name("fixtures_demo.json")

ANSWER_SQL = (
    "INSERT INTO answers_seen(answer_id, question_id, topic_id, author, title,"
    " url, excerpt, vote_count, comment_count, created_at, edited_at,"
    " authority, quality, quality_grade, quality_detail, first_seen_at,"
    " data_source) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)"
)

TOPIC_SQL = (
    "INSERT OR REPLACE INTO topics(topic_id, title, url, origin, state, score,"
    " first_seen_at, last_seen_at, last_valid_update_at, valid_new_answers,"
    " known_answers, read_answers_count, high_quality_count, read_coverage,"
    " avg_quality, external_heat, muted, manually_restored, last_reason)"
    " VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)"
)

EVENT_SQL = (
    "INSERT OR REPLACE INTO external_events(event_id, title, category,"
    " source_name, source_url, published_at, discovered_at, importance,"
    " simhash, corroborations, zhihu_covered, linked_topic, best_quality,"
    " injected, decision, data_source) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)"
)


def load_demo_data():
    return json.loads(DATA_FILE.read_text(encoding="utf-8"))


def clear(db):
    db.execute("DELETE FROM answers_seen WHERE data_source='fixture'")
    db.execute("DELETE FROM external_events WHERE data_source='fixture'")
    db.execute("DELETE FROM read_answers WHERE source='fixture'")
    db.execute("DELETE FROM topics WHERE topic_id LIKE 'fixture-%'")

def make_answer(question, item, idx, ts):
    qid = question["topic_id"]
    created = ts - (3 + idx * 11) * 3600
    url = "https://www.zhihu.com/question/%s/answer/%s" % (qid, item["answer_id"])
    return Answer(
        answer_id=item["answer_id"],
        question_id=qid,
        title=question["title"],
        excerpt=item["text"],
        url=url,
        author=item["author"],
        authority=item["authority"],
        votes=item["votes"],
        comments=item["comments"],
        created_at=created,
        edited_at=created + (600 if idx == 0 else 0),
        data_source="fixture",
    )


def answer_row(answer, question, scored, ts):
    return (
        answer.answer_id,
        answer.question_id,
        answer.question_id,
        answer.author,
        question["title"],
        answer.url,
        answer.excerpt[:300],
        answer.votes,
        answer.comments,
        answer.created_at,
        answer.edited_at,
        answer.authority,
        round(scored.score, 4),
        scored.grade,
        json.dumps(scored.as_dict(), ensure_ascii=False),
        ts,
        "fixture",
    )


def topic_row(question, rows, best, settings, ts):
    qid = question["topic_id"]
    reason = json.dumps(
        {"reasons": question.get("reasons", []), "components": {}},
        ensure_ascii=False,
    )
    high = 0
    for row in rows:
        if row[12] >= settings.valid_answer_quality_gate:
            high += 1
    return (
        qid,
        question["title"],
        "https://www.zhihu.com/question/%s" % qid,
        question.get("origin", "hot_list"),
        question.get("state", "NEW"),
        round(best, 4),
        ts,
        ts,
        ts,
        len(rows),
        len(rows),
        question.get("read_answers_count", 0),
        high,
        question.get("read_coverage", 0.0),
        round(best, 4),
        question.get("external_heat", 0.0),
        0,
        0,
        reason,
    )


def seed_question(db, settings, question, ts):
    corpus = []
    rows = []
    best = 0.0
    for idx, item in enumerate(question["answers"]):
        answer = make_answer(question, item, idx, ts)
        scored = score_answer(
            answer, settings=settings, now_ts=ts, read_corpus=corpus
        )
        corpus.append(answer.excerpt)
        best = max(best, scored.score)
        rows.append(answer_row(answer, question, scored, ts))
    db.executemany(ANSWER_SQL, rows)
    db.execute(TOPIC_SQL, topic_row(question, rows, best, settings, ts))
    return len(rows)


def seed_events(db, blob, ts):
    rows = []
    for event in blob["external_events"]:
        rows.append(
            (
                event["event_id"],
                event["title"],
                event["category"],
                event["source_name"],
                event["source_url"],
                ts - event["age_hours"] * 3600,
                ts,
                event["importance"],
                "0",
                event["corroborations"],
                event["zhihu_covered"],
                event["linked_topic"],
                event["best_quality"],
                event["injected"],
                event["decision"],
                "fixture",
            )
        )
    db.executemany(EVENT_SQL, rows)
    return len(rows)


def seed_reads(memory, blob):
    by_id = {q["topic_id"]: q for q in blob["questions"]}
    pairs = [
        ("fixture-q-cost", "fixture-a-cost-1"),
        ("fixture-q-radar", "fixture-a-radar-1"),
    ]
    written = 0
    for qid, aid in pairs:
        question = by_id[qid]
        item = next(a for a in question["answers"] if a["answer_id"] == aid)
        url = "https://www.zhihu.com/question/%s/answer/%s" % (qid, aid)
        answer = Answer(
            answer_id=aid,
            question_id=qid,
            title=question["title"],
            excerpt=item["text"],
            url=url,
            author=item["author"],
            data_source="fixture",
        )
        memory.record_read(answer, body=item["text"], source="fixture")
        written += 1
        if qid != "fixture-q-radar":
            continue
        longer = item["text"] + blob["substantive_update_suffix"]
        memory.record_read(answer, body=longer, source="fixture")
        written += 1
    return written


def install_fixtures(db, settings, now_ts=None, with_read_history=True):
    """Idempotent. Returns a summary dict for the CLI to print."""
    blob = load_demo_data()
    ts = now_ts or now()
    clear(db)
    
    answers = 0
    for question in blob["questions"]:
        answers += seed_question(db, settings, question, ts)
    
    events = seed_events(db, blob, ts)
    reads = 0
    if with_read_history:
        memory = ReadMemory(
            db,
            ratio_gate=settings.substantive_change_ratio,
            char_gate=settings.substantive_change_chars,
        )
        reads = seed_reads(memory, blob)
    
    return {
        "data_source": "fixture",
        "topics": len(blob["questions"]),
        "answers": answers,
        "read_records": reads,
        "external_events": events,
    }
