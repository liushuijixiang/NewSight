"""Answer quality evaluation, deliberately independent of upvote count.

Q = wF*Freshness + wI*InformationGain + wE*Evidence + wA*AuthorReliability
    + wC*DiscussionQuality

Design constraints taken from the product brief:
  * upvotes are NOT an input to Q (we only *report* them);
  * "new" alone must not earn a high score - freshness is one capped term;
  * agreement/disagreement with the opinion is never modelled;
  * every score ships with a human-readable explanation.
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass, field, asdict

from .config import QualityWeights, Settings
from .fingerprint import _shingles, _tokens, normalize_text, strip_markup

CITATION_MARKERS = [
    "来源", "据报道", "根据", "数据显示", "论文", "研究表明", "报告显示", "引用",
    "原文", "官方", "财报", "公告", "doi", "arxiv", "github", "白皮书", "实测",
    "文献", "统计", "参考",
]
HEDGE_MARKERS = ["我觉得", "随便说", "不想写", "懒得", "纯属猜测", "没空"]
AUTHORITY_MAP = {"1": 1.00, "2": 0.78, "3": 0.55, "4": 0.34}
BADGE_BONUS = {"优秀答主": 0.18, "新知答主": 0.12, "盐选": 0.10, "专业": 0.14,
               "认证": 0.12, "编辑推荐": 0.08}
GRADES = ((0.72, "A"), (0.58, "B"), (0.42, "C"), (0.0, "D"))
URL_RE = re.compile(r"https?://", re.I)
NUM_RE = re.compile(r"\d+(?:[.,]\d+)*\s*(?:%|万|亿|倍|元|美元|人|年|月|日|小时|km|kg|GB|TB)?")


@dataclass
class Answer:
    answer_id: str
    question_id: str
    title: str
    excerpt: str
    url: str
    author: str = ""
    authority: str = ""
    badge: str = ""
    votes: int = 0
    comments: int = 0
    created_at: int = 0
    edited_at: int = 0
    content_type: str = "Answer"
    data_source: str = "live"
    relevance: float | None = None

    def as_dict(self) -> dict:
        return asdict(self)


QUESTION_RE = re.compile(r"/question/(\d+)")
ANSWER_RE = re.compile(r"/answer/(\d+)")
# Zhihu articles (专栏) live at zhuanlan.zhihu.com/p/<id> and have no question id.
ARTICLE_RE = re.compile(r"zhuanlan\.zhihu\.com/p/(\d+)")


def parse_search_item(item: dict, data_source: str = "live") -> Answer:
    """Map one ``zhihu_search`` item onto our internal Answer record.

    Field names mirror the live API response (Title/ContentID/ContentText/...).

    Note: results mix Answers (``/question/<qid>/answer/<aid>``) with Zhihu
    Articles (``zhuanlan.zhihu.com/p/<id>``). Articles carry no question id, so
    we fall back to a stable ``article:<id>`` topic key. Without this the radar
    could score an article but never link it back to anything openable.
    """
    url = item.get("Url", "") or ""
    aid = str(item.get("ContentID") or "")
    match = QUESTION_RE.search(url)
    qid = match.group(1) if match else ""
    if not aid:
        m = ANSWER_RE.search(url) or ARTICLE_RE.search(url)
        aid = m.group(1) if m else url
    if not qid:
        qid = ("article:" + aid) if aid else ""
    return Answer(
        answer_id=aid,
        question_id=qid,
        title=(item.get("Title") or "").replace(" - 知乎", "").strip(),
        excerpt=strip_markup(item.get("ContentText") or ""),
        url=url,
        author=item.get("AuthorName") or "",
        authority=str(item.get("AuthorityLevel") or ""),
        badge=item.get("AuthorBadgeText") or "",
        votes=int(item.get("VoteUpCount") or 0),
        comments=int(item.get("CommentCount") or 0),
        created_at=int(item.get("CreateTime") or item.get("EditTime") or 0),
        edited_at=int(item.get("EditTime") or 0),
        content_type=item.get("ContentType") or "Answer",
        data_source=data_source,
    )


@dataclass
class QualityScore:
    answer_id: str
    score: float
    grade: str
    features: dict = field(default_factory=dict)
    weights: dict = field(default_factory=dict)
    explanations: list = field(default_factory=list)
    votes_reported: int = 0

    def as_dict(self) -> dict:
        return asdict(self)


def _clamp(x: float) -> float:
    return max(0.0, min(1.0, x))


def freshness(answer: Answer, now_ts: int, half_life_hours: float) -> tuple[float, str]:
    ts = answer.created_at or answer.edited_at
    if not ts:
        return 0.35, "缺少时间字段，新鲜度取中性值"
    age_h = max(0.0, (now_ts - ts) / 3600.0)
    base = 0.5 ** (age_h / half_life_hours)
    note = f"发布于 {age_h:.1f} 小时前"
    if answer.edited_at and answer.edited_at > answer.created_at:
        edit_age = max(0.0, (now_ts - answer.edited_at) / 3600.0)
        edit_term = 0.6 * (0.5 ** (edit_age / half_life_hours))
        if edit_term > base:
            base = edit_term
            note += f"，{edit_age:.1f} 小时前有更新（更新加成按 0.6 折算）"
    return _clamp(base), note


def information_gain(answer: Answer, read_corpus: list[str]) -> tuple[float, str]:
    """Novelty against what the user has already read + intrinsic specificity.

    Novelty alone is not value: a three-word reply is 100% "new" yet carries no
    information. So novelty is gated by how much content there actually is.
    """
    norm = normalize_text(answer.excerpt)
    toks = _tokens(norm)
    shingles = _shingles(toks)
    novelty, overlap = 1.0, 0.0
    if shingles and read_corpus:
        for prior in read_corpus:
            p = _shingles(_tokens(normalize_text(prior)))
            if not p:
                continue
            inter = len(shingles & p)
            union = len(shingles | p) or 1
            overlap = max(overlap, inter / union)
        novelty = 1.0 - overlap
    numbers = len(NUM_RE.findall(answer.excerpt))
    length_term = min(1.0, len(toks) / 400.0)
    density = min(1.0, numbers / 8.0)
    specificity = 0.6 * length_term + 0.4 * density
    # enough text for novelty to be meaningful at all
    substance = min(1.0, len(toks) / 80.0)
    score = _clamp(0.55 * novelty * substance + 0.30 * specificity + 0.15 * density)
    note = (f"与已读内容重合度 {overlap:.0%}，正文 {len(toks)} 词、{numbers} 处具体数据"
            if read_corpus else
            f"该话题暂无已读记录，视为全新信息；正文 {len(toks)} 词、{numbers} 处具体数据")
    if substance < 1.0:
        note += f"（正文偏短，新颖度仅按 {substance:.0%} 计入）"
    return score, note


def evidence(answer: Answer) -> tuple[float, str]:
    text = answer.excerpt
    urls = len(URL_RE.findall(text))
    markers = sum(1 for m in CITATION_MARKERS if m in text.lower())
    numbers = len(NUM_RE.findall(text))
    hedges = sum(1 for h in HEDGE_MARKERS if h in text)
    score = _clamp(
        0.40 * min(1.0, urls / 2.0)
        + 0.35 * min(1.0, markers / 3.0)
        + 0.25 * min(1.0, numbers / 6.0)
        - 0.15 * min(1.0, hedges / 2.0)
    )
    return score, f"{urls} 个外链、{markers} 个引用标记、{numbers} 处数据" + (
        f"，{hedges} 处明显主观免责表述" if hedges else "")


def author_reliability(answer: Answer) -> tuple[float, str]:
    base = AUTHORITY_MAP.get(answer.authority, 0.40)
    bonus = 0.0
    hit = []
    for key, val in BADGE_BONUS.items():
        if key in (answer.badge or ""):
            bonus += val
            hit.append(key)
    score = _clamp(base + min(0.2, bonus))
    note = f"AuthorityLevel={answer.authority or '未知'}"
    if hit:
        note += f"，徽章：{'/'.join(hit)}"
    return score, note


def discussion_quality(answer: Answer) -> tuple[float, str]:
    """Engagement *shape*, not size: comment-to-vote ratio, log-damped & capped."""
    c, v = answer.comments, answer.votes
    volume = min(1.0, math.log1p(c) / math.log1p(40))
    ratio = c / (v + 10.0)
    balance = min(1.0, ratio / 0.25)
    score = _clamp(0.6 * volume + 0.4 * balance)
    return score, f"{c} 条评论、评论/赞同比 {ratio:.2f}（对数阻尼并设上限，避免等同于热度）"


def score_answer(answer: Answer, *, settings: Settings, now_ts: int,
                 read_corpus: list[str] | None = None,
                 weights: QualityWeights | None = None) -> QualityScore:
    w = (weights or settings.quality).normalized()
    f, nf = freshness(answer, now_ts, settings.freshness_half_life_hours)
    i, ni = information_gain(answer, read_corpus or [])
    e, ne = evidence(answer)
    a, na = author_reliability(answer)
    c, nc = discussion_quality(answer)
    q = (w.freshness * f + w.information_gain * i + w.evidence * e
         + w.author * a + w.discussion * c)
    grade = next(g for thr, g in GRADES if q >= thr)
    return QualityScore(
        answer_id=answer.answer_id,
        score=round(q, 4),
        grade=grade,
        features={"freshness": round(f, 4), "information_gain": round(i, 4),
                  "evidence": round(e, 4), "author": round(a, 4),
                  "discussion": round(c, 4)},
        weights=w.as_dict(),
        explanations=[f"新鲜度 {f:.2f}：{nf}", f"信息增量 {i:.2f}：{ni}",
                      f"证据质量 {e:.2f}：{ne}", f"作者可信度 {a:.2f}：{na}",
                      f"讨论质量 {c:.2f}：{nc}",
                      "赞同数未参与评分，仅作展示"],
        votes_reported=answer.votes,
    )
