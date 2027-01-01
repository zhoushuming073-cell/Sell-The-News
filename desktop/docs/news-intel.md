# 美股实时新闻情报系统

`research/news_intel` 是桌面端内置的依赖最小化新闻情报层。它将公开来源转换为带发布时间、首次发现时间、来源、标的、方向和置信度的结构化事件，保存到同一研究 SQLite 数据库，并提供 FTS5 检索、断点游标、健康指标和进程内推送。

## 架构

处理顺序是来源适配器、共享 HTTP 客户端、规范化契约、正文清洗、URL/标题/正文去重、事件评分、SQLite 持久化、实时发布和策略消费。

适配器包括 RSS、Atom、Sitemap、普通 HTTPS 页面、SEC EDGAR、公司 IR 页面和可选 Playwright 动态页面。所有适配器都通过 HTTPS、robots、超时、重试、Retry-After、ETag、Last-Modified 和限速策略。Playwright 未安装时动态来源优雅降级，不影响静态来源。

## 研究中心 · 新闻情报

1. 按 ⌘3 打开研究中心，选择「新闻情报 → 来源健康」。此处显示本机后台任务最近 24 小时的捕捉量、事件簇、重点事件和内部处理延迟。处理 P95 从本机入库算到完成事件识别，不能代表上游发布至本机到达的耗时。可检查各渠道的缺口、心跳和重试。
2. 事件时间线合并实时采集库 `Research/research.sqlite` 的 `wire`、`wire_event` 与研究库 `Research/Integrated/research.sqlite` 的 `news_intel_event`。按本机首次捕捉倒序，支持全市场、当前自选股、重点和关键词过滤。点击标题核对发布或受理、捕捉、处理、证据及原文。仅有日期的来源单独标注。重要性达到 0.75 的事件列为重点。筛选命中的是具体版本，首次捕捉时间、渠道与记录数以实时库中整个事件簇为准。
3. 在「个股记忆」选择自选股可联动查看 SEC 对比、宏观风险环境、新闻、研究笔记和待核实事项。SPY、QQQ 沿用 Agent 基准规则。记忆检索支持类型过滤、英文分词及中文片段，使用时点可见的事实版本。可从个股评分返回同一股票的记忆。
4. 刷新只重读本地数据。面板可见时，时间线、健康和记忆分别按 8、15 和 30 秒刷新。实时采集仍受实时新闻页开关控制。手动补采申报使用本机 CIK 映射及 `Research/sec-identity.txt` 的 SEC 联系信息，仅查询所选个股近 7 天的公开申报。补采独立于定时任务统计，结果进入时间线和记忆，缺少配置时直接提示。

### 桌面服务

`integrated` 的 `news_intel` 支持全市场 `timeline`、补充库 `status` 与 `search`、指定自选股 `sync_sec`。通用 `collect` 由 Python 适配器调用，桌面界面不接收任意抓取地址。来源健康读取 `wire` 的 `read`。Agent 的 `recall` 只返回当前自选股的精简上下文，开启 `search` 后返回选定类型的匹配事实。情报台是最新本机数据视图，不作为历史回测输入。

## 数据字段

`news_intel_event` 的主要字段如下。

| 字段 | 含义 |
| --- | --- |
| `event_id` | 稳定事件 ID，用于幂等写入和策略引用 |
| `canonical_url` | 去掉追踪参数后的规范原文 URL |
| `headline` | 清洗后的标题 |
| `source` | 来源或适配器名称 |
| `published_at` | 发布者提供的发布时间，UTC |
| `first_seen_at` | 本机首次发现时间，UTC |
| `updated_at` | 本地事件最近更新时刻，UTC |
| `summary` | 来源摘要或描述 |
| `content` | 清洗后的正文，可为空 |
| `symbols` | 识别出的股票代码 JSON 数组 |
| `score` | 利好/利空方向，范围 `[-1, 1]` |
| `confidence` | 方向置信度，范围 `[0, 1]` |
| `metadata` | 表单、CIK、原始格式等来源元数据 |
| `raw_payload` | 结构化原文快照，保留审计证据 |

`news_intel_checkpoint` 保存来源游标、ETag、Last-Modified 和更新时间。`news_intel_fts` 在 SQLite 支持 FTS5 时索引标题、摘要、正文和来源。缺少 FTS5 时搜索会回退到结构化 `LIKE` 查询。

## Agent 记忆连接

Agent 记忆层在 `research/integrated/memory.py` 中独立保存事实、状态、关系和观点。新闻事件可作为 `news_event` 事实进入个股记忆，SEC 基本面、财务趋势、宏观状态和宏观敏感度分别进入自己的事实类型。`agent_context.build_context` 以 `available_at` 做 point-in-time 过滤，因此回测不会读取当时尚未发现的新闻或之后修订的基本面。

## 本地验证

在仓库根目录执行。

```sh
PYTHONPATH=. python3 -m unittest discover -s tests/news_intel -q
python3 -m unittest discover -s tests/workbench -p test_intelligence.py -v
PYTHONPATH=. python3 -m unittest -q \
  tests/workbench/test_memory.py tests/workbench/test_memory_pit.py \
  tests/workbench/test_memory_retrieval.py tests/workbench/test_memory_conflicts.py \
  tests/workbench/test_agent_context_memory.py tests/workbench/test_memory_backtest_isolation.py \
  tests/workbench/test_memory_security.py tests/workbench/test_memory_migration.py \
  tests/workbench/test_agent.py
```

桌面打包使用 `bash scripts/package.sh`。部署包包含研究脚本和 WebReader，首次使用需通过 `bash scripts/research.sh` 安装本机 Python 环境。Playwright 浏览器二进制属于可选运行时，需要在本机单独安装并由应用管理，系统不会绕过登录、付费墙、验证码或访问控制。

## 可靠性边界

只访问公开内容。来源拒绝、robots 禁止、429、403、超时和解析错误会被隔离并写入来源健康结果，不会阻断其他来源。事件评分是可解释的规则初筛，不能替代人工复核或交易风控。实时推送在本地进程内完成，跨进程推送仍由现有 Tauri 新闻流负责。
