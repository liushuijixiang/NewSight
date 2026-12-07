"""API contract tests against the FastAPI app with a throwaway database."""
from __future__ import annotations

import importlib
import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture()
def api(tmp_path, monkeypatch):
    monkeypatch.setenv("NEWSIGHT_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("NEWSIGHT_DATA_MODE", "fixture")
    monkeypatch.delenv("ZHIHU_ACCESS_SECRET", raising=False)
    for name in [m for m in list(sys.modules) if m.startswith("backend.app")]:
        sys.modules.pop(name, None)
    from fastapi.testclient import TestClient
    main = importlib.import_module("backend.app.main")
    return TestClient(main.app)


def test_health_and_status(api):
    assert api.get("/api/health").json()["ok"] is True
    st = api.get("/api/status").json()
    assert "api" in st and "weights" in st and "thresholds" in st
    assert st["api"]["credentials_configured"] is False
    assert abs(sum(v for k, v in st["weights"]["quality"].items()
                   if k != "calibration") - 1.0) < 1e-6


def test_read_lifecycle_over_http(api):
    payload = {"answer_id": "a1", "question_id": "q1", "title": "问题",
               "url": "https://www.zhihu.com/question/q1/answer/a1", "author": "作者",
               "body": "第一次阅读的正文，包含 2025 年数据。" * 5}
    first = api.post("/api/read", json=payload).json()
    assert first["is_new"] is True and first["hidden"] is True
    assert first["change"]["kind"] == "none"

    again = api.post("/api/read", json=payload).json()
    assert again["is_new"] is False and again["read_count"] == 2

    listing = api.get("/api/read").json()
    assert listing["stats"]["total"] == 1

    updated = dict(payload, body=payload["body"] + "\n重大更新：" + "新增三段财报数据 https://e.com/x 。" * 6)
    changed = api.post("/api/read", json=updated).json()
    assert changed["change"]["kind"] == "substantive"
    assert changed["hidden"] is False

    assert api.post("/api/read/a1/restore").json()["manually_restored"] == 1
    assert api.post("/api/read/a1/hide").json()["hidden"] == 1
    assert api.delete("/api/read/a1").json()["deleted"] == "a1"
    assert api.post("/api/read/clear").json()["deleted"] == 0


def test_read_404s(api):
    assert api.get("/api/topics/nope").status_code == 404
    assert api.post("/api/read/nope/restore").status_code == 404
    assert api.delete("/api/read/nope").status_code == 404
    assert api.post("/api/read/nope/check", json={"body": "x"}).status_code == 404


def test_evaluate_endpoint_is_transparent(api):
    body = {
        "text": "根据海关总署 2025 年数据，出口额 38.4 亿美元，见 https://e.com/a 。"
                "我核对了三份财报与一篇论文，结论一致。" * 3,
        "title": "测试", "author": "作者", "authority": "1", "votes": 5,
    }
    out = api.post("/api/evaluate", json=body).json()
    assert 0 <= out["score"] <= 1
    assert out["grade"] in ("A", "B", "C", "D")
    assert len(out["explanations"]) == 6
    assert "赞同数未参与评分" in out["explanations"][-1]


def test_feed_and_digest_survive_without_credentials(api):
    """No token + fixture mode: endpoints must answer honestly, not 500."""
    feed = api.get("/api/feed").json()
    assert feed["total"] >= 0 and "items" in feed
    digest = api.get("/api/digest").json()
    assert digest["api"]["credentials_configured"] is False
    refresh = api.post("/api/refresh/hotlist?limit=10")
    assert refresh.status_code in (200, 503)
    if refresh.status_code == 503:
        assert refresh.json()["ok"] is False


def test_search_degrades_not_fakes(api):
    res = api.get("/api/search?q=AI").json()
    assert res["provenance"]["source"] in ("unavailable", "cache", "fixture")
    assert res["items"] == [] or res["provenance"]["source"] == "fixture"


def test_sort_and_mode_validation(api):
    assert api.get("/api/feed?sort=bogus").status_code == 200   # falls back to rank
    assert api.get("/api/feed?limit=0").status_code == 422
    assert api.get("/api/feed?limit=999").status_code == 422
    assert api.get("/api/search").status_code == 422            # q is required


def test_dashboard_assets_served(api):
    idx = api.get("/")
    assert idx.status_code == 200
    assert "知新" in idx.text
    assert api.get("/app.js").status_code == 200
    assert api.get("/styles.css").status_code == 200
    assert api.get("/favicon.ico").status_code == 200
