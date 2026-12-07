# API 说明

两部分：**(1)** 知乎开放平台接口的实测结论；**(2)** NewSight 自己暴露的 HTTP 接口。

所有结论来自 2026-12-04 的真实调用，原始响应保存在 `tests/fixtures/*.json`，抓取记录在 `docs/api_samples.json`。

---

## 1. 知乎开放平台

### 1.1 鉴权

```
Authorization: Bearer <access_secret>
X-Request-Timestamp: <秒级 unix 时间戳>
Content-Type: application/json
```

Access Secret 在知乎开放平台个人中心生成。**本项目的服务端只从环境变量 `ZHIHU_ACCESS_SECRET` 读取，不落盘、不写日志、不回传前端。**

### 1.2 实测结果

| 端点 | 方法 | 实测 | 耗时 | 约束 |
|---|---|---|---|---|
| `/api/v1/content/hot_list` | GET | 200 / Code 0 | 569 ms | `Limit` ≤ 30 |
| `/api/v1/content/zhihu_search` | GET | 200 / Code 0 | 932 ms | `Count` ≤ 10 |
| `/api/v1/content/global_search` | GET | 200 / Code 0 | 743 ms | `Count` ≤ 20；`SearchDB`=all/realtime/static |
| `/v1/chat/completions` | POST | 200 | 3567 ms | 直答三档模型 |

四项全部可用。官方给的免费额度是每天 1000 次搜索类调用；本项目在本地另设 `daily_call_budget=900` 的保守上限，留出余量。

### 1.3 真实返回结构（节选）

**热榜** `GET /api/v1/content/hot_list?Limit=5`

```json
{"Code":0,"Message":"success","Data":{"Total":5,"Items":[
  {"Title":"金正恩逛天津拎走特产麻花、参观乳品公司现场喝牛奶，他首次对华国事访问为何去了天津？",
   "Url":"https://www.zhihu.com/question/2111901218402591505?utm_medium=openapi_platform&utm_source=...",
   "ThumbnailUrl":"https://pic1.zhimg.com/v2-ea35...jpg",
   "Summary":"朝鲜劳动党总书记、国务委员长金正恩12月3日上午参观考察了天津市有关企业..."}
]}}
```

只有 4 个字段。**没有** 热度值、回答数、排名——这直接决定了 NewSight 必须自己维护话题状态，而不能读热榜的排序。

**站内搜索** `GET /api/v1/content/zhihu_search?Query=minimax M4&Count=3`

每项 16 个字段：

```json
{"Title":"MiniMax M4:你相信这个世界上有光吗? - 知乎","ContentType":"Article",
 "ContentID":"-2311037182067199866",
 "Url":"https://zhuanlan.zhihu.com/p/2112215769207645479?utm_medium=openapi_platform&utm_source=...",
 "ContentText":"（正文摘要，可能含 <em> 高亮标签，也可能为空）",
 "VoteUpCount":0,"CommentCount":0,"AuthorName":"差评XPIN",
 "AuthorBadge":"","AuthorBadgeText":"","AuthorAvatar":"...",
 "AuthorityLevel":"4","RankingScore":1.7706202,
 "CreateTime":1796371707,"EditTime":1796371707,"Headline":"..."}
```

要点：
- `ContentText` 是**摘要**，不是完整正文；`ContentType` 可能是 `Answer` 也可能是 `Article`（专栏），后者没有 `/question/` 路径，需要单独处理 URL。
- `ContentID` 对专栏文章为**负数**，本项目的 `answer_id` 直接用这个字符串，不做数值假设。
- `AuthorityLevel` 是 1–4 的**字符串**（1 最高）。
- `CreateTime` / `EditTime` 是秒级时间戳，两者常用于判断"是否编辑过"，但**不能**据此认定内容有实质变化——这正是本项目要用正文指纹的原因。
- `VoteUpCount` 存在，但**不参与质量评分**，只做展示。

**全网搜索** `GET /api/v1/content/global_search?Query=AI 芯片&Count=3&SearchDB=realtime`

字段与站内搜索基本一致（14 个），但结果包含站外媒体（如 `tech.huanqiu.com`），`ContentType` 可能为空字符串。本项目的雷达用它作辅助，主链路仍走站内搜索。

**直答** `POST /v1/chat/completions`

```json
{"id":"chatcmpl-...","object":"chat.completion","model":"zhida-fast-1p5",
 "choices":[{"index":0,"message":{"role":"assistant","content":"..."},"finish_reason":"stop"}]}
```

`zhida-thinking-1p5` 会额外返回 `reasoning_content`。

### 1.4 错误码

