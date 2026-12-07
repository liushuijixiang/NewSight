"""Final consistency audit: every claim in the docs must map to a real file/fact."""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
issues: list[str] = []
ok: list[str] = []


def check(cond: bool, msg: str, detail: str = "") -> None:
    (ok if cond else issues).append(msg + (f"  [{detail}]" if detail else ""))


# 1 deliverables exist
for rel in ["README.md", "requirements.txt", "backend/app/main.py", "backend/app/schema.sql",
            "dashboard/index.html", "dashboard/app.js", "dashboard/styles.css",
            "dist/newsight-extension-0.1.0.zip", "config/weights.json",
            "docs/API.md", "docs/ALGORITHM.md", "docs/TEST_REPORT.md", "docs/PRODUCT.md",
            "docs/DEMO.md", "docs/DATABASE.md", "docs/FINAL_REPORT.md",
            "docs/e2e_run.json", "docs/api_samples.json"]:
    check((ROOT / rel).exists(), f"exists {rel}")

shots = sorted((ROOT / "docs" / "screenshots").glob("*.png"))
check(len(shots) >= 6, f"screenshots >= 6 (found {len(shots)})")

# 2 weights in README/ALGORITHM match config/weights.json
w = json.loads((ROOT / "config" / "weights.json").read_text(encoding="utf-8"))
q = w["quality"]
weights_sum = sum(q[k] for k in ("freshness", "information_gain", "evidence",
                                 "author", "discussion"))
check(abs(weights_sum - 1.0) < 1e-6, f"weights sum to 1 ({weights_sum:.4f})")
rho = w["experiment"]["chosen"]["rho"]
votes_rho = w["experiment"]["baseline_votes_only"]["rho"]

algo = (ROOT / "docs/ALGORITHM.md").read_text(encoding="utf-8")
readme = (ROOT / "README.md").read_text(encoding="utf-8")
for doc, name in ((algo, "ALGORITHM.md"), (readme, "README.md")):
    check(f"{q['freshness']:.2f}" in doc, f"{name} quotes freshness {q['freshness']}")
    check(f"{q['information_gain']:.2f}" in doc, f"{name} quotes info gain {q['information_gain']}")
    check(f"{rho:+.3f}".replace("+", "") in doc or f"{rho:.3f}" in doc,
          f"{name} quotes rho {rho}")
    check("0.62" in doc, f"{name} quotes radar gate 0.62")

# 3 gate values match config.py
cfg = (ROOT / "backend/app/config.py").read_text(encoding="utf-8")
check("radar_injection_gate: float = 0.62" in cfg, "config gate = 0.62")
check("substantive_change_ratio: float = 0.08" in cfg, "config ratio gate = 0.08")
check("substantive_change_chars: int = 80" in cfg, "config char gate = 80")

# 4 e2e report claims
e2e = json.loads((ROOT / "docs/e2e_run.json").read_text(encoding="utf-8"))
check(e2e["all_passed"] is True, "e2e all_passed")
checks = e2e["checks"]
check(len(checks) == 8 and all(checks.values()), f"e2e 8/8 ({sum(checks.values())}/8)")
check(e2e["feed_summary"]["with_reasons"] == e2e["feed_summary"]["total"],
      "every feed row has reasons")
check(set(e2e["feed_summary"]["by_data_source"]) == {"live"}, "feed is all live data")

# 5 test report numbers vs junit
junit = ROOT / "data" / "junit.xml"
if junit.exists():
    import xml.etree.ElementTree as ET
    root = ET.parse(junit).getroot()
    suite = root if root.tag == "testsuite" else root.find("testsuite")
    n, fails, errs = int(suite.get("tests")), int(suite.get("failures")), int(suite.get("errors"))
    check(n == 88 and fails == 0 and errs == 0, f"junit {n} tests, {fails} fail, {errs} err")
    rep = (ROOT / "docs/TEST_REPORT.md").read_text(encoding="utf-8")
    check("88 passed" in rep, "TEST_REPORT quotes 88 passed")
    check(f"| **合计** | **{n}**" in rep, f"TEST_REPORT table total = {n}")
else:
    issues.append("missing data/junit.xml")

# 6 no secrets in shipped text files
secret_pat = re.compile(r"Bearer\s+[A-Za-z0-9\-_.]{30,}")
leaked = []
for p in ROOT.rglob("*"):
    if p.suffix in {".py", ".js", ".json", ".md", ".html", ".css", ".sql"} and p.is_file():
        txt = p.read_text(encoding="utf-8", errors="ignore")
        if secret_pat.search(txt) and "tests/fixtures" not in p.as_posix():
            leaked.append(p.name)
check(not leaked, "no bearer tokens in source/docs", ", ".join(leaked))

# 7 extension zip integrity
import zipfile
zpath = ROOT / "dist" / "newsight-extension-0.1.0.zip"
with zipfile.ZipFile(zpath) as zf:
    names = set(zf.namelist())
    check(zf.testzip() is None, "extension zip not corrupt")
man = json.loads((ROOT / "extension/manifest.json").read_text(encoding="utf-8"))
need = {"manifest.json", "background.js", "content.js", "content.css", "popup.html",
        "popup.js", "options.html", "options.js"} | set(man["icons"].values())
check(need <= names, f"zip has all {len(need)} required entries", str(need - names))

# 8 fixture files are real API payloads (shape check)
for fx, keys in [("api_v1_content_hot_list.json", {"Title", "Url", "Summary", "ThumbnailUrl"}),
                 ("api_v1_content_zhihu_search.json",
                  {"ContentText", "VoteUpCount", "AuthorityLevel", "ContentID"})]:
    blob = json.loads((ROOT / "tests/fixtures" / fx).read_text(encoding="utf-8"))
    item = (blob.get("Data", {}).get("Items") or [{}])[0]
    check(keys <= set(item), f"{fx} has real field set", str(keys - set(item)))
    check(blob.get("Code") == 0, f"{fx} Code==0")

print("PASS:")
for o in ok:
    print("  ✓", o)
if issues:
    print("\nISSUES:")
    for i in issues:
        print("  ✗", i)
print(f"\n{len(ok)} passed, {len(issues)} issue(s)")
sys.exit(1 if issues else 0)
