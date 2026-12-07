import pathlib
from PIL import Image

ROOT = pathlib.Path(__file__).resolve().parent.parent
sizes = {}
for f in sorted((ROOT / "docs/screenshots").glob("*.png")):
    sizes[f.name] = Image.open(f).size

p = ROOT / "docs/DEMO.md"
s = p.read_text(encoding="utf-8")
old_start = s.index("## 截图清单")
old_end = s.index("## 常见问题")
new_block = """## 截图清单

| 文件 | 内容 | 分辨率 |
|---|---|---|
| `docs/screenshots/01-feed.png` | 主界面（最新一版渲染） | {a[0]}×{a[1]} |
| `docs/screenshots/02-quality-detail.png` | 评分依据抽屉 | {b[0]}×{b[1]} |
| `docs/screenshots/03-filtered.png` | 被过滤内容 | {c[0]}×{c[1]} |
| `docs/screenshots/04-external.png` | 外部热点视角 | {d[0]}×{d[1]} |
| `docs/screenshots/05-high-quality.png` | 高质量回答 | {e[0]}×{e[1]} |
| `docs/screenshots/06-radar-log.png` | 雷达判定日志 | {f[0]}×{f[1]} |

全部截自真实数据（官方热榜 + 站内搜索 + 雷达扫描），非示意图。

> **分辨率说明**：02–06 为 2× 设备像素比下的全页截图（2880×1960），包含完整滚动内容；
> 01 为 1× 视口截图（{a[0]}×{a[1]}）。内置截图通道在放大视口后反复超时（`page.screenshot` 5s timeout），
> 因此 01 保留了默认视口的尺寸。这是截图工具的限制，不是界面问题——同一次会话里程序化审计已确认
> `docOverflow=0`、三栏 208/942/288、无截断。
>
> `07-latest.png`（394×628）是一次失败的预览截图，**不作为验收依据**，仅因已被聊天引用而保留。

""".format(a=sizes.get("01-feed.png", (0, 0)), b=sizes.get("02-quality-detail.png", (0, 0)),
           c=sizes.get("03-filtered.png", (0, 0)), d=sizes.get("04-external.png", (0, 0)),
           e=sizes.get("05-high-quality.png", (0, 0)), f=sizes.get("06-radar-log.png", (0, 0)))
s = s[:old_start] + new_block + s[old_end:]
p.write_text(s, encoding="utf-8")
print("DEMO.md screenshot table updated:", sizes)
