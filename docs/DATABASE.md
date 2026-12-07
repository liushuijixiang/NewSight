# 数据库结构与数据说明

本地单文件 SQLite：`data/newsight.sqlite3`（WAL 模式）。**不含任何 Cookie、密码、OAuth token。**

## 表一览

| 表 | 作用 | 生命周期 |
|---|---|---|
| `read_answers` | 阅读记忆主表（模块 A） | 用户主动删除前一直保留 |
| `answer_snapshots` | 每次检查的指纹快照，用于审计更新判定 | 随回答删除 |
| `topics` | 话题及其生命周期状态（模块 B） | 持久 |
| `topic_events` | 状态迁移/外部事件/手动恢复的审计流水 | 持久 |
| `external_events` | 外部热点及其判定结论（模块 C） | 持久 |
| `answers_seen` | 通过官方搜索见过的回答与质量分 | 持久 |
| `api_cache` | 官方 API 响应缓存（用于降级） | 按 TTL / 覆盖写 |
| `api_calls` | 每次调用的来源、结果、耗时 | 用于配额与可观测性 |

## read_answers（核心）

| 字段 | 类型 | 说明 |
|---|---|---|
| `answer_id` | TEXT PK | 知乎回答 ID（与 `ContentID` 一致） |
| `question_id` | TEXT | 知乎问题 ID，用于聚合同话题阅读覆盖 |
| `question_title` / `author` / `author_url` | TEXT | 展示用 |
| `first_read_at` | INTEGER | 首次阅读时间（unix 秒） |
| `last_read_at` | INTEGER | 最近阅读时间 |
| `read_count` | INTEGER | 阅读次数；同一条反复阅读只累加此字段，不新增行 |
| `content_sha256` | TEXT | **归一化正文**的 SHA-256，判定主依据 |
| `raw_sha256` | TEXT | 原始载荷的 SHA-256，仅用于诊断「HTML 变了但正文没变」 |
| `simhash` | TEXT | 64 位 SimHash（存字符串，避免 SQLite 整数溢出） |
| `char_len` / `token_count` / `url_count` / `number_count` | INTEGER | 指纹特征，判定阈值用 |
| `summary` | TEXT | 前 120 字摘要，供「已读」列表展示 |
| `normalized_body` | TEXT | 归一化正文，用于下次比对与「信息增量」语料 |
| `last_checked_at` | INTEGER | 最近一次向上游核对的时间 |
| `update_state` | TEXT | `read` / `resurfaced` |
| `last_change_kind` | TEXT | `none` / `cosmetic` / `substantive` |
| `last_change_ratio` / `last_change_reason` | REAL / TEXT | 判定依据，直接展示给用户 |
| `hidden` | INTEGER | 1 = 在热榜中折叠 |
| `manually_restored` | INTEGER | 1 = 用户手动恢复，优先级高于自动折叠 |
| `source` | TEXT | `extension` / `api` |

## topics

| 字段 | 说明 |
|---|---|
| `topic_id` | 知乎问题 ID（外部话题为 `ext:<slug>`） |
| `state` | `NEW` / `ACTIVE` / `STALE` / `EXHAUSTED` / `REACTIVATED` |
| `score` | TopicScore，见 ALGORITHM.md |
| `last_valid_update_at` | 最近一次「有效新内容」的时间（不是任意更新） |
| `valid_new_answers` | 累计达到质量门槛的新回答数 |
| `read_coverage` | 已读回答数 / 已知回答数，0–1 |
| `avg_quality` / `high_quality_count` | 质量聚合 |
| `external_heat` | 关联外部事件的最高重要度 |
| `muted` / `manually_restored` | 用户显式操作 |
| `last_reason` | JSON：`{reasons: [...], components: {...}}`，用于向用户解释 |

## external_events

| 字段 | 说明 |
|---|---|
| `event_id` | `hn:<id>` / `arxiv:<hash>` |
| `title` / `category` / `source_name` / `source_url` | 来源信息 |
| `published_at` / `discovered_at` | 发布时间 vs 我们发现的时间（两者都展示，避免把旧闻当新闻） |
| `importance` | 重要度 0–1 |
| `corroborations` | 交叉印证的来源数 |
| `zhihu_covered` | 是否已在知乎官方热榜 |
| `linked_topic` | 关联到的知乎问题 ID |
| `best_quality` | 站内最佳相关回答的质量分 |
| `injected` | 是否已注入热榜 |
| `decision` | `inject|hold|reject` + `§`理由 + `§`搜索词，用 `\|` 分隔 |
| `data_source` | `live` / `cache` / `fixture` |

## 常用查询

```sql
-- 哪些已读回答出现过实质更新
SELECT question_title, answer_id, last_change_ratio, last_change_reason
FROM read_answers WHERE last_change_kind='substantive' ORDER BY last_checked_at DESC;

-- 用户读得最透、但仍占榜的话题
SELECT title, state, read_coverage, score FROM topics
WHERE read_coverage > 0.7 ORDER BY score DESC;

-- 被雷达拒绝的外部热点及理由（证明没有硬塞）
SELECT title, importance, decision FROM external_events
WHERE decision LIKE 'reject%' ORDER BY importance DESC;

-- 本次会话的 API 来源分布
SELECT status, COUNT(*) FROM api_calls GROUP BY status;
```

## 隐私

- 阅读记录、正文摘要、指纹全部在本地 SQLite。
- 扩展只把**归一化后的正文**发给 `127.0.0.1`；不发 Cookie、不发登录态、不发完整 HTML。
- 若用户改了 `apiBase` 指向远端，等同于主动上传，需自行承担；默认配置只连本机回环地址。
- `POST /api/read` 是唯一的写入入口，可在 `chrome.storage.local` 里看到扩展侧的指纹缓存（仅哈希 + 时间戳）。
