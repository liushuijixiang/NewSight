# 知新 NewSight

> 传统热榜告诉你「大家正在看什么」。NewSight 告诉你「你还不知道什么，以及此刻什么值得知道」。

一个基于**阅读记忆**的智能知乎热榜。它不是把热榜换个排序，而是维护三样东西：

| 系统 | 解决什么 | 关键实现 |
|---|---|---|
| **阅读记忆** | 同一个话题点进去还是上次那篇高赞 | 正文归一化指纹（SHA-256）+ 实质更新判定，区分标点/图片变化与真实新增内容 |
| **话题生命周期** | 没新信息的话题长期占榜 | NEW → ACTIVE → STALE / EXHAUSTED → REACTIVATED，衰减状态是「粘性」的 |
| **外部热点雷达** | 外部已发生、知乎尚未收录 | Hacker News / arXiv → 重要度评分 → 知乎站内搜索 → 相关性校验 → 质量门槛 → 注入或拒绝 |

三者共用一份「用户已经知道什么」的判断，这才是它区别于去重脚本和新闻聚合的地方。

---

## 1. 快速开始

```bash
cd newsight
python -m pip install -r requirements.txt

# 可选：配置知乎开放平台 Access Secret（不配置也能跑，会诚实降级为缓存/不可用）
export ZHIHU_ACCESS_SECRET="你的 access secret"      # Windows: set ZHIHU_ACCESS_SECRET=...

python -m uvicorn backend.app.main:app --host 127.0.0.1 --port 8787
```

打开 <http://127.0.0.1:8787/>。

首次使用点右上角：

1. **同步热榜** —— 拉取官方热榜（最多 30 条），并对前 3 条做站内搜索，建立初始回答池。
2. **扫描外部热点** —— 抓 Hacker News + arXiv，逐个事件回查知乎站内回答，按门槛决定是否注入。

跑测试：

```bash
python -m pytest tests -q          # 69 项，全部离线可复现
```

---

## 2. 官方 API 接入现状（实测，非推测）

2026-12-04 对 `developer.zhihu.com` 实测结果：

| 接口 | 状态 | 说明 |
|---|---|---|
| `GET /api/v1/content/hot_list` | ✅ 可用 | `Limit` 最大 30，返回 Title / Url / ThumbnailUrl / Summary |
| `GET /api/v1/content/zhihu_search` | ✅ 可用 | `Count` 最大 10，返回 ContentText（正文摘要）、VoteUpCount、AuthorityLevel、CreateTime/EditTime |
| `GET /api/v1/content/global_search` | ✅ 可用 | `Count` 最大 20，支持 `SearchDB=realtime` 与 `Filter` 表达式 |
| `POST /v1/chat/completions` | ✅ 可用 | 直答，模型 `zhida-fast-1p5` / `zhida-thinking-1p5` / `zhida-agent` |

鉴权：`Authorization: Bearer <access_secret>` + `X-Request-Timestamp`（秒级）。

**关键限制（直接影响设计）**：站内搜索返回的是**正文摘要 `ContentText`**，不是完整回答正文，且单次最多 10 条。因此：

- 摘要足够做「质量初筛」和「指纹基線」，但不足以做完整正文比对；
- 完整正文只在 Chrome 扩展里、用户正在浏览的那个页面上获得，并由扩展在本地计算指纹后上报归一化文本。这是一个刻意的隐私边界，也是接口能力的真实边界。

详细字段与原始响应样本见 [`docs/API.md`](docs/API.md)。

---

## 3. 架构

```
┌────────────────────┐        ┌──────────────────────────────┐
│ Chrome Extension   │        │  FastAPI (127.0.0.1:8787)    │
│  · 读取当前页正文   │  HTTP  │  ┌────────────────────────┐  │
│  · 本地归一化+指纹  │ ─────► │  │ memory.py   阅读记忆   │  │
│  · 折叠已读无更新   │        │  │ topics.py   话题生命周期│ │
│  · 不碰 Cookie     │        │  │ quality.py  质量评估   │  │
└────────────────────┘        │  │ radar.py    外部雷达   │  │
                              │  │ feed.py     动态热榜   │  │
┌────────────────────┐        │  └────────────────────────┘  │
│ Web Dashboard      │ ◄───── │            SQLite            │
│  · 单一 HTML/CSS/JS│        │  (data/newsight.sqlite3)     │
└────────────────────┘        └───────────┬──────────────────┘
                                          │ Bearer + timestamp
                                 developer.zhihu.com
                                 Hacker News · arXiv
```

