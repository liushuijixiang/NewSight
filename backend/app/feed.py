"""Module E - the NewSight feed.

Combines the read memory (A), topic lifecycle (B), external radar (C) and
answer quality (D) into one ranked list where every row can explain itself.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field

from .config import Settings
from .db import Database, now
from .memory import ReadMemory, summarize
from .quality import Answer, parse_search_item, score_answer
from .radar import CATEGORY_LABEL, Radar
from .topics import REACTIVATED, STALE, EXHAUSTED, STATE_LABEL, TopicStore
from .zhihu_api import ZhihuClient

QUESTION_RE = re.compile(r"/question/(\d+)")
ANSWER_RE = re.compile(r"/answer/(\d+)")

MODES = ["all", "latest", "external", "new_answers", "topic_updates",
         "high_quality", "read", "filtered"]
SORTS = ["rank", "freshness", "information_gain", "quality", "topic"]


@dataclass
class FeedEntry:
    kind: str                  # answer | topic | external
    id: str
    title: str
    url: str
    source: str                # "知乎热榜" | "知乎站内搜索" | "Hacker News" ...
    data_source: str           # live | cache | fixture
    published_at: int
    topic_id: str | None = None
    topic_title: str | None = None
    topic_state: str | None = None
    topic_score: float = 0.0
    author: str = ""
    excerpt: str = ""
    votes: int = 0
    comments: int = 0
    quality: float | None = None
    quality_grade: str | None = None
    quality_detail: dict | None = None
    read: bool = False
    read_state: str | None = None
    change_kind: str | None = None
    change_reason: str | None = None
    tags: list = field(default_factory=list)
    reasons: list = field(default_factory=list)
    rank: float = 0.0
    rank_components: dict = field(default_factory=dict)

    def as_dict(self) -> dict:
        return {
            "kind": self.kind, "id": self.id, "title": self.title, "url": self.url,
            "source": self.source, "data_source": self.data_source,
            "published_at": self.published_at, "published_at_iso": _iso(self.published_at),
            "topic_id": self.topic_id, "topic_title": self.topic_title,
            "topic_state": self.topic_state,
            "topic_state_label": STATE_LABEL.get(self.topic_state or "", self.topic_state),
            "topic_score": self.topic_score, "author": self.author,
            "excerpt": self.excerpt, "votes": self.votes, "comments": self.comments,
            "quality": self.quality, "quality_grade": self.quality_grade,
            "quality_detail": self.quality_detail, "read": self.read,
            "read_state": self.read_state, "change_kind": self.change_kind,
            "change_reason": self.change_reason, "tags": self.tags,
            "reasons": self.reasons, "rank": self.rank,
            "rank_components": self.rank_components,
        }


def _iso(ts: int | None) -> str | None:
    if not ts:
        return None
    import datetime as dt
    return dt.datetime.fromtimestamp(int(ts)).strftime("%Y-%m-%d %H:%M")


class FeedService:
    def __init__(self, db: Database, settings: Settings, client: ZhihuClient,
                 memory: ReadMemory, topics: TopicStore, radar: Radar):
        self.db = db
        self.s = settings
        self.client = client
        self.memory = memory
        self.topics = topics
        self.radar = radar
        # P2 profile: optional re-ranking signal, loaded per build() call.
        self._profile = None

    # ------------------------------------------------------------- ingestion
    def refresh_hot_list(self, limit: int = 30, search_top: int = 0,
                         force: bool = False) -> dict:
        """Pull the official hot list into topics (and optionally seed answers)."""
        res = self.client.hot_list(limit, force=force)
        if not res.ok:
            return {"ok": False, "source": res.source, "error": res.error,
                    "provenance": res.provenance()}
        created, updated = 0, 0
        seeded: list[dict] = []
        for idx, item in enumerate(res.items()):
            url = item.get("Url", "")
            m = QUESTION_RE.search(url)
            qid = m.group(1) if m else None
            if not qid:
                continue
            exists = self.db.query_one("SELECT 1 FROM topics WHERE topic_id=?", (qid,))
            topic = self.topics.upsert(
                topic_id=qid, title=item.get("Title", ""), url=url, origin="hot_list",
                valid_new_answers=0)
            created += 0 if exists else 1
            updated += 1 if exists else 0
            if idx < search_top:
                seeded.append(self.ingest_question(qid, item.get("Title", ""),
                                                    count=10, source=res.source))
        return {"ok": True, "source": res.source, "age_seconds": res.age_seconds,
                "total": len(res.items()), "topics_created": created,
                "topics_seen": updated, "seeded": seeded,
                "provenance": res.provenance()}

    def ingest_question(self, question_id: str, title: str = "", count: int = 10,
                        source: str | None = None, query: str | None = None) -> dict:
        """Fetch answers for a question through official站内搜索 and store them."""
        q = query or title
        if not q:
            row = self.db.query_one("SELECT title FROM topics WHERE topic_id=?", (question_id,))
            q = (row or {}).get("title") or ""
        res = self.client.zhihu_search(q, count=count)
        answers = [parse_search_item(i, res.source) for i in res.items()]
        answers = [a for a in answers if not question_id or a.question_id in ("", question_id)]
        corpus = self.memory.corpus_for(question_id)
        stored, fresh, high = 0, 0, 0
        best_q = 0.0
        quality_hit = False
        for a in answers:
            if not a.question_id:
                a.question_id = question_id
            qs = score_answer(a, settings=self.s, now_ts=now(), read_corpus=corpus)
            existed = self.db.query_one("SELECT 1 FROM answers_seen WHERE answer_id=?",
                                        (a.answer_id,))
            if not existed and qs.score >= self.s.reactivation_quality:
                quality_hit = True
            self.db.execute(
                """INSERT INTO answers_seen(answer_id, question_id, topic_id, author, title,
                     url, excerpt, vote_count, comment_count, created_at, edited_at,
                     authority, quality, quality_grade, quality_detail, first_seen_at,
                     data_source)
                   VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                   ON CONFLICT(answer_id) DO UPDATE SET vote_count=excluded.vote_count,
                     comment_count=excluded.comment_count, edited_at=excluded.edited_at,
                     quality=excluded.quality, quality_grade=excluded.quality_grade,
                     quality_detail=excluded.quality_detail, excerpt=excluded.excerpt""",
                (a.answer_id, a.question_id or question_id, question_id, a.author, a.title,
                 a.url, summarize(a.excerpt, 300), a.votes, a.comments, a.created_at,
                 a.edited_at, a.authority, qs.score, qs.grade,
                 json.dumps(qs.as_dict(), ensure_ascii=False), now(), a.data_source))
            stored += 1
            fresh += 0 if existed else 1
            if qs.score >= self.s.valid_answer_quality_gate:
                high += 1
            best_q = max(best_q, qs.score)

        topic = self.topics.upsert(
            topic_id=question_id, title=title or (answers[0].title if answers else ""),
            url=f"https://www.zhihu.com/question/{question_id}", origin="hot_list",
            valid_new_answers=fresh, avg_quality=best_q, high_quality_count=high,
            read_coverage=self.memory.coverage(question_id, len(answers)),
            known_answers=len(answers), new_quality_answer=quality_hit)
        return {"question_id": question_id, "search_source": res.source,
                "answers": stored, "new_answers": fresh, "high_quality": high,
                "best_quality": round(best_q, 3), "topic_state": topic.get("state"),
                "provenance": res.provenance()}

    # ------------------------------------------------------------------ feed
    def build(self, *, mode: str = "all", sort: str = "rank", limit: int = 80,
              include_read: bool = False, include_external: bool = True) -> dict:
        now_ts = now()
        # Load the (optional) interest profile once per build; it only nudges rank.
        try:
            from .p2 import build_profile
            prof = build_profile(self.db, top_n=18)
            self._profile = prof if prof.get("interests") else None
        except Exception:
            self._profile = None
        topics = {t["topic_id"]: t for t in self.topics.list(300)}
        answers = self.db.query(
            "SELECT * FROM answers_seen ORDER BY COALESCE(edited_at, created_at, 0) DESC "
            "LIMIT 400")
        entries: list[FeedEntry] = []

        for a in answers:
            tid = a["topic_id"] or a["question_id"]
            topic = topics.get(tid, {})
            row = self.memory.get(a["answer_id"])
            detail = json.loads(a["quality_detail"]) if a["quality_detail"] else {}
            e = FeedEntry(
                kind="answer", id=a["answer_id"], title=a["title"] or topic.get("title", ""),
                url=a["url"], source="知乎站内搜索", data_source=a["data_source"],
                published_at=a["created_at"] or 0, topic_id=tid,
                topic_title=topic.get("title"), topic_state=topic.get("state"),
                topic_score=float(topic.get("score") or 0), author=a["author"] or "",
                excerpt=a["excerpt"] or "", votes=int(a["vote_count"] or 0),
                comments=int(a["comment_count"] or 0), quality=a["quality"],
                quality_grade=a["quality_grade"], quality_detail=detail,
                read=row is not None,
                read_state=row["update_state"] if row else None,
                change_kind=row["last_change_kind"] if row else None,
                change_reason=row["last_change_reason"] if row else None)
            if row is None:
                e.tags.append("new")
                e.reasons.append("你尚未读过这条回答")
            elif row["last_change_kind"] == "substantive":
                e.tags.append("updated")
                e.reasons.append(f"已读内容出现实质更新：{row['last_change_reason']}")
            else:
                e.tags.append("read")
                e.reasons.append("已读且无实质更新，默认折叠")
            if e.quality is not None and e.quality >= 0.58:
                e.tags.append("high_quality")
                e.reasons.append(f"质量 {e.quality:.2f}（{e.quality_grade} 级），"
                                 "评价只使用正文证据与作者可信度，未使用点赞数")
            if e.topic_state in (STALE, EXHAUSTED):
                e.reasons.append(f"话题状态 {STATE_LABEL[e.topic_state]}，靠回答本身的质量入选")
            if e.topic_state == REACTIVATED:
                e.tags.append("reactivated")
                e.reasons.append("话题因新事件/新高质量回答被重新激活")
            e.rank, e.rank_components = self._rank(e, now_ts)
            entries.append(e)

        if include_external:
            for ev in self.radar.recent_events(40):
                if ev["decision_kind"] != "inject":
                    continue
                e = FeedEntry(
                    kind="external", id=ev["event_id"], title=ev["title"],
                    url=ev["source_url"], source=ev["source_name"],
                    data_source=ev["data_source"], published_at=ev["published_at"] or 0,
                    topic_id=ev["linked_topic"], topic_title=ev["linked_topic"],
                    topic_state=(topics.get(ev["linked_topic"] or "") or {}).get("state"),
                    excerpt=ev["decision_reason"],
                    quality=ev["best_quality"], quality_grade=None,
                    tags=["external"] + ([] if ev["zhihu_covered"] else ["uncovered"]),
                    reasons=[f"外部热点（{ev['category_label']}）重要度 {ev['importance']:.2f}",
                             "知乎官方热榜尚未收录" if not ev["zhihu_covered"]
                             else "知乎热榜也已收录",
                             f"站内已有高质量回答 {ev['best_quality']:.2f}" if ev["best_quality"] else ""])
                e.reasons = [r for r in e.reasons if r]
                e.rank, e.rank_components = self._rank(e, now_ts)
                entries.append(e)

        # Read items leave the main feed (they stay under 已读与更新). An answer
        # whose body changed substantively still resurfaces, since it is no longer
        # "already seen". Pass include_read=true (the 全部候选 view) to see them.
        if not include_read:
            entries = [e for e in entries if not (e.read and e.change_kind != "substantive")]
        if mode == "external":
            entries = [e for e in entries if "external" in e.tags]
        elif mode == "new_answers":
            entries = [e for e in entries if e.tags and "new" in e.tags]
        elif mode == "high_quality":
            entries = [e for e in entries if "high_quality" in e.tags]
        elif mode == "topic_updates":
            entries = [e for e in entries if "updated" in e.tags or "reactivated" in e.tags]
        elif mode == "read":
            entries = [e for e in entries if e.read]
        elif mode == "filtered":
            entries = [e for e in entries if e.read and e.change_kind != "substantive"]

        entries.sort(key=lambda e: self._sort_key(e, sort), reverse=True)
        return {"mode": mode, "sort": sort, "total": len(entries),
                "generated_at": now_ts,
                "items": [e.as_dict() for e in entries[:limit]]}

    def _rank(self, e: FeedEntry, now_ts: int) -> tuple[float, dict]:
        age_h = max(0.0, (now_ts - (e.published_at or now_ts)) / 3600.0)
        fresh = 0.5 ** (age_h / 48.0)
        qual = e.quality or 0.55
        import math
        topic_term = max(0.0, float(e.topic_score or 0))
        novelty = 1.0 if "new" in e.tags else (0.85 if "updated" in e.tags else 0.25)
        radar = 0.12 if "external" in e.tags else 0.0
        # P2 profile bonus: a *sorting* nudge only. It never feeds back into the
        # quality score, so ranking can reflect interest without judging content.
        boost = 0.0
        if self._profile and self._profile.get("interests"):
            from .p2 import profile_boost
            boost = profile_boost(self._profile, (e.title or "") + " " + (e.excerpt or ""))
        comps = {"freshness": round(fresh, 4), "quality": round(qual, 4),
                 "topic": round(topic_term, 4), "novelty": novelty,
                 "external_bonus": radar, "interest_boost": boost}
        rank = (0.34 * qual + 0.28 * fresh + 0.22 * topic_term
                + 0.10 * novelty + radar + boost)
        return round(rank, 4), comps

    @staticmethod
    def _sort_key(e: FeedEntry, sort: str):
        if sort == "freshness":
            return e.published_at
        if sort == "information_gain":
            return (e.quality_detail or {}).get("features", {}).get("information_gain", 0)
        if sort == "quality":
            return e.quality or 0
        if sort == "topic":
            return (e.topic_score, e.rank)
        return e.rank

    # ---------------------------------------------------------------- digest
    def digest(self) -> dict:
        stats = self.memory.stats()
        topic_rows = self.topics.list(500)
        states: dict[str, int] = {}
        for t in topic_rows:
            states[t["state"]] = states.get(t["state"], 0) + 1
        events = self.radar.recent_events(200)
        counts = {"latest": len(topic_rows),
                  "external": sum(1 for e in events if e["decision_kind"] == "inject"),
                  "all": len(self.db.query("SELECT 1 FROM answers_seen"))}
        for mode in ("new_answers", "high_quality", "topic_updates"):
            counts[mode] = self.build(mode=mode, limit=500)["total"]
        return {
            "counts": counts,
            "read": stats,
            "topics": {"total": len(topic_rows), "by_state": states},
            "radar": {
                "events": len(events),
                "injected": sum(1 for e in events if e["decision_kind"] == "inject"),
                "rejected_low_quality": sum(1 for e in events
                                            if e["decision_kind"] == "reject"),
                "uncovered": sum(1 for e in events if not e["zhihu_covered"]),
            },
            "api": self.client.status(),
        }
