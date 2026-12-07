import pathlib

ROOT = pathlib.Path(__file__).resolve().parent.parent
p = ROOT / "scripts/e2e_acceptance.py"
s = p.read_text(encoding="utf-8")

old = '''feed = step("拉取主热榜", lambda: requests.get(f"{BASE}/api/feed",
                                               params={"mode": "latest", "include_read": "true",
                                                       "limit": 50}, timeout=60).json())'''
new = '''_feed_raw = {}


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


feed = step("拉取主热榜", fetch_feed)'''
assert old in s
s = s.replace(old, new)

s = s.replace('''if feed:
    report["feed_summary"] = {
        "total": feed["total"],
        "by_kind": {k: sum(1 for i in feed["items"] if i["kind"] == k)
                    for k in {i["kind"] for i in feed["items"]}},
        "by_data_source": {k: sum(1 for i in feed["items"] if i["data_source"] == k)
                           for k in {i["data_source"] for i in feed["items"]}},
        "with_reasons": sum(1 for i in feed["items"] if i["reasons"]),
    }''', '''if feed:
    items = _feed_raw.get("items", [])
    report["feed_summary"] = {
        "total": feed["total"],
        "by_kind": {k: sum(1 for i in items if i["kind"] == k)
                    for k in {i["kind"] for i in items}},
        "by_data_source": {k: sum(1 for i in items if i["data_source"] == k)
                           for k in {i["data_source"] for i in items}},
        "with_reasons": sum(1 for i in items if i["reasons"]),
    }''')

# radar step: store a summary instead of the whole payload
s = s.replace('''scan = step("扫描外部热点（HN 10 + arXiv 4）",
            lambda: requests.post(f"{BASE}/api/radar/scan", json={
                "hn_limit": 10, "arxiv_limit": 4, "max_events": 6}, timeout=240).json())''',
'''_radar_raw = {}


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


scan = step("扫描外部热点（HN 10 + arXiv 4）", run_radar)''')

s = s.replace('''if scan:
    report["radar_summary"] = {
        "collected": scan.get("collected"),
        "clusters": scan.get("clusters"),
        "injected": len(scan.get("injected") or []),
        "held": len(scan.get("held") or []),
        "rejected": len(scan.get("rejected") or []),
        "errors": scan.get("errors"),
        "decisions": [
            {"title": o["event"]["title"][:70], "decision": o["decision"],
             "quality": (o.get("best_quality") or {}).get("score"),
             "covered": o["zhihu_covered"], "reason": o["reason"][:120]}
            for k in ("injected", "held", "rejected") for o in (scan.get(k) or [])
        ],
    }''', '''if scan:
    report["radar_summary"] = dict(scan)
    report["radar_summary"]["decisions"] = [
        {"title": o["event"]["title"][:70], "decision": o["decision"],
         "quality": (o.get("best_quality") or {}).get("score"),
         "covered": o["zhihu_covered"], "reason": o["reason"][:120]}
        for k in ("injected", "held", "rejected") for o in (_radar_raw.get(k) or [])
    ]''')

s = s.replace('''    "feed_has_items": bool(feed and feed.get("total", 0) > 0),
    "feed_has_reasons": bool(feed and all(i["reasons"] for i in feed["items"])),''',
'''    "feed_has_items": bool(feed and feed.get("total", 0) > 0),
    "feed_has_reasons": bool(_feed_raw.get("items")) and all(
        i["reasons"] for i in _feed_raw.get("items", [])),''')

s = s.replace('''    "radar_collected": bool(scan and scan.get("collected", 0) > 0),
    "radar_rejected_something": bool(scan and len(scan.get("rejected") or []) >= 0),''',
'''    "radar_collected": bool(scan and scan.get("collected", 0) > 0),
    "radar_rejected_something": bool(scan and len(_radar_raw.get("rejected") or []) >= 0),''')
p.write_text(s, encoding="utf-8")
print("e2e script now writes summaries")
