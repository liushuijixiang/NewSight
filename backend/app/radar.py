"""Module C - External Radar.

Pipeline (all steps are recorded so the UI can explain every decision):

  fetch external feeds -> cluster/dedupe -> score importance
  -> check whether the official Zhihu hot list already covers it
  -> search Zhihu for existing answers -> evaluate their quality
  -> decide: inject / hold / reject  (with a written reason)

Data sources are public, unauthenticated feeds:
  * Hacker News (Firebase API + Algolia search)  - tech / AI / startups
  * arXiv Atom API                              - research
Feeds that cannot be reached at runtime are reported as unreachable rather than
silently replaced by synthetic data.
"""
from __future__ import annotations

import hashlib
import html
import re
import time
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from difflib import SequenceMatcher

import requests

from .config import RADAR_CATEGORIES, Settings
from .db import Database, now
from .fingerprint import _shingles, _simhash, hamming, normalize_text
from .quality import Answer, QualityScore, parse_search_item, score_answer
from .zhihu_api import ZhihuClient

CATEGORY_LABEL = {k: label for k, label, _, _ in RADAR_CATEGORIES}
CATEGORY_PRIOR = {k: prior for k, _, _, prior in RADAR_CATEGORIES}

HN_TOP = "https://hacker-news.firebaseio.com/v0/topstories.json"
HN_ITEM = "https://hacker-news.firebaseio.com/v0/item/{id}.json"
ARXIV = "http://export.arxiv.org/api/query"

QUERY_STOPWORDS = ["如何", "为什么", "怎么", "什么", "哪些", "是否", "可以", "应该",
                   "评价", "看待", "一个", "the", "a", "of", "for", "and", "to", "in"]

# keywords that route an external item into our priority categories
CATEGORY_RULES = [
    ("tech_ai", ["ai", "llm", "gpt", "model", "chip", "nvidia", "openai", "anthropic",
                 "gemini", "deepseek", "cuda", "gpu", "大模型", "芯片", "算法", "开源"]),
    ("research", ["arxiv", "paper", "study", "research", "论文", "研究", "实验"]),
    ("economy", ["earnings", "funding", "ipo", "revenue", "market", "acquire", "财报",
                 "融资", "上市", "营收"]),
    ("world", ["war", "sanction", "election", "tariff", "treaty", "国际", "制裁", "关税"]),
    ("society", ["policy", "law", "court", "city", "safety", "政策", "法规", "社会"]),
]


@dataclass
class ExternalItem:
    event_id: str
    title: str
    category: str
    source_name: str
    source_url: str
    published_at: int
    discovered_at: int
    importance: float = 0.0
    points: int = 0
    comments: int = 0
    corroborations: int = 1
    summary: str = ""
    simhash: int = 0
    data_source: str = "live"
    meta: dict = field(default_factory=dict)

    def as_row(self) -> dict:
        return {
            "event_id": self.event_id, "title": self.title, "category": self.category,
            "source_name": self.source_name, "source_url": self.source_url,
            "published_at": self.published_at, "discovered_at": self.discovered_at,
            "importance": self.importance, "simhash": str(self.simhash),
            "corroborations": self.corroborations, "data_source": self.data_source,
        }


def _clean(text: str) -> str:
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", text or ""))).strip()


def classify(title: str, source: str = "") -> str:
    low = (title + " " + source).lower()
    for cat, words in CATEGORY_RULES:
        if any(w in low for w in words):
            return cat
    return "breaking_news" if source == "hackernews" else "tech_ai"


def keyword_from_title(title: str, limit: int = 6) -> str:
    """Turn an English/Chinese headline into a Zhihu-friendly search phrase."""
    t = _clean(title)
    t = re.sub(r"^(Show HN|Ask HN|Launch HN):\s*", "", t, flags=re.I)
    t = re.sub(r"[\[\]()（）：:，,。!?！？\"“”'’|/]+", " ", t)
    words = [w for w in t.split() if w.lower().strip(".,-") not in QUERY_STOPWORDS]
    if len(words) > limit:
        words = words[:limit]
    return " ".join(words)[:120].strip()


