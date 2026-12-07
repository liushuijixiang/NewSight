# 测试报告

执行时间：2026-12-04　环境：Windows / Python 3.12.6 / FastAPI 0.165.1 / pytest 9.2.0

```
$ python -m pytest tests -q
88 passed in 53.18s        # failures 0, errors 0
```

复现：

```bash
cd newsight
python -m pytest tests -q
python -m pytest tests --tb=no -q --junitxml=data/junit.xml   # 机器可读结果
node scripts/fp_parity.mjs                                    # 扩展与后端的指纹对齐
python scripts/package_extension.py                           # 扩展包校验
```

全部测试**离线**运行：`conftest.py` 里注入的 `NoNet` 会话对任何真实网络调用直接抛 `AssertionError`，所以"测试通过"不可能来自偶然联网。

---

## 一、任务要求的 8 个场景

| # | 要求 | 测试 | 结果 |
|---|---|---|---|
| 1 | 同一个回答阅读两次，只记录一次 | `test_scene1_reading_same_answer_twice_records_once`<br>`test_scene1_second_read_with_new_author_name_does_not_duplicate` | ✅ |
| 2 | 已读回答没有更新时自动过滤 | `test_scene2_read_answer_without_update_is_folded`<br>`test_scene2_cosmetic_edits_do_not_resurface`<br>`test_scene2_unrelated_cosmetic_change_only_image_loading` | ✅ |
| 3 | 已读回答出现实质性更新时重新展示 | `test_scene3_substantive_update_resurfaces`<br>`test_scene3_polling_detects_update_without_bumping_read_count`<br>`test_scene3_restore_and_rehide_and_forget` | ✅ |
| 4 | 同一话题没有新内容时逐渐退出热榜 | `test_scene4_topic_without_new_content_leaves_the_feed`<br>`test_scene4_score_is_not_pure_time_decay`<br>`test_scene4_read_coverage_lowers_ranking`<br>`test_scene4_fully_read_topic_becomes_exhausted`<br>`test_scene4_exhausted_topic_never_ranks_above_active` | ✅ |
| 5 | 衰退话题出现新事件后重新激活 | `test_scene5_stale_topic_reactivates_on_quality_answer`<br>`test_scene5_stale_topic_reactivates_on_external_event`<br>`test_scene5_stale_topic_stays_stale_on_low_quality_answer`<br>`test_scene5_exhausted_topic_can_reactivate` | ✅ |
| 6 | 外部新热点、知乎热榜未收录，仍能找到站内回答 | `test_scene6_finds_zhihu_answers_for_event_missing_from_hot_list`<br>`test_scene6_event_already_on_hot_list_is_noted_not_boosted` | ✅ |
| 7 | 外部热点只有低质量回答时不进热榜 | `test_scene7_low_quality_answers_do_not_force_entry`<br>`test_scene7_irrelevant_hits_are_rejected_not_linked`<br>`test_scene7_best_of_many_candidates_is_used` | ✅ |
| 8 | 额度不足或请求失败时正常降级 | `test_scene8_quota_exhausted_falls_back_to_cache`<br>`test_scene8_quota_error_serves_stale_cache_with_age`<br>`test_scene8_missing_credentials_never_fakes_data`<br>`test_scene8_local_budget_guard`<br>`test_scene8_degraded_search_blocks_injection` | ✅ |

## 二、逐条证据（关键断言）

**场景 2 — 区分实质更新与无意义编辑**

```python
memory.record_read(_answer(), body=BODY_V1)
cosmetic = "<div><p>…有限！！！</p><br/><p>…不足 1% ；…</p>[图片]<p>参考：…</p></div>"
outcome = memory.record_read(_answer(), body=cosmetic)
assert outcome.change.kind == CHANGE_COSMETIC      # 不是 substantive
assert memory.should_fold("a1") is True            # 仍然折叠
assert row["raw_sha256"] != row["content_sha256"]  # 证明没有依赖原始 HTML
```

同一份正文去掉标签、改标点后 `content_sha256` 不变；只加两个 `<img>` 时差异度 `similarity == 1.0`。

**场景 3 — 实质更新**

```python
updated = BODY_V1 + "\n更新（12 月 4 日）：众议院以 217:198 通过修正案… 新增数据：12.4 万辆…"
assert outcome.change.kind == CHANGE_SUBSTANTIVE
assert outcome.hidden is False
assert "差异度" in memory.get("a1")["last_change_reason"]
```