为什么是这套栈：比赛时间有限，前端选**免构建**的原生 HTML/CSS/JS（少一层工具链风险，加载快，评委直接看源码即可），后端 FastAPI + SQLite（本地优先、零运维）。React/TS 并非不可，但对这个规模是纯成本。

### 目录

```
newsight/
├── backend/app/
│   ├── config.py        所有可调参数与阈值（含权重文件加载）
│   ├── fingerprint.py   归一化、SHA-256、SimHash、实质更新判定
│   ├── memory.py        模块 A 阅读记忆
│   ├── topics.py        模块 B 话题生命周期
│   ├── radar.py         模块 C 外部雷达
│   ├── quality.py       模块 D 质量评估
│   ├── feed.py          模块 E 动态热榜（含阅读画像排序加成）
│   ├── reader.py        站内阅读面板接口（/api/answer）
│   ├── p2.py            P2 阅读画像 + 跨话题知识关联
│   ├── i18n.py          P2 跨语言检索词 + 多来源阅读导入导出
│   ├── zhihu_api.py     官方 API 客户端（缓存/配额/降级）
│   ├── schema.sql       数据库结构
│   └── main.py          HTTP 接口
├── dashboard/           免构建 Dashboard（三栏：导航 / 列表 / 站内阅读器）
├── extension/           Chrome MV3 扩展
├── tests/               88 项测试
├── scripts/             校准、打包、对齐校验、冒烟
├── config/weights.json  校准产出的权重与实验记录
├── dist/                扩展安装包
└── docs/                API、算法、测试报告、产品方案、截图
```

---

## 4. 三个系统的判据（可核对）

### 阅读记忆

正文先归一化：去标签 → 去图片/视频占位 → NFKC → 小写 → 去全部标点 → 折叠空白。然后对归一化文本取 SHA-256。

判定规则（`fingerprint.compare`）：

| 情况 | 判定 | 行为 |
|---|---|---|
| 归一化文本一致，原始 HTML 变了 | `cosmetic` | 折叠，记录「HTML 变化但正文一致」 |
| 差异度 ≥ 8% **且** 正文长度 ≥ 120 字 | `substantive` | 取消折叠，重新进入热榜 |
| 新增引用链接 ≥ 1，或新增数据 ≥ 3 处 | `substantive` | 同上 |
| 正文变化 ≥ 80 字 | `substantive` | 同上 |
| 短文本（<120 字）仅字符差异 | `cosmetic` | 视为校对，不重推 |

短文本不适用比例阈值，是因为 60 字摘要里改一个数字会让比例飙到 9%，那不是新信息。

### 话题生命周期

```
TopicScore = 0.28·新鲜度 + 0.26·有效新回答 + 0.20·回答质量 + 0.16·外部热度
             − 0.30·已读覆盖率 − 0.10·停滞衰减
```

- 已读覆盖率是**惩罚项**，读得越透排名越低；
- STALE / EXHAUSTED 是**粘性状态**：只有「新的高质量回答」或「新外部事件」能让它变成 REACTIVATED，一条低质量回答不能把死话题拉回活跃；
- 每次状态迁移都写入 `topic_events`，可在 API 与界面追溯。

### 质量评估

```
Q = 0.1905·新鲜度 + 0.381·信息增量 + 0.2143·证据 + 0.119·作者可信度 + 0.0952·讨论质量
```

权重不是拍脑袋：`scripts/calibrate_weights.py` 在 18 篇人工标注回答上做网格搜索，并对先验做 50% 收缩（详见 `config/weights.json` 与 `docs/ALGORITHM.md`）。结果：Spearman ρ = **+0.782**，而「只用点赞数」在同一份标注上是 **−0.683**——点赞与信息价值在这份样本里是**负相关**。