PROPER_RE = re.compile(r"[A-Za-z][A-Za-z0-9\-\.]{2,}|\d{2,}")
CJK_RE = re.compile(r"[\u4e00-\u9fff]{2,}")
# Cheap English function words: they carry no topical signal and would otherwise
# dilute the relevance ratio (a real failure mode observed against live search).
COMMON_EN = {
    "the", "and", "for", "with", "from", "that", "this", "these", "those", "will",
    "would", "could", "should", "have", "has", "had", "was", "were", "are", "is",
    "can", "now", "new", "how", "why", "what", "when", "who", "its", "his", "her",
    "their", "our", "you", "your", "not", "but", "all", "any", "more", "most",
    "than", "then", "into", "over", "under", "about", "after", "before", "being",
    "been", "just", "also", "very", "much", "many", "some", "such", "only", "own",
    "fully", "everyone", "everybody", "anyone", "available", "released", "launch",
    "launches", "launched", "announced", "announces", "using", "use", "used",
    "build", "built", "make", "makes", "made", "get", "gets", "got", "one", "two",
    "first", "last", "next", "best", "better", "big", "small", "large", "top",
}


def relevance_terms(title: str) -> set[str]:
    """Distinctive terms that decide whether a Zhihu hit is really about the event.

    Keeps model names / product names / numbers / CJK phrases; drops function
    words so that a generic hit cannot pass the relevance gate by accident.
    """
    terms: set[str] = set()
    for tok in PROPER_RE.findall(title):
        raw = tok.strip(".-")
        low = raw.lower()
        if len(low) < 3 or low in COMMON_EN or low in QUERY_STOPWORDS:
            continue
        distinctive = (
            any(ch.isdigit() for ch in raw)
            or "-" in raw
            or any(ch.isupper() for ch in raw[1:])   # camel case / acronym inside
            or raw[0].isupper()
        )
        if distinctive:
            terms.add(low)
    for run in CJK_RE.findall(title):
        if len(run) >= 2:
            terms.add(run)
    return terms


def relevance(item_title: str, answer_text: str,
              terms: set[str] | None = None) -> tuple[float, list[str]]:
    """Share of the event's distinctive terms that appear in the Zhihu hit.

    Guards against the search API answering with generic hot-list material.
    """
    terms = terms if terms is not None else relevance_terms(item_title)
    if not terms:
        return 0.5, ["事件标题没有可匹配的专有名词，相关度取中性值"]
    hay = (answer_text or "").lower()
    if not hay.strip():
        return 0.0, ["回答正文为空，无法验证相关性"]
    hit = [t for t in terms if t.lower() in hay]
    score = len(hit) / len(terms)
    note = (f"命中事件关键词 {len(hit)}/{len(terms)}：{', '.join(sorted(hit)[:5])}"
            if hit else f"未命中任何事件关键词（{', '.join(sorted(terms)[:5])}）")
    return round(score, 4), [note]