**场景 5 — 低质量回答不能复活死话题**

```python
v = evaluate_topic(_inp(previous_state=STALE, new_quality_answer=True, avg_quality=0.30), …)
assert v.state == STALE      # 曾经是 ACTIVE，缺陷已修
```

**场景 7 — 相关性校验**

```python
# 外部事件 "Cloudflare will be fully post-quantum in 2027"
# 站内返回 "如何看待今天的股市行情？"
assert out["injected"] == []
assert "均与外部事件无关" in out["rejected"][0]["reason"]
```

**场景 8 — 降级**

```python
# 官方返回 {"Code": 30002, "Message": "quota exceeded"}
assert first.ok is False and first.degraded is True and "30002" in first.error
# 断网时回落缓存并报告年龄，而不是假装成功
assert fallen.source == "cache" and fallen.age_seconds >= 0 and "网络错误" in fallen.error
# 无凭证时绝不伪造
assert res.source == "unavailable" and "ZHIHU_ACCESS_SECRET" in res.error
```

## 三、按文件统计

| 文件 | 数量 | 覆盖 |
|---|---|---|
| `test_memory.py` | 12 | 指纹、折叠、实质更新、恢复/清除 |
| `test_topics.py` | 12 | 生命周期状态机、评分、粘性、迁移流水 |
| `test_quality.py` | 13 | 质量五维、与点赞解耦、权重敏感性、立场中立 |
| `test_radar.py` | 14 | 采集、聚类、重要度、相关性闸、质量闸、降级 |
| `test_feed.py` | 7 | 排序、视角、推荐理由、字段完整性 |
| `test_feed_views.py` | 3 | `latest` 淡出 vs `new_answers` 排除 |
| `test_api.py` | 8 | HTTP 契约、404/422/503、静态资源 |
| `test_reader.py` | 4 | 站内阅读面板：摘要/全文标注、404、不自动标记已读 |
| `test_p2.py` | 6 | 阅读画像、画像不影响质量分、加成上限、跨话题关联 |
| `test_radar_persist.py` | 2 | 雷达选中的回答必须落库，否则站内打不开 |
| `test_i18n_import.py` | 7 | 跨语言检索词、导出无凭据、导入原子校验与合并不覆盖 |
| **合计** | **88** | |

## 三点五、本轮迭代新增的验证

| 要求 | 验证方式 | 结果 |
|---|---|---|
| 点击条目不跳转知乎，在站内展开正文 | 浏览器脚本断言 `location.href` 未变、`#reader-doc` 出现、正文 301 字 | 通过（`navigated=false`） |
| 阅读面板如实标注"这是摘要不是全文" | 断言 `is_excerpt=true` 且 notice 含"摘要"；全文场景断言换文案 | 通过 |
| 外部热点点击后同样内联打开知乎回答 | 点击 `Intellectual Debt After Generative AI` → 面板标题为对应知乎文章、正文 301 字、关联事件 1 条 | 通过 |
| 雷达关联回答可被打开 | 修复前 `answers_seen` 无对应行；修复后 `test_radar_persist.py` 断言落库 | 通过（曾为真实缺陷 #10） |
| P2 画像只在排序生效 | `test_profile_extracts_terms_and_stays_out_of_quality` 断言评分前后完全相等 | 通过 |
| P2 跨话题关联可解释 | 断言返回 `basis`（共享词数 / SimHash 距离），无关话题不出现 | 通过 |
| P2 跨语言检索不降低召回 | 断言中文译词"追加"而非"替换"原查询 | 通过 |
| P2 多来源记忆导入 | 断言坏行整体拒绝、已存在记录不被覆盖、导出无凭据 | 通过 |

## 四、修掉的真实缺陷（测试驱动发现）

