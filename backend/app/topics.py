"""Module B - Topic lifecycle.

States: NEW -> ACTIVE -> STALE / EXHAUSTED, and STALE|EXHAUSTED -> REACTIVATED
when a *quality* new answer or a major external event lands.

The score is not "time decay only": a topic keeps value while fresh, quality
answers exist, and外部事件还在推进; it is penalised by how much the user has
already consumed.
"""
from __future__ import annotations

import json
import math
from dataclasses import dataclass, field

from .config import Settings, TopicWeights
from .db import Database, now

NEW = "NEW"
ACTIVE = "ACTIVE"
STALE = "STALE"
EXHAUSTED = "EXHAUSTED"
REACTIVATED = "REACTIVATED"
STATE_ORDER = [NEW, ACTIVE, REACTIVATED, STALE, EXHAUSTED]
STATE_LABEL = {
    NEW: "新发现", ACTIVE: "活跃", STALE: "已停滞",
    EXHAUSTED: "已读尽", REACTIVATED: "重新激活",
}


@dataclass
class TopicInputs:
    topic_id: str
    title: str
    origin: str
    first_seen_at: int
    last_valid_update_at: int | None
    valid_new_answers: int = 0
    read_coverage: float = 0.0
    avg_quality: float = 0.0
    high_quality_count: int = 0
    external_heat: float = 0.0
    previous_state: str | None = None
    new_quality_answer: bool = False       # a >= gate answer appeared this cycle
    external_event_new: bool = False       # fresh external event this cycle
    muted: bool = False
    manually_restored: bool = False


@dataclass
class TopicVerdict:
    state: str
    score: float
    reasons: list[str] = field(default_factory=list)
    components: dict = field(default_factory=dict)


def _freshness(last_valid: int | None, ts: int, half_life_h: float) -> float:
    if not last_valid:
        return 0.0
    hours = max(0.0, (ts - last_valid) / 3600.0)
    return 0.5 ** (hours / half_life_h)


def topic_score(inp: TopicInputs, ts: int, w: TopicWeights,
                half_life_h: float = 48.0) -> tuple[float, dict]:
    fresh = _freshness(inp.last_valid_update_at, ts, half_life_h)
    new_term = 1.0 - math.exp(-inp.valid_new_answers / 2.0)
    qual = max(0.0, min(1.0, inp.avg_quality))
    ext = max(0.0, min(1.0, inp.external_heat))
    coverage = max(0.0, min(1.0, inp.read_coverage))
    age_h = max(0.0, (ts - (inp.last_valid_update_at or inp.first_seen_at)) / 3600.0)
    stale_decay = min(1.0, age_h / 168.0)  # saturates after a week

    score = (w.freshness * fresh
             + w.valid_new_answers * new_term
             + w.answer_quality * qual
             + w.external_heat * ext
             - w.read_coverage_penalty * coverage
             - w.stale_penalty * stale_decay)
    components = {
        "freshness": round(fresh, 4),
        "valid_new": round(new_term, 4),
        "quality": round(qual, 4),
        "external_heat": round(ext, 4),
        "read_coverage_penalty": round(w.read_coverage_penalty * coverage, 4),
        "stale_penalty": round(w.stale_penalty * stale_decay, 4),
    }
    return round(max(0.0, min(1.0, score)), 4), components


