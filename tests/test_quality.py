"""Module D: quality must be independent of upvotes and resist trivial hacks."""
from __future__ import annotations

import time

from backend.app.config import QualityWeights, Settings
from backend.app.quality import (
    Answer,
    discussion_quality,
    evidence,
    information_gain,
    score_answer,
)

NOW = int(time.time())
RICH = (
    "根据财政部 2025 年 11 月公告与海关总署数据，前三季度相关出口额为 38.4 亿美元，"
    "同比下降 12%。我核对了三家上市公司财报（见 https://example.com/a 和 "
    "https://example.com/b），其中两家在投资者关系页面确认订单推迟到 2027 年。"
    "论文《Trade Policy Uncertainty》也给出了一致的弹性估计 0.83。"
)
THIN = "我觉得吧，这事儿对咱们影响不大，反正也没人买。"
SPAM_NEW = "刚看到新闻，随手转发一下。"


def _a(text: str, **kw) -> Answer:
    base = dict(answer_id="x", question_id="q", title="t", excerpt=text, url="u",
                author="作者", created_at=NOW - 3600)
    base.update(kw)
    return Answer(**base)


def test_high_quality_with_few_votes_beats_low_quality_with_many(settings: Settings):
    good = score_answer(_a(RICH, votes=3), settings=settings, now_ts=NOW)
    popular = score_answer(_a(THIN, votes=98000, comments=4000), settings=settings,
                           now_ts=NOW)
    assert good.score > popular.score
    assert good.grade in ("A", "B")
    assert popular.grade in ("C", "D")
    assert good.votes_reported == 3 and popular.votes_reported == 98000


def test_votes_are_not_an_input(settings: Settings):
    base = score_answer(_a(RICH, votes=0), settings=settings, now_ts=NOW)
    boosted = score_answer(_a(RICH, votes=200000, comments=50000), settings=settings,
                           now_ts=NOW)
    # only the discussion component may move, and it is log-damped + capped
    assert abs(boosted.score - base.score) < 0.12
    assert boosted.features["evidence"] == base.features["evidence"]


def test_new_but_empty_answer_does_not_score_high(settings: Settings):
    brand_new = score_answer(_a(SPAM_NEW, created_at=NOW - 60, votes=0),
                             settings=settings, now_ts=NOW)
    assert brand_new.score < 0.6
    assert brand_new.features["freshness"] > 0.9  # fresh, yet still not valuable


def test_old_but_substantive_answer_can_still_qualify(settings: Settings):
    old = score_answer(_a(RICH, created_at=NOW - 60 * 86400, edited_at=NOW - 3600),
                       settings=settings, now_ts=NOW)
    assert old.score >= 0.5
    assert any("更新加成" in e for e in old.explanations)


def test_information_gain_penalises_repetition_of_read_content(settings: Settings):
    fresh_topic = score_answer(_a(RICH), settings=settings, now_ts=NOW, read_corpus=[])
    repeated = score_answer(_a(RICH), settings=settings, now_ts=NOW, read_corpus=[RICH])
    assert repeated.features["information_gain"] < fresh_topic.features["information_gain"]
    assert repeated.score < fresh_topic.score


def test_explanations_are_present_and_human_readable(settings: Settings):
    sc = score_answer(_a(RICH), settings=settings, now_ts=NOW)
    assert len(sc.explanations) == 6
    assert all(isinstance(e, str) and len(e) > 6 for e in sc.explanations)
    assert "赞同数未参与评分" in sc.explanations[-1]
    assert set(sc.features) == {"freshness", "information_gain", "evidence",
                                "author", "discussion"}


def test_weights_are_normalised_and_configurable():
    w = QualityWeights(1, 1, 1, 1, 1).normalized()
    assert abs(sum([w.freshness, w.information_gain, w.evidence, w.author,
                    w.discussion]) - 1.0) < 1e-9
    zero = QualityWeights(0, 0, 0, 0, 0)
    try:
        zero.normalized()
    except ValueError:
        pass
    else:  # pragma: no cover
        raise AssertionError("zero weights must be rejected")


def test_swapping_weights_changes_ranking(settings: Settings):
    """Proves the weights actually matter (i.e. calibration is meaningful)."""
    fresh_thin = _a(SPAM_NEW, created_at=NOW - 60)
    old_rich = _a(RICH, created_at=NOW - 40 * 86400)
    default = QualityWeights().normalized()
    freshness_heavy = QualityWeights(freshness=0.9, information_gain=0.05,
                                     evidence=0.03, author=0.01,
                                     discussion=0.01).normalized()
    a1 = score_answer(fresh_thin, settings=settings, now_ts=NOW, weights=default).score
    b1 = score_answer(old_rich, settings=settings, now_ts=NOW, weights=default).score
    a2 = score_answer(fresh_thin, settings=settings, now_ts=NOW, weights=freshness_heavy).score
    b2 = score_answer(old_rich, settings=settings, now_ts=NOW, weights=freshness_heavy).score
    assert b1 > a1          # default prefers substance
    assert a2 > b2          # freshness-heavy prefers recency


def test_opinion_disagreement_does_not_lower_quality(settings: Settings):
    """Sentiment is never modelled: same structure + opposite stance = same score."""
    positive = RICH.replace("同比下降 12%", "同比增长 12%")
    a = score_answer(_a(RICH), settings=settings, now_ts=NOW).score
    b = score_answer(_a(positive), settings=settings, now_ts=NOW).score
    assert abs(a - b) < 1e-9


def test_author_reliability_uses_authority_not_fame(settings: Settings):
    high = score_answer(_a(RICH, authority="1", badge="优秀答主"), settings=settings,
                        now_ts=NOW)
    low = score_answer(_a(RICH, authority="4"), settings=settings, now_ts=NOW)
    assert high.features["author"] > low.features["author"]


def test_evidence_component_reads_the_text(settings: Settings):
    rich, _ = evidence(_a(RICH))
    thin, _ = evidence(_a(THIN))
    assert rich > thin


def test_discussion_is_capped_so_virality_cannot_dominate(settings: Settings):
    """The component may saturate, but its *weighted* influence stays small."""
    viral_c, _ = discussion_quality(_a(RICH, votes=500000, comments=90000))
    quiet_c, _ = discussion_quality(_a(RICH, votes=2, comments=0))
    assert 0.0 <= quiet_c < viral_c <= 1.0
    w = settings.quality.normalized().discussion
    assert viral_c * w < 0.10          # <= 10% of the total score
    viral_total = score_answer(_a(RICH, votes=500000, comments=90000),
                               settings=settings, now_ts=NOW).score
    quiet_total = score_answer(_a(RICH, votes=2, comments=0),
                               settings=settings, now_ts=NOW).score
    assert viral_total - quiet_total < 0.12


def test_information_gain_neutral_when_no_history(settings: Settings):
    val, note = information_gain(_a(RICH), [])
    assert 0 <= val <= 1
    assert "暂无已读记录" in note
