"""Scene 6-8: external radar association, quality gating, and graceful degradation.

Every网络依赖 is replaced by an in-memory fake so the suite is reproducible, but
the *shapes* of the fakes are copies of the real API payloads recorded on
2026-12-04 (tests/fixtures/*.json).
"""
from __future__ import annotations

import json
import time
from pathlib import Path

import pytest

from backend.app import radar as radar_mod
from backend.app.config import Settings
from backend.app.db import Database, now
from backend.app.radar import Radar, keyword_from_title, relevance, relevance_terms
from backend.app.zhihu_api import ZhihuClient

NOW = int(time.time())


class Resp:
    def __init__(self, payload, status=200):
        self._p = payload
        self.status_code = status
        self.text = json.dumps(payload, ensure_ascii=False) if not isinstance(payload, str) else payload

    def json(self):
        return self._p


class FakeHttp:
    """Serves Hacker News + arXiv + (optionally) a Zhihu-independent payload."""

    def __init__(self, hn_titles, arxiv_titles=()):
        self.hn = hn_titles
        self.arxiv = list(arxiv_titles)

    def get(self, url, params=None, timeout=None, **kw):
        if url == radar_mod.HN_TOP:
            return Resp(list(range(1, len(self.hn) + 1)))
        if url.startswith(radar_mod.HN_ITEM.format(id="")) or "item/" in url:
            idx = int(url.rsplit("/", 1)[1].split(".")[0]) - 1
            return Resp({"id": idx + 1, "type": "story", "title": self.hn[idx],
                         "url": f"https://example.com/{idx}", "time": NOW - 3600 * idx,
                         "score": 400 - idx * 20, "descendants": 120 - idx * 5})
        if url == radar_mod.ARXIV:
            entries = "".join(
                f"<entry><id>http://arxiv.org/abs/2412.0000{i}</id><title>{t}</title>"
                f"<published>2026-12-0{min(i + 1, 9)}T00:00:00Z</published>"
                f"<summary>We present a new method.</summary></entry>"
                for i, t in enumerate(self.arxiv))
            xml = f'<?xml version="1.0"?><feed xmlns="http://www.w3.org/2005/Atom">{entries}</feed>'
            return Resp(xml)
        raise AssertionError(f"unexpected external URL {url}")


class FakeSearchCall:
    """Stands in for ZhihuClient.call() and records how it was asked."""

    def __init__(self, payload_items, source="live", degraded=False):
        self.items = payload_items
        self.source = source
        self.degraded = degraded
        self.queries = []

    def __call__(self, endpoint, params=None, **kw):
        from backend.app.zhihu_api import ApiResult
        self.queries.append((params or {}).get("Query"))
        from backend.app.config import EP_ZHIHU_SEARCH
        return ApiResult({"Data": {"Items": self.items}, "Code": 0},
                         self.source, EP_ZHIHU_SEARCH, degraded=self.degraded)


def _zhihu_item(title, text, aid, author="答主", votes=10, authority="2", qid="2111000000000000001"):
    return {
        "Title": title, "ContentType": "Answer", "ContentID": aid,
        "ContentText": text, "Url": f"https://www.zhihu.com/question/{qid}/answer/{aid}",
        "CommentCount": 4, "VoteUpCount": votes, "AuthorName": author,
        "AuthorBadgeText": "", "EditTime": NOW - 1800, "CreateTime": NOW - 7200,
        "AuthorityLevel": authority, "RankingScore": 1.0,
    }


RICH_TEXT = (
    "根据官方博客与两份基准测试（https://example.com/bench ，https://example.com/blog），"
    "Qwen4-35B-A3B 在同规模下推理成本下降 38%，A3B 的激活参数让单卡 4090 也能跑到 "
    "42 tokens/s。我复现了其中三个测试点，结果与论文一致。"
)


@pytest.fixture()
def radar_env(settings: Settings, db: Database, monkeypatch):
    """A radar whose external feeds and Zhihu search are both faked."""

    def build(hn_titles, arxiv_titles=(), search_items=(), source="live",
              degraded=False, official_titles=()):
        http = FakeHttp(hn_titles, arxiv_titles)
        fake_call = FakeSearchCall(list(search_items), source, degraded)
        client = ZhihuClient(settings, db, session=http)
        client.call = fake_call  # type: ignore[assignment]
        client.hot_list = lambda limit=30, force=False: __import__(
            "backend.app.zhihu_api", fromlist=["ApiResult"]).ApiResult(
            {"Data": {"Items": [{"Title": t, "Url": ""} for t in official_titles]}},
            source, "/api/v1/content/hot_list")
        r = Radar(settings, db, client, session=http)
        return r, fake_call

    return build


