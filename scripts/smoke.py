import os, sys, json
os.environ.setdefault("NEWSIGHT_DATA_DIR", os.path.abspath("data"))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from fastapi.testclient import TestClient
from backend.app.main import app

c = TestClient(app)
print("health:", c.get("/api/health").json())
st = c.get("/api/status").json()
print("credentials:", st["api"]["credentials_configured"], "mode:", st["api"]["data_mode"])
r = c.post("/api/refresh/hotlist", params={"limit": 10, "search_top": 2})
print("refresh:", r.status_code, json.dumps(r.json(), ensure_ascii=False)[:600])
r = c.get("/api/feed", params={"limit": 5})
body = r.json()
print("feed total:", body["total"])
for it in body["items"][:5]:
    print(" -", it["kind"], it["source"], it["data_source"], round(it["rank"], 3),
          (it["quality"] or 0), it["title"][:40], "| reasons:", it["reasons"][:2])
