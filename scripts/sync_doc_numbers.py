import json
import pathlib

ROOT = pathlib.Path(__file__).resolve().parent.parent
q = json.loads((ROOT / "config/weights.json").read_text(encoding="utf-8"))["quality"]
f, i, e, a, c = (q["freshness"], q["information_gain"], q["evidence"],
                 q["author"], q["discussion"])
print("actual:", f, i, e, a, c, "sum", round(f + i + e + a + c, 6))

# README
p = ROOT / "README.md"
s = p.read_text(encoding="utf-8")
s = s.replace(
    "Q = 0.20·新鲜度 + 0.40·信息增量 + 0.225·证据 + 0.125·作者可信度 + 0.10·讨论质量",
    f"Q = {f:.4g}·新鲜度 + {i:.4g}·信息增量 + {e:.4g}·证据 + {a:.4g}·作者可信度 + {c:.4g}·讨论质量")
p.write_text(s, encoding="utf-8")

# ALGORITHM table
p = ROOT / "docs/ALGORITHM.md"
s = p.read_text(encoding="utf-8")
for old, new in [
    ("| Freshness | 0.200 |", f"| Freshness | {f:.4f} |"),
    ("| InformationGain | 0.400 |", f"| InformationGain | {i:.4f} |"),
    ("| Evidence | 0.225 |", f"| Evidence | {e:.4f} |"),
    ("| Author | 0.125 |", f"| Author | {a:.4f} |"),
    ("| Discussion | 0.100 |", f"| Discussion | {c:.4f} |"),
]:
    assert old in s, old
    s = s.replace(old, new)
s = s.replace(
    "Q = w_F·Freshness + w_I·InformationGain + w_E·Evidence + w_A·Author + w_C·Discussion\n```",
    "Q = w_F·Freshness + w_I·InformationGain + w_E·Evidence + w_A·Author + w_C·Discussion\n"
    f"  = {f:.4f}·F + {i:.4f}·I + {e:.4f}·E + {a:.4f}·A + {c:.4f}·C\n```")
p.write_text(s, encoding="utf-8")

# PRODUCT: no hardcoded weights there, but check
p = ROOT / "docs/PRODUCT.md"
s = p.read_text(encoding="utf-8")
s = s.replace("所占权重", "所占权重")  # noop guard
p.write_text(s, encoding="utf-8")
print("docs synced")