# ------------------------------------------------------------------ scene 6
def test_scene6_finds_zhihu_answers_for_event_missing_from_hot_list(radar_env, db):
    radar, calls = radar_env(
        hn_titles=["Qwen4-35B-A3B released with 3B active parameters"],
        search_items=[_zhihu_item("如何评价 Qwen4-35B-A3B？", RICH_TEXT, "9001")],
        official_titles=["某无关热榜话题"],
    )
    out = radar.run(hn_limit=1, arxiv_limit=0, max_events=2)
    assert out["collected"] == 1
    assert len(out["injected"]) == 1
    ev = out["injected"][0]
    assert ev["zhihu_covered"] is False          # not on the official hot list
    assert ev["decision"] == "inject"
    assert ev["best_answer"]["answer_id"] == "9001"
    assert ev["best_quality"]["score"] >= 0.55
    assert "尚未收录" in " ".join(ev["why"])
    row = db.query_one("SELECT * FROM external_events WHERE event_id=?", (ev["event"]["event_id"],))
    assert row["injected"] == 1 and row["zhihu_covered"] == 0


def test_scene6_event_already_on_hot_list_is_noted_not_boosted(radar_env):
    title = "Qwen4-35B-A3B released with 3B active parameters"
    radar, _ = radar_env(
        hn_titles=[title],
        search_items=[_zhihu_item("如何评价 Qwen4-35B-A3B？", RICH_TEXT, "9002")],
        official_titles=[title],
    )
    out = radar.run(hn_limit=1, arxiv_limit=0, max_events=1)
    ev = out["injected"][0]
    assert ev["zhihu_covered"] is True
    assert not any("尚未收录" in w for w in ev["why"])


# ------------------------------------------------------------------ scene 7
def test_scene7_low_quality_answers_do_not_force_entry(radar_env, db):
    radar, _ = radar_env(
        hn_titles=["Qwen4-35B-A3B released with 3B active parameters"],
        search_items=[_zhihu_item("如何评价 Qwen4-35B-A3B？", "我觉得还行吧，转发一下。",
                                  "9003", votes=80000)],
    )
    out = radar.run(hn_limit=1, arxiv_limit=0, max_events=1)
    assert out["injected"] == []
    assert len(out["rejected"]) == 1
    assert "不强行进入热榜" in out["rejected"][0]["reason"]
    row = db.query_one("SELECT * FROM external_events")
    assert row["injected"] == 0 and row["decision"].startswith("reject")


def test_scene7_irrelevant_hits_are_rejected_not_linked(radar_env):
    """The search API answering with unrelated material must not create a link."""
    radar, _ = radar_env(
        hn_titles=["Cloudflare will be fully post-quantum in 2027"],
        search_items=[_zhihu_item("如何看待今天的股市行情？", "今天大盘上涨，成交量放大。",
                                  "9004")],
    )
    out = radar.run(hn_limit=1, arxiv_limit=0, max_events=1)
    assert out["injected"] == []
    assert "均与外部事件无关" in out["rejected"][0]["reason"]


def test_scene7_best_of_many_candidates_is_used(radar_env):
    radar, _ = radar_env(
        hn_titles=["Qwen4-35B-A3B released with 3B active parameters"],
        search_items=[
            _zhihu_item("如何评价 Qwen4-35B-A3B？", "路过，不懂。", "9005", votes=12000),
            _zhihu_item("如何评价 Qwen4-35B-A3B？", RICH_TEXT, "9006", votes=12),
        ],
    )
    out = radar.run(hn_limit=1, arxiv_limit=0, max_events=1)
    ev = out["injected"][0]
    assert ev["best_answer"]["answer_id"] == "9006"   # quality, not votes


# ------------------------------------------------------------------ scene 8
def test_scene8_quota_exhausted_falls_back_to_cache(settings: Settings, db: Database):
    """Simulate the official 30002 quota error; the client must degrade, not crash."""
    class QuotaHttp:
        calls = 0

        def get(self, url, params=None, timeout=None, **kw):
            QuotaHttp.calls += 1
            return Resp({"Code": 30002, "Message": "quota exceeded", "Data": None})

        post = get

    settings.data_mode = "live"
    client = ZhihuClient(settings, db, session=QuotaHttp())
    first = client.hot_list(5)
    assert first.ok is False and first.degraded is True
    assert "30002" in (first.error or "")
    # a second call also degrades cleanly (no exception, no fake data)
    second = client.zhihu_search("AI 芯片")
    assert second.ok is False and second.source == "unavailable"
    calls = db.query("SELECT status FROM api_calls")
    assert any(c["status"] == "error" for c in calls)


