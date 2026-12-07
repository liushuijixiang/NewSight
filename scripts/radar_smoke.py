import os, sys, json
os.environ.setdefault("NEWSIGHT_DATA_DIR", os.path.abspath("data"))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from backend.app.main import radar

res = radar.run(hn_limit=8, arxiv_limit=4, max_events=6)
print("collected", res["collected"], "clusters", res["clusters"], "errors", res["errors"])
print("hotlist source", res["official_hot_list_source"])
for bucket in ("injected", "held", "rejected"):
    print(f"== {bucket}: {len(res[bucket])}")
    for o in res[bucket]:
        print("  *", o["event"]["title"][:70])
        print("    cat", o["event"]["category"], "imp", o["importance"],
              "covered", o["zhihu_covered"], "found", o["answers_found"],
              "best", (o["best_quality"] or {}).get("score"), "src", o["search_source"])
        print("    ->", o["decision"], o["reason"][:160])