| Code | 含义 | 本项目处理 |
|---|---|---|
| 0 | 成功 | 正常 |
| 10001 | 参数错误 | 记录并降级 |
| 20001 | 鉴权失败 | 记录，提示检查 Secret |
| 30001 | 频率限制 | 回落缓存，标注 `degraded` |
| 30002 | 配额不足 | 回落缓存，雷达结论降为 `hold` |
| 90001 | 服务内部错误 | 回落缓存 |

---

## 2. NewSight HTTP 接口

Base：`http://127.0.0.1:8787`

### 2.1 读取

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/health` | 存活检查 |
| GET | `/api/status` | 凭证、额度、阈值、当前权重（含校准来源） |
| GET | `/api/feed?mode=&sort=&limit=&include_read=` | 动态热榜 |
| GET | `/api/digest` | 各视角计数、话题状态分布、雷达统计 |
| GET | `/api/topics?limit=` | 话题列表（按 TopicScore 降序） |
| GET | `/api/topics/{id}` | 话题详情 + 回答 + 状态迁移流水 + 阅读记录 |
| GET | `/api/external?limit=` | 外部事件及判定结论 |
| GET | `/api/events?limit=` | 全局状态迁移流水 |
| GET | `/api/read?include_hidden=&limit=&offset=` | 已读列表 |
| GET | `/api/read/export` | 导出阅读记忆（可移植，不含任何登录凭证） |
| GET | `/api/answer/{id}` | 站内阅读：返回回答正文（本地全文优先，否则官方摘要），含摘要/全文标注 |
| GET | `/api/profile` | P2 阅读画像：从已读正文归纳的关注词（仅用于排序加成） |
| GET | `/api/links` | P2 跨话题知识关联：基于正文相似的话题对，带关联依据 |
| GET | `/api/search?q=&count=` | 转发官方站内搜索，带 `provenance` |
| GET | `/api/topic/{id}/ingest?count=` | 拉取某问题的回答并入库 |

`mode`：`all` / `latest` / `external` / `new_answers` / `topic_updates` / `high_quality` / `read` / `filtered`
`sort`：`rank` / `freshness` / `information_gain` / `quality` / `topic`

**每条 feed 项包含**：`title, url, source, data_source, published_at, topic_state, quality, quality_grade, quality_detail, read, change_kind, tags, reasons[], rank, rank_components`。

`reasons[]` 就是界面上「为什么出现在热榜」那一行，由后端生成，不是前端拼的。

### 2.2 写入

| 方法 | 路径 | body | 说明 |
|---|---|---|---|
| POST | `/api/read` | `{answer_id, question_id, title, url, author, body, excerpt, source}` | 记录一次阅读，返回 `is_new / hidden / read_count / change` |
| POST | `/api/read/{id}/check` | `{body}` | 轮询更新，不改阅读计数 |
| POST | `/api/read/{id}/restore` | — | 取消折叠 |
| POST | `/api/read/{id}/hide` | — | 重新折叠 |
| DELETE | `/api/read/{id}` | — | 删除单条记忆 |
| POST | `/api/read/clear` | — | 清空全部阅读记录 |
| POST | `/api/read/import` | `{items:[{answer_id, question_id?, title?, url?, author?}], source}` | 导入另一台机器的阅读记忆；坏行整体拒绝，已存在记录不覆盖 |
| POST | `/api/refresh/hotlist?limit=&search_top=&force=` | — | 同步官方热榜 |
| POST | `/api/radar/scan` | `{hn_limit, arxiv_limit, max_events}` | 扫描外部热点 |
| POST | `/api/topics/{id}/restore` \| `/mute` | — | 手动恢复 / 屏蔽话题 |
| POST | `/api/evaluate` | `{text, title, author, authority, votes, comments, created_at}` | 临时评估一段文本的质量分 |

### 2.3 示例

```bash
curl -X POST http://127.0.0.1:8787/api/read -H 'Content-Type: application/json' -d '{
  "answer_id":"123","question_id":"456","title":"如何看待…",
  "url":"https://www.zhihu.com/question/456/answer/123","author":"某答主",
  "body":"正文（归一化前后都可以）","source":"manual"}'
# → {"answer_id":"123","is_new":true,"hidden":true,"read_count":1,
#    "change":{"kind":"none","similarity":1.0,...,"substantive":false}}
```

```bash
curl 'http://127.0.0.1:8787/api/feed?mode=external&sort=quality&limit=20'
```

### 2.4 错误约定

- 404：资源不存在（如未追踪的 answer_id）
- 422：参数校验失败（limit 超范围、缺少必需 query）
- 503：热榜同步失败（无凭证 / 上游不可用），body 含 `ok:false` 与 `error`

**任何失败都不会返回伪造数据**；能降级时给 `data_source: "cache"` 并附 `age_seconds`。
