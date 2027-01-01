# 实时新闻与 Agent 记忆机构级升级

目标是把 Sell the News 升级为面向美股的低延迟金融新闻情报系统，并让 Agent 能够按时点记住个股、公司基本面、宏观环境、事件和自身判断结果。系统需要保留证据链、支持回测复现，并在本地客户端中可观察、可检索和可推送。

## In scope

- 公开来源的异步采集，覆盖 RSS、Atom、Sitemap、普通网页、SEC EDGAR、公司 IR 页面和需要 JavaScript 渲染的公开页面。
- 超时、重试、Retry-After、限速、ETag、Last-Modified、缓存、断点续抓和来源健康监控。
- 正文提取、编码处理、HTML 清洗、URL 规范化、标题去重、正文指纹、近似去重和修订版本链。
- 发布时间、首次发现时间、入库时间、可用时间和呈现时间的统一保存。
- 股票代码、公司、行业、事件类型、方向和重要性识别。
- 原文、结构化事件、SQLite FTS5 检索、事件流推送和研究中心展示。
- 个股事实记忆、基本面状态记忆、宏观环境记忆、Agent 观点记忆和预测结果反馈。
- 单元测试、适配器测试、模拟网页测试、错误恢复测试、集成测试和部署说明。
- 只访问公开内容，遵守 robots.txt，不绕过登录、付费墙、验证码或访问控制。

## Current findings

- `research/wire.py` 已有并发采集、RSS/Atom、SEC EDGAR、缓存、游标、限速、日志和健康接口。
- `research/articles.py` 已有公开 HTTPS 校验、压缩解码、超时边界和正文抽取。
- `research/events.py`、`research/triage.py` 已有事件识别、风险标记和重要性评分。
- `research/integrated/agent.py` 已有 `agent_snap`、`agent_note`、`agent_report` 和 Agent 研究快照。
- `research/integrated/common.py` 已有带 `available` 时间的研究记录和原文哈希。
- 当前动态网页主要使用 Swift WebReader，依赖锁中有 `aiohttp`、`feedparser`、`beautifulsoup4`、`lxml`、`rapidfuzz`、`tenacity` 和 `websockets`，没有 Playwright。
- 当前缺少统一 SourceAdapter 协议、Sitemap 与 IR 一等适配器、FTS5 新闻检索、近似去重集群、持久化事件 outbox 和事实级 Agent 记忆表。

## Implemented baseline

- `research/news_intel/` now contains the stable `NewsEvent` contract, async runtime, scheduler, shared HTTP transport, RSS/Atom, Sitemap/Web, SEC, IR and optional Playwright adapters.
- `content.py`, `scoring.py`, `storage.py`, `publish.py`, `health.py` and `pipeline.py` provide cleaning, canonicalization, conservative near-duplicate handling, SQLite/FTS5 persistence, checkpoints, publication and source monitoring.
- `research/integrated/news_intel.py` exposes status, search and public-source collection through the existing Tauri integrated research command.
- `research/integrated/memory.py` and its companion modules provide point-in-time facts, fundamental trends, macro states, news memories, relation graphs, conflict handling, prediction feedback, AgentContext and replay isolation.
- `docs/news-intel.md` and `docs/agent-memory.md` document architecture, fields, deployment and limits.

## Proposed architecture

### News intelligence

在 `research/news_intel/` 建立独立子系统，保留旧 `wire` API 兼容层。

- `models.py` 定义 Source、RawDocument、NormalizedDocument、NewsEvent、EntityLink、Checkpoint 和 DeliveryEvent。
- `runtime.py`、`scheduler.py`、`transport.py` 负责异步任务、并发、取消、重试和生命周期。
- `rate_limit.py`、`retry.py`、`cache.py`、`checkpoint.py` 负责可靠抓取。
- `adapters/` 提供 RSS、Atom、Sitemap、Web、SEC EDGAR、静态 IR 和 Playwright IR 适配器。
- `normalize.py`、`extract.py`、`dedup.py`、`entities.py`、`events.py`、`scoring.py` 负责结构化处理。
- `storage.py`、`search.py`、`publish.py`、`health.py` 负责持久化、全文检索、推送和监控。

处理链路为发现、抓取、缓存、规范化、正文提取、去重、实体识别、事件识别、评分、持久化、推送和策略消费。

### Agent memory

记忆采用事实、状态、观点三层结构。

- `memory_fact` 保存带 `available_at`、来源和内容哈希的原子事实。
- `memory_state` 保存个股、行业和宏观的时点状态。
- `memory_episode` 保存 Agent 的观点、证据、失效条件和预测结果。
- `memory_link` 保存个股与行业、宏观因子和事件的关系。
- `memory_fts` 提供结构化过滤和全文召回。

Agent 每次研判生成 `AgentContext`，包含个股画像、基本面趋势、宏观环境、近期事件、主动观点、冲突证据和待验证问题。回测只允许读取 `available_at` 不晚于模拟时点的记忆版本。

## Agent waves

计划使用 10 个新闻专家和 20 个记忆专家，采用四槽位接力执行。每个任务拥有独立文件边界、测试职责和验收证据，避免多个代理同时覆盖同一核心模块。

新闻任务覆盖架构契约、异步运行时、HTTP 传输、RSS/Atom、Sitemap/Web、SEC、IR、Playwright、正文去重、事件评分和监控验收。

记忆任务覆盖事实模型、PIT 版本、基本面抽取、宏观状态、事件记忆、个股画像、关系图、检索排序、观点生命周期、预测反馈、FTS、AgentContext、研究中心 UI、回测隔离、性能、安全、测试、迁移、部署和最终集成。

## Verification

- 每个适配器使用本地 fixture 测试正常响应、编码、重定向、空响应、403、429、超时和恢复。
- 新闻数据测试 URL、标题、正文、SimHash、修订版本和首次发现时间。
- 记忆测试事实覆盖、矛盾处理、过期、来源引用和时点隔离。
- 回放测试证明未来新闻、修订数据和当前记忆不会进入历史回测。
- 集成测试覆盖采集、存储、FTS、推送和客户端状态。
- 打包后验证 Tauri 命令、研究环境、签名、进程启动和界面状态。

## Open questions

- 是否把北京时间 8:00 解释为即将到来的当天 8:00，并在此之前持续运行接力任务。
- Playwright 浏览器运行时采用应用内打包，还是作为可选本地依赖安装。
