"""Emit the Python-side fingerprint for the parity cases so the extension can be checked."""
import json
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from backend.app.fingerprint import normalize_text, fingerprint  # noqa: E402

CASES = [
    "<p>这是一段文字，包含标点。</p>",
    "<div><p>先说结论：短期冲击有限！！！</p><br/><p>依据是三点：第一，份额不足 1%；第二，产能可转移。</p></div>",
    "<p>参考：https://example.com/report-2025 与公司公告。</p>",
    "<p>Hello, World! 这是 Mixed 中英 文本 2025 年 12 月。</p>",
    "<p>符号：— “引号” … 全角！？以及　全角空格</p>",
    "",
]

out = [{"raw": c, "norm": normalize_text(c), "sha": fingerprint(c).sha256} for c in CASES]
path = pathlib.Path(sys.argv[1] if len(sys.argv) > 1 else "scripts/fp_expected.json")
path.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
print(f"wrote {path} ({len(out)} cases)")