严格不参与打分的：**赞同数**。讨论质量只用评论数与赞的比值，对数阻尼并封顶，最多影响 0.10。

### 外部雷达

```
重要度 = 分类先验 × (0.45·时效 + 0.35·互动 + 0.20·交叉印证) × [未被知乎收录 ? 1.15 : 1.0]
```

然后必须过两道闸：

1. **相关性闸**：事件标题的专有名词/型号/数字必须在站内命中里出现（阈值 0.34）。这一条是实测逼出来的——站内搜索对英文标题几乎总返回 10 条结果，不加校验就会把「量子密码」错误关联到一条无关热榜回答上。
2. **质量闸**：最佳相关回答的 Q ≥ 0.62。低于此值输出 `reject` 并写明理由，绝不硬塞进热榜。

另外，若知乎搜索本身降级（缓存过期/网络失败/额度耗尽），结论只能是 `hold`，不能声称「已确认」。

---

## 5. Chrome 扩展

`dist/newsight-extension-0.1.0.zip`（10.2 KB，11 个文件，打包时校验过 manifest 与引用完整性）。

安装：Chrome → `chrome://extensions` → 打开「开发者模式」→「加载已解压的扩展程序」→ 选 `extension/` 目录（或解压 zip）。

它做什么：
- 只读当前正在浏览的知乎问题页里的回答正文；
- 在本地计算归一化指纹，命中缓存则不重复上报；
- 把归一化正文发给 `127.0.0.1:8787`（可在设置里改），由后端判定是否需要重新展示；
- 对已读且无实质更新的回答**折叠并淡出**，附「仍要展开」按钮，而不是删掉。

它不做什么：不读 Cookie、不读登录态、不自动点赞/关注/发布。

扩展与后端的指纹算法有逐案对齐测试：`node scripts/fp_parity.mjs`（6 个边界样例，全部一致）。

---

## 6. 降级与数据来源标注

每条数据都带 `data_source`：`live` / `cache` / `fixture` / `unavailable`，界面顶部与每行都有标记。

| 场景 | 行为 |
|---|---|
| 未配置 Access Secret | 不伪造数据，返回 `unavailable` 并提示配置 |
| HTTP 429 / API 30001 | 退避，回落到缓存并标注 `age_seconds` |
| API 30002 配额耗尽 | 同上，且雷达结论降级为 `hold` |
| 网络中断 | 回落到上次缓存，标记 `degraded=true` |
| 本地日调用额度（默认 900/天） | 达上限后走缓存，不发请求 |
| 外部源（HN/arXiv）不可达 | 在扫描结果 `errors` 里明确列出，不用合成数据替代 |

---

## 7. 已知边界

- 站内搜索只给正文摘要（≤10 条），所以「完整正文的更新检测」只在扩展内成立，后端只能对摘要级文本做判定。这是接口能力限制，不是实现取舍。
- 权重校准样本仅 18 篇，只能支撑方向性结论（点赞不可靠、信息增量应占最大权重），不能支撑 5 个参数的精确定位。已收缩处理并在界面标注来源。
- 外部源目前是 Hacker News + arXiv。微博/财新/路透等中文源需要各自授权或付费，未接入。
- 单用户本地部署，没有账号体系、没有多端同步。

---

## 8. 文档

| 文件 | 内容 |
|---|---|
| [`docs/API.md`](docs/API.md) | 官方接口实测字段、原始响应样本、错误码、内部 HTTP 接口 |
| [`docs/ALGORITHM.md`](docs/ALGORITHM.md) | 指纹、生命周期、质量、雷达的完整公式与参数依据 |
| [`docs/TEST_REPORT.md`](docs/TEST_REPORT.md) | 88 项测试逐条对应 8 个验收场景 + 站内阅读 / P2 + 真实 API 实测记录 |
| [`docs/PRODUCT.md`](docs/PRODUCT.md) | 黑客松提交用产品介绍与技术方案 |
| [`docs/DEMO.md`](docs/DEMO.md) | 3 分钟演示脚本与截图说明 |
| [`docs/DATABASE.md`](docs/DATABASE.md) | 数据库结构与数据字典 |