def test_scene8_quota_error_serves_stale_cache_with_age(settings: Settings, db: Database,
                                                        monkeypatch):
    class OkHttp:
        def get(self, url, params=None, timeout=None, **kw):
            return Resp({"Code": 0, "Data": {"Total": 1, "Items": [{"Title": "缓存的标题",
                                                                    "Url": "https://x"}]}})

        post = get

    settings.data_mode = "live"
    settings.cache_ttl_seconds = 0            # force revalidation
    client = ZhihuClient(settings, db, session=OkHttp())
    live = client.hot_list(5)
    assert live.source == "live"

    class DownHttp:
        def get(self, *a, **k):
            raise ConnectionError("network down")

        post = get

    client2 = ZhihuClient(settings, db, session=DownHttp())
    fallen = client2.hot_list(5)
    assert fallen.source == "cache" and fallen.degraded is True
    assert fallen.items()[0]["Title"] == "缓存的标题"
    assert fallen.age_seconds >= 0
    assert "网络错误" in (fallen.error or "")


def test_scene8_missing_credentials_never_fakes_data(settings: Settings, db: Database):
    settings.access_secret = ""
    settings.data_mode = "live"
    client = ZhihuClient(settings, db, session=FakeHttp([]))
    res = client.hot_list(5)
    assert res.ok is False
    assert res.source == "unavailable"
    assert "ZHIHU_ACCESS_SECRET" in (res.error or "")
    row = db.query_one("SELECT status FROM api_calls ORDER BY id DESC LIMIT 1")
    assert row["status"] == "no_credentials"


def test_scene8_local_budget_guard(settings: Settings, db: Database):
    class OkHttp:
        def get(self, url, params=None, timeout=None, **kw):
            return Resp({"Code": 0, "Data": {"Items": []}})

        post = get

    settings.data_mode = "live"
    settings.cache_ttl_seconds = 0
    settings.daily_call_budget = 2
    client = ZhihuClient(settings, db, session=OkHttp())
    assert client.hot_list(5).source == "live"
    assert client.zhihu_search("a").source == "live"
    third = client.zhihu_search("b")
    assert third.source == "unavailable"
    assert "额度" in (third.error or "")


def test_scene8_degraded_search_blocks_injection(radar_env):
    """If Zhihu search could not be refreshed, we hold instead of claiming success."""
    radar, _ = radar_env(
        hn_titles=["Qwen4-35B-A3B released with 3B active parameters"],
        search_items=[_zhihu_item("如何评价 Qwen4-35B-A3B？", RICH_TEXT, "9007")],
        source="cache", degraded=True,
    )
    out = radar.run(hn_limit=1, arxiv_limit=0, max_events=1)
    assert out["injected"] == []
    assert out["held"] and out["held"][0]["decision"] == "hold"
    assert "降级" in out["held"][0]["reason"]


# ------------------------------------------------------------- radar helpers
def test_keyword_extraction_strips_hn_prefixes():
    assert keyword_from_title("Show HN: Rex is now available to everyone").startswith("Rex")
    assert "the" not in keyword_from_title("How far behind are open-weight models?").split()


def test_relevance_ignores_generic_words():
    terms = relevance_terms("Qwen4-35B-A3B released with 3B active parameters")
    assert terms == {"qwen4-35b-a3b"}          # generic words dropped
    score, note = relevance("Qwen4-35B-A3B released with 3B active parameters",
                            "这条回答讲的是 Qwen4-35B-A3B 的部署体验")
    assert score == 1.0
    assert "命中" in note[0]


def test_importance_prefers_uncovered_and_recent():
    from backend.app.radar import ExternalItem
    item = ExternalItem(event_id="e", title="t", category="tech_ai", source_name="Hacker News",
                        source_url="u", published_at=NOW - 3600, discovered_at=NOW,
                        points=300, comments=150)
    covered, _ = Radar.importance(item, 1, official_hit=True)
    uncovered, why = Radar.importance(item, 1, official_hit=False)
    assert uncovered > covered
    assert any("尚未收录" in w for w in why)
    item.published_at = NOW - 240 * 3600
    old, _ = Radar.importance(item, 1, official_hit=False)
    assert old < uncovered


def test_radar_run_reports_unreachable_sources(settings: Settings, db: Database):
    class Broken:
        def get(self, *a, **k):
            raise TimeoutError("boom")

        post = get

    client = ZhihuClient(settings, db, session=Broken())
    r = Radar(settings, db, client, session=Broken())
    out = r.run(hn_limit=3, arxiv_limit=2, max_events=2)
    assert out["collected"] == 0
    assert len(out["errors"]) == 2
    assert all("不可达" in e for e in out["errors"])