| # | 问题 | 发现方式 | 修复 |
|---|---|---|---|
| 1 | 短文本按 8% 比例判定，改一个数字就误判为"实质更新" | `test_fingerprint_keeps_numbers_meaning` 失败 | 引入 `min_ratio_len=120`，短文只按绝对变化判定 |
| 2 | 纯标点变化被判为 `none`，与"HTML 变了但正文没变"混为一谈 | `test_scene2_cosmetic_edits_do_not_resurface` 失败 | 拆分 `none` / `cosmetic`，理由文案区分 |
| 3 | STALE 话题收到一条低质量回答就回到 ACTIVE | `test_scene5_stale_topic_stays_stale_on_low_quality_answer` 失败 | 衰减状态改为粘性，只能经 REACTIVATED 离开 |
| 4 | 相关性被 `with/released/available` 等泛词稀释，正确命中被判无关 | `test_relevance_ignores_generic_words` 失败 | 只保留含数字/连字符/内部大写/首字母大写的词，剔除 50+ 功能词 |
| 5 | 两个不同外部事件绑定到同一条知乎回答（误关联） | 真实 API 实测发现 | 增加去重闸：同一回答只归属重要性最高的事件 |
| 6 | 缓存命中被误判为"降级"，导致本该注入的事件被 hold | 真实 API 实测发现 | 区分 `degraded` 与"命中有效期内的缓存" |
| 7 | 无历史语料时"转发一下"拿到 0.61 的信息增量 | 校准后重跑测试暴露 | 新颖度乘以体量因子 `min(1, 词数/80)` |
| 8 | 权重校准后质量分布整体下移，0.55 门槛失效 | `test_scene7_low_quality_answers_do_not_force_entry` 失败 | 依新分布把雷达门槛重定为 0.62，并写入注释说明依据 |
| 9 | 侧栏三个视角计数为空（DOM 节点未创建） | 浏览器实测 `cnt-new_answers="MISSING"` | 统一由 `renderNav` 创建节点 |
| 10 | 雷达选中的关联回答从不落库，外部热点点开后无正文 | 实测 `/api/external` 的 `linked_topic` 有值但 `answers_seen` 无对应行 | 新增 `_store_linked_answer`，关联回答写入 `answers_seen` 并补建话题 |
| 11 | 专栏文章（`zhuanlan.zhihu.com/p/*`）无 question_id，导致话题键为空、无法关联 | 真实扫描结果 `topic=None` | `parse_search_item` 回退到 `article:<id>` 作为稳定话题键 |

## 五、真实 API 实测记录

2026-12-04，使用环境中的 `ZHIHU_ACCESS_SECRET`：

| 调用 | HTTP | API Code | 耗时 |
|---|---|---|---|
| `hot_list?Limit=5` | 200 | 0 | 569 ms |
| `zhihu_search?Query=minimax M4&Count=3` | 200 | 0 | 932 ms |
| `global_search?Query=AI 芯片&Count=3&SearchDB=realtime` | 200 | 0 | 743 ms |
| `POST /v1/chat/completions`（zhida-fast-1p5） | 200 | — | 3567 ms |

原始响应：`tests/fixtures/api_v1_content_*.json`、`tests/fixtures/v1_chat_completions.json`
抓取日志：`docs/api_samples.json`

一次完整的真实链路（`scripts/e2e_acceptance.py`，结果存 `docs/e2e_run.json`）：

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
`substantive_resurfaces`。

## 六、扩展与前端验证

| 项目 | 方法 | 结果 |
|---|---|---|
| 指纹算法前后端一致 | `node scripts/fp_parity.mjs`（6 个边界样例，含空串/全角/中英混排） | 6/6 一致 |
| 扩展包完整性 | `python scripts/package_extension.py` | 10.2 KB / 11 文件，manifest 引用齐全，无凭据明文 |
| 布局无溢出 | 程序化 DOM 审计 1440×980 | `docOverflow=0`，三栏 208/942/288 |
| 标题无截断 | 同上 | `clippedTitles=0` |
| 交互 | 脚本化点击流 | 评分抽屉 5 个特征条 + 6 条解释；标为已读后淡出（opacity 0.52）；四个视角切换正常 |
| 控制台 | 监听 `console.error` / `pageerror` | 修复后无错误（原 favicon 404 已修） |
| 计数正确性 | DOM 断言 | latest=20 external=6 new_answers=21 updates=0 hq=16 all=22 read=1 filtered=1 radar=7 |

## 七、未覆盖 / 已知局限

1. **扩展未在真实知乎登录态下做过端到端点击验证**：环境中的浏览器截图通道不稳定，且不影响后端结论，因此扩展只做了静态校验（manifest、语法、指纹对齐、CSS 选择器针对知乎现有 DOM 结构）。`content.js` 依赖的 `.AnswerItem` / `.RichText` / `.AuthorInfo-name` 是知乎当前的选择器，若知乎改版需同步更新。
2. **质量权重样本仅 18 篇**：只支撑方向性结论，不支持 5 参数精确定位，已收缩处理。
3. **直答接口只做了连通性验证**，未接入质量评估主链路（避免引入不可复现的模型波动）。
4. **并发**：单进程 SQLite，未做多用户并发压测。
