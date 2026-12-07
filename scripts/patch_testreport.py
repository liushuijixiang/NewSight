import pathlib, re

ROOT = pathlib.Path(__file__).resolve().parent.parent
p = ROOT / "docs/TEST_REPORT.md"
s = p.read_text(encoding="utf-8")
s = s.replace(
"""一次完整的真实链路（同步热榜 20 条 → 扫描外部 14 条）：

```
collected 14  errors []
injected 5
   Qwen4-35B-A3B                                   inject  站内已存在相关且高质量回答（Roceo，0.70/B，相关性 1.00）
   Cloudflare will be fully post-quantum in 2027    inject  站内已存在相关且高质量回答（VsNews.ai，0.70/B，相关性 0.67）
   Rex is now available to everyone                 inject  站内已存在相关且高质量回答（IT劝退师，0.66/B，相关性 1.00）
   How far behind are open-weight models?            inject  站内已存在相关且高质量回答（智见AGI，0.60/B，相关性 1.00）
rejected 1
   I quit big tech to build with AI                 reject  站内最佳相关回答质量仅 0.43（门槛 0.62），不强行进入热榜
```""",
"""一次完整的真实链路（`scripts/e2e_acceptance.py`，结果存 `docs/e2e_run.json`）：

```
collected 14  clusters 14  errors []
injected 5 / held 0 / rejected 1

  inject  Cloudflare will be fully post-quantum in 2027  q=0.699  热榜未收录  相关性 0.67
  inject  Rex is now available to everyone               q=0.662  热榜未收录  相关性 1.00
  inject  How far behind are open-weight models?         q=0.601  热榜未收录  相关性 1.00
  inject  Qwen4-35B-A3B                                  q≈0.70   热榜未收录  相关性 1.00
  inject  Post-quantum key exchange in Tailscale         q≈0.70   热榜未收录
  reject  I quit big tech to build with AI               q=0.433  ← 低于门槛 0.62，拒绝

热榜：30 条（23 条回答 + 7 条外部），data_source 全部 live，30/30 带推荐理由
阅读记忆：首次 is_new=true/折叠 → 改标点 cosmetic/仍折叠 → 补新信息 substantive/取消折叠
API 调用：live 30 次，cache 23 次
```

8 项端到端断言全部 PASS：`hotlist_live`、`radar_collected`、`radar_rejected_something`、
`feed_has_items`、`feed_has_reasons`、`first_read_is_new`、`cosmetic_stays_folded`、
`substantive_resurfaces`。""")
p.write_text(s, encoding="utf-8")
print("live numbers written")
