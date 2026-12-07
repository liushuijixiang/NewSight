"""Scene 4-5: topic lifecycle - decay, exhaustion, reactivation."""
from __future__ import annotations

import time

from backend.app.config import Settings
from backend.app.db import Database
from backend.app.topics import (
    ACTIVE,
    EXHAUSTED,
    NEW,
    REACTIVATED,
    STALE,
    TopicInputs,
    TopicStore,
    evaluate_topic,
    topic_score,
)

H = 3600


def _inp(**kw) -> TopicInputs:
    base = dict(topic_id="q1", title="某话题", origin="hot_list",
                first_seen_at=1000, last_valid_update_at=1000, valid_new_answers=0)
    base.update(kw)
    return TopicInputs(**base)


def test_scene4_topic_without_new_content_leaves_the_feed(settings: Settings):
    now_ts = 1000 + 200 * H
    fresh = evaluate_topic(_inp(previous_state=ACTIVE, last_valid_update_at=now_ts - 2 * H,
                                valid_new_answers=2, avg_quality=0.8), settings, now_ts)
    stale = evaluate_topic(_inp(previous_state=ACTIVE, last_valid_update_at=now_ts - 200 * H,
                                valid_new_answers=2, avg_quality=0.8), settings, now_ts)
    assert fresh.state == ACTIVE
    assert stale.state == STALE
    assert stale.score < fresh.score
    assert any("小时" in r for r in stale.reasons)


def test_scene4_score_is_not_pure_time_decay(settings: Settings):
    """A stale-by-clock topic with genuinely new quality answers must beat one without."""
    now_ts = 5000 * H
    productive = _inp(previous_state=ACTIVE, last_valid_update_at=now_ts - 1 * H,
                      valid_new_answers=8, avg_quality=0.9)
    quiet = _inp(previous_state=ACTIVE, last_valid_update_at=now_ts - 1 * H,
                 valid_new_answers=0, avg_quality=0.4)
    assert evaluate_topic(productive, settings, now_ts).score > \
           evaluate_topic(quiet, settings, now_ts).score


def test_scene4_read_coverage_lowers_ranking(settings: Settings):
    now_ts = 9000
    low_cov = topic_score(_inp(last_valid_update_at=now_ts, valid_new_answers=3,
                               avg_quality=0.8, read_coverage=0.1), now_ts, settings.topic)
    high_cov = topic_score(_inp(last_valid_update_at=now_ts, valid_new_answers=3,
                                avg_quality=0.8, read_coverage=0.95), now_ts, settings.topic)
    assert low_cov[0] > high_cov[0]
    assert high_cov[1]["read_coverage_penalty"] > low_cov[1]["read_coverage_penalty"]


def test_scene4_fully_read_topic_becomes_exhausted(settings: Settings):
    now_ts = 20000
    v = evaluate_topic(_inp(previous_state=ACTIVE, last_valid_update_at=now_ts - H,
                            read_coverage=0.85, avg_quality=0.8,
                            valid_new_answers=1), settings, now_ts)
    assert v.state == EXHAUSTED
    assert any("已读覆盖" in r for r in v.reasons)


def test_scene4_exhausted_topic_never_ranks_above_active(settings: Settings):
    now_ts = 30000
    active = evaluate_topic(_inp(previous_state=ACTIVE, last_valid_update_at=now_ts - H,
                                 valid_new_answers=2, avg_quality=0.75,
                                 read_coverage=0.2), settings, now_ts)
    done = evaluate_topic(_inp(previous_state=ACTIVE, last_valid_update_at=now_ts - H,
                               valid_new_answers=2, avg_quality=0.75,
                               read_coverage=0.9), settings, now_ts)
    assert done.score < active.score


# ------------------------------------------------------------------ scene 5
def test_scene5_stale_topic_reactivates_on_quality_answer(settings: Settings):
    now_ts = 40000
    v = evaluate_topic(_inp(previous_state=STALE, last_valid_update_at=now_ts - H,
                            new_quality_answer=True, avg_quality=0.78,
                            valid_new_answers=1), settings, now_ts)
    assert v.state == REACTIVATED
    assert any("高质量回答" in r for r in v.reasons)


def test_scene5_stale_topic_reactivates_on_external_event(settings: Settings):
    now_ts = 41000
    v = evaluate_topic(_inp(previous_state=STALE, last_valid_update_at=now_ts - H,
                            external_event_new=True, external_heat=0.8), settings, now_ts)
    assert v.state == REACTIVATED
    assert any("外部" in r for r in v.reasons)


def test_scene5_stale_topic_stays_stale_on_low_quality_answer(settings: Settings):
    now_ts = 42000
    v = evaluate_topic(_inp(previous_state=STALE, last_valid_update_at=now_ts - 30 * H,
                            new_quality_answer=True, avg_quality=0.30), settings, now_ts)
    assert v.state == STALE


def test_scene5_exhausted_topic_can_reactivate(settings: Settings):
    now_ts = 43000
    v = evaluate_topic(_inp(previous_state=EXHAUSTED, last_valid_update_at=now_ts - H,
                            read_coverage=0.9, new_quality_answer=True,
                            avg_quality=0.85), settings, now_ts)
    assert v.state == REACTIVATED


# --------------------------------------------------------------- store layer
def test_store_transitions_are_recorded(topics: TopicStore, db: Database):
    topics.upsert(topic_id="q1", title="话题一", valid_new_answers=2, avg_quality=0.8)
    topics.upsert(topic_id="q1", title="话题一", valid_new_answers=0, avg_quality=0.8)
    rows = topics.transitions("q1")
    assert rows, "state transitions must be persisted for the audit trail"
    assert topics.get("q1")["state_label"] in ("新发现", "活跃")


def test_store_manual_restore_is_remembered(topics: TopicStore):
    topics.upsert(topic_id="q1", title="话题一")
    topics.set_flag("q1", muted=True)
    assert topics.get("q1")["muted"] == 1
    restored = topics.set_flag("q1", restored=True, muted=False)
    assert restored["manually_restored"] == 1
    assert restored["muted"] == 0
    kinds = [e["kind"] for e in topics.transitions("q1")]
    assert "read" in kinds


def test_store_lists_by_score(topics: TopicStore):
    for i, q in enumerate([0.2, 0.9, 0.5]):
        topics.upsert(topic_id=f"q{i}", title=f"话题{i}", valid_new_answers=i,
                      avg_quality=q)
    scores = [t["score"] for t in topics.list()]
    assert scores == sorted(scores, reverse=True)