def evaluate_topic(inp: TopicInputs, settings: Settings, ts: int | None = None) -> TopicVerdict:
    ts = ts or now()
    w = settings.topic
    score, comps = topic_score(inp, ts, w, settings.freshness_half_life_hours * 0.66)
    hours_since = ((ts - inp.last_valid_update_at) / 3600.0
                   if inp.last_valid_update_at else (ts - inp.first_seen_at) / 3600.0)
    reasons: list[str] = []

    prev = inp.previous_state
    revived = False
    if prev in (STALE, EXHAUSTED):
        if inp.new_quality_answer and inp.avg_quality >= settings.reactivation_quality:
            revived = True
            reasons.append(f"出现新的高质量回答（均分 {inp.avg_quality:.2f} ≥ "
                           f"{settings.reactivation_quality:.2f}）")
        if inp.external_event_new and inp.external_heat >= 0.5:
            revived = True
            reasons.append(f"外部出现新事件（热度 {inp.external_heat:.2f}），旧话题被重新激活")

    if revived:
        state = REACTIVATED
    elif inp.read_coverage >= settings.exhausted_coverage and not inp.new_quality_answer:
        state = EXHAUSTED
        reasons.append(f"已读覆盖 {inp.read_coverage:.0%} ≥ {settings.exhausted_coverage:.0%}，"
                       "高质量内容基本读完")
    elif prev in (STALE, EXHAUSTED) and not revived:
        # A decayed topic is sticky: it only leaves that state through REACTIVATED.
        # A low-quality answer must not be able to revive a dead话题.
        state = prev
        reasons.append("已有衰减状态，未出现足以重新激活的高质量内容或外部事件")
    elif hours_since >= settings.stale_after_hours:
        state = STALE
        reasons.append(f"距上次有效更新 {hours_since:.0f} 小时 ≥ "
                       f"{settings.stale_after_hours:.0f} 小时")
    elif prev in (None, ""):
        state = NEW
        reasons.append("本轮首次发现该话题")
    elif prev == NEW and hours_since < 6 and inp.valid_new_answers <= 1:
        state = NEW
        reasons.append("新话题，仍在观察是否持续产生新内容")
    else:
        state = ACTIVE
        reasons.append(f"近 {hours_since:.0f} 小时内仍有有效新内容")

    if inp.valid_new_answers:
        reasons.append(f"本轮新增 {inp.valid_new_answers} 条达到质量门槛的回答")
    if inp.muted:
        reasons.append("用户已手动屏蔽")
    if inp.manually_restored:
        reasons.append("用户手动恢复")

    return TopicVerdict(state, score, reasons, comps)


