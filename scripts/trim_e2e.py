import json
import pathlib

ROOT = pathlib.Path(__file__).resolve().parent.parent
p = ROOT / "docs/e2e_run.json"
d = json.loads(p.read_text(encoding="utf-8"))

# the full payloads stay in the SQLite DB; the evidence file keeps only summaries
for s in d["steps"]:
    name, v = s["step"], s.get("value")
    if not isinstance(v, dict):
        continue
    if name == "拉取主热榜":
        items = v.get("items", [])
        s["value"] = {"mode": v.get("mode"), "sort": v.get("sort"), "total": v.get("total"),
                      "returned": len(items),
                      "sample": [{k: it.get(k) for k in ("kind", "title", "source",
                                                         "data_source", "quality",
                                                         "topic_state", "read")}
                                 for it in items[:3]]}
    elif name == "扫描外部热点（HN 10 + arXiv 4）":
        s["value"] = {"collected": v.get("collected"), "clusters": v.get("clusters"),
                      "injected": len(v.get("injected") or []),
                      "held": len(v.get("held") or []),
                      "rejected": len(v.get("rejected") or []),
                      "errors": v.get("errors"),
                      "injected_titles": [o["event"]["title"][:60]
                                          for o in (v.get("injected") or [])],
                      "rejected_reasons": [o["reason"][:100]
                                           for o in (v.get("rejected") or [])]}
p.write_text(json.dumps(d, ensure_ascii=False, indent=2), encoding="utf-8")
print("trimmed to", p.stat().st_size // 1024, "KB")
print(json.dumps(d["steps"][2]["value"], ensure_ascii=False, indent=1))
