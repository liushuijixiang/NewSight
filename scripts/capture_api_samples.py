"""Capture real API samples into tests/fixtures + docs evidence.

Writes only inside the project directory. Runs live calls once; every response is
saved verbatim so the documentation can quote real structures.
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import requests  # noqa: E402
from backend.app.config import settings  # noqa: E402

H = lambda: {"Authorization": f"Bearer {settings.access_secret}",
             "X-Request-Timestamp": str(int(time.time()))}
FIX = ROOT / "tests" / "fixtures"
FIX.mkdir(parents=True, exist_ok=True)

TARGETS = [
    ("api_v1_content_hot_list.json",
     "https://developer.zhihu.com/api/v1/content/hot_list", {"Limit": 5}),
    ("api_v1_content_zhihu_search.json",
     "https://developer.zhihu.com/api/v1/content/zhihu_search",
     {"Query": "minimax M4", "Count": 3}),
    ("api_v1_content_global_search.json",
     "https://developer.zhihu.com/api/v1/content/global_search",
     {"Query": "AI 芯片", "Count": 3, "SearchDB": "realtime"}),
    ("v1_chat_completions.json",
     "https://developer.zhihu.com/v1/chat/completions", None),
]


def main() -> int:
    log = []
    for name, url, params in TARGETS:
        started = time.time()
        if params is None:
            resp = requests.post(url, headers={**H(), "Content-Type": "application/json"},
                                 json={"model": "zhida-fast-1p5", "stream": False,
                                       "messages": [{"role": "user",
                                                     "content": "一句话说明当前 AI 领域最受关注的技术方向"}]},
                                 timeout=90)
        else:
            resp = requests.get(url, params=params, headers=H(), timeout=60)
        ms = int((time.time() - started) * 1000)
        try:
            blob = resp.json()
        except ValueError:
            blob = {"_non_json": resp.text[:2000]}
        (FIX / name).write_text(json.dumps(blob, ensure_ascii=False, indent=2), encoding="utf-8")
        # also keep a compact "shape" record for the docs
        node = blob.get("Data", {}) if isinstance(blob, dict) else {}
        first = (node.get("Items") or [{}])[0] if isinstance(node, dict) else {}
        keys = sorted(first.keys()) if isinstance(first, dict) else []
        log.append({"file": name, "status": resp.status_code, "ms": ms,
                    "code": blob.get("Code") if isinstance(blob, dict) else None,
                    "item_keys": keys})
        print(f"{name:42s} HTTP {resp.status_code}  {ms:5d}ms  keys={len(keys)}")

    (ROOT / "docs" / "api_samples.json").write_text(
        json.dumps({"captured_at": int(time.time()), "log": log}, ensure_ascii=False, indent=2),
        encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