class TopicStore:
    def __init__(self, db: Database, settings: Settings):
        self.db = db
        self.s = settings

    def upsert(self, *, topic_id: str, title: str, url: str = "", origin: str = "hot_list",
               valid_new_answers: int = 0, avg_quality: float = 0.0,
               high_quality_count: int = 0, external_heat: float = 0.0,
               read_coverage: float = 0.0, known_answers: int = 0,
               new_quality_answer: bool = False, external_event_new: bool = False) -> dict:
        ts = now()
        row = self.db.query_one("SELECT * FROM topics WHERE topic_id=?", (topic_id,))
        if row is None:
            self.db.execute(
                """INSERT INTO topics(topic_id, title, url, origin, state, score,
                     first_seen_at, last_seen_at, last_valid_update_at, valid_new_answers,
                     known_answers, read_answers_count, high_quality_count, read_coverage,
                     avg_quality, external_heat, last_reason)
                   VALUES(?,?,?,?,?,0,?,?,?,?,?,0,?,?,?,?,?)""",
                (topic_id, title, url, origin, NEW, ts, ts,
                 ts if valid_new_answers else None, valid_new_answers, known_answers,
                 high_quality_count, read_coverage, avg_quality, external_heat, None))
            row = self.db.query_one("SELECT * FROM topics WHERE topic_id=?", (topic_id,))

        prev_state = row["state"]
        last_valid = row["last_valid_update_at"]
        if valid_new_answers or new_quality_answer:
            last_valid = ts
        ext_heat = max(float(row["external_heat"] or 0), external_heat)

        inp = TopicInputs(
            topic_id=topic_id, title=title or row["title"], origin=row["origin"],
            first_seen_at=int(row["first_seen_at"]), last_valid_update_at=last_valid,
            valid_new_answers=int(row["valid_new_answers"] or 0) + valid_new_answers,
            read_coverage=read_coverage or float(row["read_coverage"] or 0),
            avg_quality=avg_quality or float(row["avg_quality"] or 0),
            high_quality_count=int(row["high_quality_count"] or 0) + high_quality_count,
            external_heat=ext_heat, previous_state=prev_state,
            new_quality_answer=new_quality_answer, external_event_new=external_event_new,
            muted=bool(row["muted"]), manually_restored=bool(row["manually_restored"]),
        )
        verdict = evaluate_topic(inp, self.s, ts)

        self.db.execute(
            """UPDATE topics SET title=?, url=COALESCE(NULLIF(?,''), url), state=?,
                 score=?, last_seen_at=?, last_valid_update_at=?, valid_new_answers=?,
                 known_answers=?, high_quality_count=?, read_coverage=?, avg_quality=?,
                 external_heat=?, last_reason=? WHERE topic_id=?""",
            (inp.title, url, verdict.state, verdict.score, ts, last_valid,
             inp.valid_new_answers, known_answers or int(row["known_answers"] or 0),
             inp.high_quality_count, inp.read_coverage, inp.avg_quality, ext_heat,
             json.dumps({"reasons": verdict.reasons, "components": verdict.components},
                        ensure_ascii=False), topic_id))

        if verdict.state != prev_state:
            self.db.execute(
                "INSERT INTO topic_events(topic_id, at, from_state, to_state, kind, detail)"
                " VALUES(?,?,?,?,?,?)",
                (topic_id, ts, prev_state, verdict.state, "transition",
                 "；".join(verdict.reasons)))
        return self.get(topic_id) or {}

    def get(self, topic_id: str) -> dict | None:
        row = self.db.query_one("SELECT * FROM topics WHERE topic_id=?", (topic_id,))
        if row:
            row["state_label"] = STATE_LABEL.get(row["state"], row["state"])
            try:
                blob = json.loads(row["last_reason"] or "{}")
            except json.JSONDecodeError:
                blob = {}
            row["reasons"] = blob.get("reasons", [])
            row["components"] = blob.get("components", {})
        return row

    def list(self, limit: int = 100) -> list[dict]:
        rows = self.db.query(
            "SELECT * FROM topics ORDER BY score DESC, last_seen_at DESC LIMIT ?", (limit,))
        for r in rows:
            r["state_label"] = STATE_LABEL.get(r["state"], r["state"])
            try:
                blob = json.loads(r["last_reason"] or "{}")
            except json.JSONDecodeError:
                blob = {}
            r["reasons"] = blob.get("reasons", [])
            r["components"] = blob.get("components", {})
        return rows

    def set_flag(self, topic_id: str, *, muted: bool | None = None,
                 restored: bool | None = None) -> dict | None:
        if muted is not None:
            self.db.execute("UPDATE topics SET muted=? WHERE topic_id=?", (int(muted), topic_id))
        if restored is not None:
            self.db.execute("UPDATE topics SET manually_restored=? WHERE topic_id=?",
                            (int(restored), topic_id))
            if restored:
                self.db.execute(
                    "INSERT INTO topic_events(topic_id, at, from_state, to_state, kind, detail)"
                    " VALUES(?,?,?,?,?,?)",
                    (topic_id, now(), None, None, "read", "用户手动恢复该话题"))
        return self.get(topic_id)

    def record_external_event(self, topic_id: str, heat: float, title: str) -> None:
        self.db.execute(
            "INSERT INTO topic_events(topic_id, at, from_state, to_state, kind, detail)"
            " VALUES(?,?,?,?,?,?)",
            (topic_id, now(), None, None, "external_event",
             json.dumps({"heat": heat, "title": title}, ensure_ascii=False)))
        self.db.execute(
            "UPDATE topics SET external_heat=MAX(external_heat, ?) WHERE topic_id=?",
            (heat, topic_id))

    def transitions(self, topic_id: str | None = None, limit: int = 50) -> list[dict]:
        if topic_id:
            return self.db.query(
                "SELECT * FROM topic_events WHERE topic_id=? ORDER BY id DESC LIMIT ?",
                (topic_id, limit))
        return self.db.query("SELECT * FROM topic_events ORDER BY id DESC LIMIT ?", (limit,))
