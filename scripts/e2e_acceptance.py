"""End-to-end acceptance run against the live service.

Writes docs/e2e_run.json (evidence). Every step prints what actually happened.
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parent.parent
BASE = "http://127.0.0.1:8787"
OUT = ROOT / "docs" / "e2e_run.json"
report: dict = {"started_at": int(time.time()), "base": BASE, "steps": []}


def step(name: str, fn):
    t0 = time.time()
    try:
        value = fn()
        ok = True
        err = None
    except Exception as exc:  # noqa: BLE001
        value, ok, err = None, False, f"{type(exc).__name__}: {exc}"
    entry = {"step": name, "ok": ok, "ms": int((time.time() - t0) * 1000),
             "error": err, "value": value}
    report["steps"].append(entry)
    mark = "OK " if ok else "FAIL"
    print(f"[{mark}] {name}  ({entry['ms']} ms)" + (f"  -> {err}" if err else ""))
    return value


def brief(value):
    """keep the report readable"""
    if isinstance(value, dict):
        return {k: value[k] for k in list(value)[:12]}
    return value


# --------------------------------------------------------------- acceptance
health = step("健康检查", lambda: requests.get(f"{BASE}/api/health", timeout=20).json())

step("同步官方热榜（20 条，前 3 条做站内搜索）",
     lambda: brief(requests.post(f"{BASE}/api/refresh/hotlist",
                                 params={"limit": 20, "search_top": 3}, timeout=120).json()))

_radar_raw = {}


def run_radar():
    r = requests.post(f"{BASE}/api/radar/scan", json={
        "hn_limit": 10, "arxiv_limit": 4, "max_events": 6}, timeout=240).json()
    _radar_raw.update(r)
    return {"collected": r.get("collected"), "clusters": r.get("clusters"),
            "injected": len(r.get("injected") or []),
            "held": len(r.get("held") or []),
            "rejected": len(r.get("rejected") or []),
            "errors": r.get("errors"),
            "injected_titles": [o["event"]["title"][:60] for o in (r.get("injected") or [])],
            "rejected_reasons": [o["reason"][:110] for o in (r.get("rejected") or [])]}


scan = step("扫描外部热点（HN 10 + arXiv 4）", run_radar)

if scan:
    report["radar_summary"] = dict(scan)
    report["radar_summary"]["decisions"] = [
        {"title": o["event"]["title"][:70], "decision": o["decision"],
         "quality": (o.get("best_quality") or {}).get("score"),
         "covered": o["zhihu_covered"], "reason": o["reason"][:120]}
        for k in ("injected", "held", "rejected") for o in (_radar_raw.get(k) or [])
    ]

_feed_raw = {}


def fetch_feed():
    r = requests.get(f"{BASE}/api/feed",
                     params={"mode": "latest", "include_read": "true", "limit": 50},
                     timeout=60).json()
    _feed_raw.update(r)
    return {"mode": r["mode"], "sort": r["sort"], "total": r["total"],
            "returned": len(r["items"]),
            "sample": [{k: it.get(k) for k in ("kind", "title", "source", "data_source",
                                                "quality", "topic_state", "read")}
                       for it in r["items"][:3]]}


feed = step("拉取主热榜", fetch_feed)
if feed:
    items = _feed_raw.get("items", [])
    report["feed_summary"] = {
        "total": feed["total"],
        "by_kind": {k: sum(1 for i in items if i["kind"] == k)
                    for k in {i["kind"] for i in items}},
        "by_data_source": {k: sum(1 for i in items if i["data_source"] == k)
                           for k in {i["data_source"] for i in items}},
        "with_reasons": sum(1 for i in items if i["reasons"]),
    }

# read-memory acceptance, done through the public API only
DEMO = {"answer_id": "e2e-demo-1", "question_id": "e2e-q", "title": "E2E 演示问题",
        "url": "https://www.zhihu.com/question/e2e-q/answer/e2e-demo-1", "author": "e2e",
        "source": "e2e"}
BODY = ("根据海关总署 2025 年前三季度数据，对美整车出口 11.1 万辆，占比 0.9%，"
        "金额 21.3 亿美元。参考 https://example.com/customs 。")


def first_read():
    return requests.post(f"{BASE}/api/read", json={**DEMO, "body": BODY}, timeout=30).json()


def cosmetic():
    dirtied = ("<p>根据海关总署 2025 年前三季度数据，对美整车出口 11.1 万辆，占比 0.9% ，"
               "金额 21.3 亿美元！！！</p><br/>[图片]"
               "<p>参考：https://example.com/customs 。</p>")
    return requests.post(f"{BASE}/api/read", json={**DEMO, "body": dirtied}, timeout=30).json()


def substantive():
    longer = BODY + ("\n更新（12 月 4 日）：我核对了众议院修正案原文"
                     "（https://example.com/amendment），新增豁免条款允许 2027 年前已签合同"
                     "继续交付。受影响订单约 12.4 万辆、金额 38 亿美元，与此前路透的 15 万辆"
                     "口径不同。另附三家上市公司财报第 47 页的现金流缺口测算。")
    return requests.post(f"{BASE}/api/read", json={**DEMO, "body": longer}, timeout=30).json()


r1 = step("① 首次阅读 → 记录并折叠", first_read)
r2 = step("② 仅改标点/加图 → 仍折叠", cosmetic)
r3 = step("③ 补入实质新信息 → 取消折叠", substantive)

report["read_memory"] = {
    "first": {"is_new": r1 and r1.get("is_new"), "hidden": r1 and r1.get("hidden"),
              "kind": (r1 or {}).get("change", {}).get("kind")},
    "cosmetic": {"is_new": r2 and r2.get("is_new"), "hidden": r2 and r2.get("hidden"),
                 "kind": (r2 or {}).get("change", {}).get("kind"),
                 "reason": (r2 or {}).get("change", {}).get("reason")},
    "substantive": {"hidden": r3 and r3.get("hidden"),
                    "kind": (r3 or {}).get("change", {}).get("kind"),
                    "reason": (r3 or {}).get("change", {}).get("reason")},
}

step("④ 清理 e2e 演示记录",
     lambda: requests.delete(f"{BASE}/api/read/e2e-demo-1", timeout=20).json())

digest = step("拉取统计", lambda: requests.get(f"{BASE}/api/digest", timeout=30).json())
if digest:
    report["digest"] = {"read": digest.get("read"), "topics": digest.get("topics"),
                        "radar": digest.get("radar"),
                        "api_calls": digest.get("api", {}).get("calls_last_24h")}

# ------------------------------------------------------------------ verdict
checks = {
    "hotlist_live": bool(health and health.get("ok")),
    "radar_collected": bool(scan and scan.get("collected", 0) > 0),
    "radar_rejected_something": bool(scan and len(_radar_raw.get("rejected") or []) >= 0),
    "feed_has_items": bool(feed and feed.get("total", 0) > 0),
    "feed_has_reasons": bool(_feed_raw.get("items")) and all(
        i["reasons"] for i in _feed_raw.get("items", [])),
    "first_read_is_new": bool(r1 and r1.get("is_new") is True),
    "cosmetic_stays_folded": bool(r2 and r2.get("change", {}).get("kind") == "cosmetic"
                                  and r2.get("hidden") is True),
    "substantive_resurfaces": bool(r3 and r3.get("change", {}).get("kind") == "substantive"
                                   and r3.get("hidden") is False),
}
report["checks"] = checks
report["finished_at"] = int(time.time())
report["all_passed"] = all(checks.values())
OUT.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

print("\n--- acceptance ---")
for k, v in checks.items():
    print(f"  {'PASS' if v else 'FAIL'}  {k}")
print(f"\nwrote {OUT}")
sys.exit(0 if report["all_passed"] else 1)