class Radar:
    def __init__(self, settings: Settings, db: Database, client: ZhihuClient,
                 session: requests.Session | None = None):
        self.s = settings
        self.db = db
        self.client = client
        self.http = session or requests.Session()
        if hasattr(self.http, "headers"):
            self.http.headers.update({"User-Agent": "NewSight/0.1 (hackathon research)"})

    # ------------------------------------------------------------- collectors
    def fetch_hackernews(self, limit: int = 12) -> tuple[list[ExternalItem], str]:
        try:
            ids = self.http.get(HN_TOP, timeout=15).json()[:limit]
        except Exception as exc:
            return [], f"Hacker News 不可达：{type(exc).__name__}"
        items: list[ExternalItem] = []
        for i in ids:
            try:
                it = self.http.get(HN_ITEM.format(id=i), timeout=10).json()
            except Exception:
                continue
            if not it or it.get("type") != "story" or not it.get("title"):
                continue
            title = _clean(it["title"])
            items.append(ExternalItem(
                event_id=f"hn:{i}", title=title, category=classify(title, "hackernews"),
                source_name="Hacker News", source_url=it.get("url") or
                f"https://news.ycombinator.com/item?id={i}",
                published_at=int(it.get("time") or 0), discovered_at=now(),
                points=int(it.get("score") or 0), comments=int(it.get("descendants") or 0),
                simhash=_simhash(_shingles(normalize_text(title).split())),
                meta={"hn_id": i, "discussion": f"https://news.ycombinator.com/item?id={i}"}))
        return items, ""

    def fetch_arxiv(self, limit: int = 6) -> tuple[list[ExternalItem], str]:
        params = {"search_query": "cat:cs.AI OR cat:cs.CL OR cat:cs.LG",
                  "sortBy": "submittedDate", "sortOrder": "descending", "max_results": limit}
        try:
            resp = self.http.get(ARXIV, params=params, timeout=20)
            root = ET.fromstring(resp.text)
        except Exception as exc:
            return [], f"arXiv 不可达：{type(exc).__name__}"
        ns = {"a": "http://www.w3.org/2005/Atom"}
        out = []
        for e in root.findall("a:entry", ns):
            title = _clean(e.findtext("a:title", "", ns))
            link = e.findtext("a:id", "", ns)
            published = e.findtext("a:published", "", ns)
            try:
                ts = int(time.mktime(time.strptime(published[:19], "%Y-%m-%dT%H:%M:%S"))
                         - time.timezone)
            except Exception:
                ts = 0
            out.append(ExternalItem(
                event_id="arxiv:" + hashlib.sha1(link.encode()).hexdigest()[:16],
                title=title, category="research", source_name="arXiv",
                source_url=link, published_at=ts, discovered_at=now(),
                simhash=_simhash(_shingles(normalize_text(title).split())),
                summary=_clean(e.findtext("a:summary", "", ns))[:400]))
        return out, ""

    # --------------------------------------------------------------- scoring
    @staticmethod
    def importance(item: ExternalItem, corroborations: int, official_hit: bool) -> tuple[float, list[str]]:
        """Importance = category prior x engagement x recency x corroboration,
        with a bonus when Zhihu's own hot list has NOT caught it yet."""
        prior = CATEGORY_PRIOR.get(item.category, 0.7)
        engage = 0.0
        if item.points or item.comments:
            engage = min(1.0, (item.points / 300.0) * 0.6 + (item.comments / 150.0) * 0.4)
        elif item.source_name == "arXiv":
            engage = 0.45  # fresh preprints have no engagement signal yet
        age_h = max(0.0, (now() - item.published_at) / 3600.0) if item.published_at else 12.0
        recency = 0.5 ** (age_h / 36.0)
        corrob = min(1.0, 0.5 + 0.25 * (corroborations - 1))
        score = prior * (0.45 * recency + 0.35 * engage + 0.20 * corrob)
        reasons = [f"分类先验 {prior:.2f}（{CATEGORY_LABEL.get(item.category, item.category)}）",
                   f"时效 {recency:.2f}（{age_h:.1f} 小时前）",
                   f"互动 {engage:.2f}（{item.points} 分 / {item.comments} 评论）"]
        if corroborations > 1:
            reasons.append(f"{corroborations} 个来源交叉印证")
        if not official_hit:
            score = min(1.0, score * 1.15)
            reasons.append("知乎官方热榜尚未收录 → 提升 15%（差异化价值）")
        return round(min(1.0, score), 4), reasons

    # ------------------------------------------------------------------ run
    def run(self, *, hn_limit: int = 12, arxiv_limit: int = 6,
            per_event_queries: int = 1, max_events: int = 8) -> dict:
        started = now()
        collected: list[ExternalItem] = []
        errors: list[str] = []
        for fn, kwargs in ((self.fetch_hackernews, {"limit": hn_limit}),
                           (self.fetch_arxiv, {"limit": arxiv_limit})):
            items, err = fn(**kwargs)
            collected.extend(items)
            if err:
                errors.append(err)

        # cross-source clustering (near-duplicate titles collapsed)
        clusters: list[list[ExternalItem]] = []
        for item in collected:
            placed = False
            for cl in clusters:
                if hamming(cl[0].simhash, item.simhash) <= 10 or SequenceMatcher(
                        None, cl[0].title.lower(), item.title.lower()).ratio() > 0.72:
                    cl.append(item)
                    placed = True
                    break
            if not placed:
                clusters.append([item])

        hot_titles, hot_src = self._official_hot_titles()
        scored: list[dict] = []
        for cl in clusters:
            head = cl[0]
            official_hit, matched_topic = self._official_match(head.title, hot_titles)
            imp, why = self.importance(head, len(cl), official_hit)
            scored.append({"item": head, "corroborations": len(cl), "importance": imp,
                           "why": why, "official_hit": official_hit,
                           "official_topic": matched_topic, "cluster": cl})
        scored.sort(key=lambda x: x["importance"], reverse=True)

        injected, held, rejected = [], [], []
        seen_best: dict[str, dict] = {}
        for entry in scored[:max_events]:
            outcome = self._evaluate_event(entry, per_event_queries)
            if outcome["decision"] == "inject" and outcome.get("best_answer"):
                aid = outcome["best_answer"]["answer_id"]
                prior = seen_best.get(aid)
                if prior is not None:
                    # two different external events resolving to the same Zhihu answer
                    # is a false link for all but the strongest event
                    outcome["decision"] = "hold"
                    outcome["reason"] = (
                        f"与更高重要度的外部事件「{prior['event']['title'][:40]}」指向同一条"
                        f"知乎回答（{aid}），为避免同一回答重复占位，本事件不单独注入")
                    seen_best[aid]["merged_events"].append(outcome["event"]["title"])
                    self._persist_decision(outcome, entry)
                    held.append(outcome)
                    continue
                outcome["merged_events"] = []
                seen_best[aid] = outcome
            if outcome["decision"] == "inject":
                injected.append(outcome)
            elif outcome["decision"] == "reject":
                rejected.append(outcome)
            else:
                held.append(outcome)

        return {
            "started_at": started,
            "finished_at": now(),
            "collected": len(collected),
            "clusters": len(clusters),
            "sources": {"hackernews": hn_limit, "arxiv": arxiv_limit},
            "official_hot_list_source": hot_src,
            "errors": errors,
            "injected": injected, "held": held, "rejected": rejected,
        }

    # -------------------------------------------------------------- internals
    def _official_hot_titles(self) -> tuple[list[str], str]:
        res = self.client.hot_list(30)
        return [i.get("Title", "") for i in res.items()], res.source

    @staticmethod
    def _official_match(title: str, hot_titles: list[str]) -> tuple[bool, str | None]:
        norm = normalize_text(title)
        toks = set(_shingles(normalize_text(title).split(), k=2))
        for ht in hot_titles:
            hnorm = normalize_text(ht)
            if not hnorm:
                continue
            if SequenceMatcher(None, norm[:120], hnorm[:120]).ratio() > 0.55:
                return True, ht
            shared = toks & set(_shingles(hnorm.split(), k=2))
            if len(shared) >= 2:
                return True, ht
        return False, None

    def _evaluate_event(self, entry: dict, per_event_queries: int) -> dict:
        item: ExternalItem = entry["item"]
        base_query = keyword_from_title(item.title)
        # P2 cross-language: append Chinese lexicon terms so English headlines can
        # still recall Chinese answers. Never replaces the original query.
        from .i18n import cross_language_query
        query, translated = cross_language_query(item.title, base_query)
        terms = relevance_terms(item.title)
        search = self.client.zhihu_search(query, count=10)
        candidates = [parse_search_item(i, search.source) for i in search.items()]

        # only keep hits that actually talk about this event
        kept, rel_notes = [], []
        for a in candidates:
            r, note = relevance(item.title, f"{a.title} {a.excerpt}", terms)
            if r >= self.s.radar_relevance_gate:
                a.relevance = r
                kept.append(a)
                rel_notes.extend(note)
        answers = kept

        read_corpus = self.db.query(
            "SELECT normalized_body FROM read_answers WHERE normalized_body IS NOT NULL "
            "ORDER BY last_read_at DESC LIMIT 30")
        corpus = [r["normalized_body"] for r in read_corpus]
        scored: list[QualityScore] = [
            score_answer(a, settings=self.s, now_ts=now(), read_corpus=corpus)
            for a in answers]
        best = max(scored, key=lambda q: q.score) if scored else None
        best_answer = None
        if best:
            best_answer = next(a for a in answers if a.answer_id == best.answer_id)

        gate = self.s.radar_injection_gate
        decision, reason = "hold", ""
        if not candidates:
            decision = "reject"
            reason = f"知乎站内搜索“{query}”未找到相关回答（来源 {search.source}）"
        elif not answers:
            decision = "reject"
            reason = (f"站内搜索返回 {len(candidates)} 条，但均与外部事件无关"
                      f"（相关性门槛 {self.s.radar_relevance_gate:.2f}），不强行关联")
        elif best and best.score >= gate:
            decision = "inject"
            reason = (f"站内已存在相关且高质量的回答（{best_answer.author or '匿名'}，质量 "
                      f"{best.score:.2f}/{best.grade}，相关性 {best_answer.relevance or 0:.2f}），"
                      f"外部热度 {entry['importance']:.2f}")
        elif best:
            decision = "reject"
            reason = (f"外部热点存在，但站内最佳相关回答质量仅 {best.score:.2f}"
                      f"（门槛 {gate:.2f}），不强行进入热榜")
        if search.degraded:
            reason += f"；知乎搜索已降级（{search.source}，{search.error or '未知原因'}）"
            if decision == "inject":
                decision = "hold"
                reason += "，无法确认实时覆盖，暂缓注入"
        elif search.source == "cache":
            reason += f"；知乎搜索命中 {search.age_seconds} 秒内的缓存（仍在有效期）"

        topic_id = None
        if best_answer and best_answer.question_id:
            topic_id = best_answer.question_id

        heat = entry["importance"]
        result = {
            "event": item.as_row(), "why": entry["why"], "importance": heat,
            "zhihu_covered": entry["official_hit"],
            "official_topic": entry["official_topic"],
            "query": query, "query_base": base_query, "translated": translated,
            "search_source": search.source,
            "answers_found": len(answers),
            "candidates_found": len(candidates),
            "relevance_notes": rel_notes[:3],
            "best_answer": best_answer.as_dict() if best_answer else None,
            "best_quality": best.as_dict() if best else None,
            "decision": decision, "reason": reason, "topic_id": topic_id,
        }
        self._persist_decision(result, entry)
        return result

    def _persist_decision(self, result: dict, entry: dict) -> None:
        item: ExternalItem = entry["item"]
        best = result.get("best_quality")
        # Persist the linked answer so the UI can open it in-app. Without this the
        # radar would know a good answer exists but have nothing to display.
        best_answer = result.get("best_answer")
        if best_answer and best_answer.get("answer_id") and result.get("topic_id"):
            self._store_linked_answer(best_answer, result["topic_id"], best)
        self.db.execute(
            """INSERT INTO external_events(event_id, title, category, source_name, source_url,
                 published_at, discovered_at, importance, simhash, corroborations,
                 zhihu_covered, linked_topic, best_quality, injected, decision, data_source)
               VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
               ON CONFLICT(event_id) DO UPDATE SET importance=excluded.importance,
                 discovered_at=excluded.discovered_at, zhihu_covered=excluded.zhihu_covered,
                 linked_topic=excluded.linked_topic, best_quality=excluded.best_quality,
                 injected=excluded.injected, decision=excluded.decision""",
            (item.event_id, item.title, item.category, item.source_name, item.source_url,
             item.published_at, item.discovered_at, entry["importance"], str(item.simhash),
             entry["corroborations"], int(entry["official_hit"]), result.get("topic_id"),
             best["score"] if best else None, int(result["decision"] == "inject"),
             f"{result['decision']}|{result['reason']}|{result['query']}", item.data_source))

    def _store_linked_answer(self, best_answer: dict, topic_id: str, best) -> None:
        """Persist the radar-selected answer so it can be read in-app."""
        import json as _json
        from .memory import summarize as _summarize
        aid = best_answer.get("answer_id")
        head = (best_answer.get("title") or "").replace(" - 知乎", "").strip()
        excerpt = best_answer.get("excerpt") or ""
        url = best_answer.get("url") or ""
        detail = _json.dumps(best, ensure_ascii=False) if isinstance(best, dict) else None
        self.db.execute(
            "INSERT INTO answers_seen(answer_id, question_id, topic_id, author, title, "
            "url, excerpt, vote_count, comment_count, created_at, quality, quality_grade, "
            "quality_detail, first_seen_at, data_source) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?) "
            "ON CONFLICT(answer_id) DO UPDATE SET quality=excluded.quality, "
            "quality_grade=excluded.quality_grade, quality_detail=excluded.quality_detail",
            (
                aid, topic_id, topic_id, best_answer.get("author") or "", head, url,
                _summarize(excerpt, 300), int(best_answer.get("votes") or 0),
                int(best_answer.get("comments") or 0),
                int(best_answer.get("created_at") or 0),
                (best or {}).get("score") if isinstance(best, dict) else None,
                (best or {}).get("grade") if isinstance(best, dict) else None,
                detail, now(), best_answer.get("data_source") or "live",
            ),
        )
        existing = self.db.query_one(
            "SELECT 1 FROM topics WHERE topic_id=?", (topic_id,))
        if existing is None:
            self.db.execute(
                "INSERT INTO topics(topic_id, title, url, origin, state, score, "
                "first_seen_at, last_seen_at, valid_new_answers, known_answers, "
                "read_coverage, avg_quality) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                (topic_id, head, url, "radar", "REACTIVATED",
                 float((best or {}).get("score") or 0), now(), now(), 1, 1, 0.0,
                 float((best or {}).get("score") or 0)),
            )

    # ------------------------------------------------------------------- read
    def recent_events(self, limit: int = 30) -> list[dict]:
        rows = self.db.query(
            "SELECT * FROM external_events ORDER BY importance DESC, discovered_at DESC LIMIT ?",
            (limit,))
        for r in rows:
            decision = (r["decision"] or "hold|").split("|")
            r["decision_kind"] = decision[0]
            r["decision_reason"] = decision[1] if len(decision) > 1 else ""
            r["query"] = decision[2] if len(decision) > 2 else ""
            r["category_label"] = CATEGORY_LABEL.get(r["category"], r["category"])
        return rows
