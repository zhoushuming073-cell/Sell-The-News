# Sell the News for Mac · 2.6.0

[1.8 与 1.9 冻结模型、权重校验与推理](channels/models/README.md)

按 ⌘4 查看 1.8、1.9 的原始信号，做每日盲评或复核历史买点。按 ⌘2 使用「策略搭建」，从信号字典生成本机 LEAN 回测。详见[反转与回测使用说明](docs/reversal/2.6.md)。旧版研究室的说明和历史结果保留作参考。

行情、研究、回测和反转会先显示可用内容。需要等待的数据在各自区域补齐。历史回放按 ← 或 → 时，当前图表保留到下一组 K 线就绪，再与回放时间一起更新。自选报价按对应截止时间单独更新。详见[分区加载与回放验收](docs/progressive-loading.md)。

在「研究 → 宏观经济 → 宏观环境」或 ⌘K 搜索「宏观环境」，查看黄金、10 年美债收益率、美元指数指示价及六币估算。可在同一页复核周期判断、20 组重点监测、市场与行业、盈利与估值。详见[模型与数据说明](docs/macro-environment.md)及[逐月回放验收](docs/macro-validation-250.md)。

[行情页最近成交](docs/market-live.md)按当前股票和列表可见范围更新。[宏观报价](docs/macro-fx-live.md)分别标明推送、快照、日值、缓存和休市。点击报价可核对来源和观测时间。黄金可选择盘中 CFD 指示价或约每 30 秒核对的现货参考价，[美债收益率](docs/macro-treasury.md)取每日曲线。价格变化时只有变动的数位上下滚动，可看[模拟报价动效](audit/v250/rolling-price-demo.gif)。

顶栏的四个工作区分别对应 ⌘1 行情、⌘2 回测、⌘3 研究、⌘4 反转。⌘K 搜索代码和功能。窄窗口的侧栏使用图标，悬停可查看名称。详见[工作区与交互验收说明](docs/desktop-240.md)。

[对话 Agent 与 24 项工具接口](docs/dialog-agent.md) · [模型任务分配](docs/ai-routing.md#指定模型) · [智能研究使用说明](docs/desk.md) · [2B 与 9B 调度](docs/ai-routing.md) · [公司档案与证据口径](docs/evidence-desk.md) · [事件与回测](docs/catalyst-lab.md) · [2.0.0 验收记录](docs/validation-200.md)

[新闻情报与来源健康](docs/news-intel.md) · [个股记忆](docs/agent-memory.md)

按 ⌘3 打开研究中心，选择「新闻情报」。在「事件时间线」点击标题核对时间与原文，在「个股记忆」检索快照、笔记、新闻与财报，在「来源健康」检查异常任务与补抓。普通自动解读在左下角「模型管理 → 任务分配」设置，标题快译由「智能研究 → 对话 Agent → 偏好与快译」单独管理。

[1.4.0 日线形态与前瞻跟踪](docs/reversal/daily.md) · [反转研究室](docs/reversal/README.md) · [实测结果](docs/reversal/results.md) · [验收记录](docs/reversal/checklist.md)

[1.3.0 自选股事件、估值及前瞻配对验证](docs/validation-130.md)

[1.2.0 审计与实测](docs/validation-120.md) · [渠道能力矩阵](audit/v120/matrix.csv) · [复现及人工标注](audit/v120/README.md)

在「自选跟踪」查看个股评分、预测复盘与波段研究，进入「跟踪设置」管理逐股动态权重。公司估值、一致预期与同行比较归入「公司研究」。盘前情绪归入「宏观经济」。单日信号、事件复盘与因子选股归入「量化研究」。[预测复盘与逐股权重](docs/validation-110.md) · [Agent 基础功能](docs/validation-100.md) · [研究工具说明](docs/validation-011.md) · [独立接口](docs/research-api.md)

研究中心新增客户端内新闻阅读、财报研究工作台、带 SEC 引文的企业记忆，以及[宏观研究中心](docs/research.md#宏观经济和发布日历)的 12 组 121 条预设、事件预期差、利率曲线、ALFRED 版本、周期判断与跨资产研究。

按 ⌘3 进入[研究中心](docs/research.md)，可用实时新闻、SEC 财报、FRED、Qlib + LightGBM、NetworkX 和 Ollama。打开客户端会在后台启动 Ollama，已运行时直接复用。新闻随应用启动，可在新闻页暂停。本机 Qwen3.5 的 2B 与 9B 可按任务分配。详见[自动解读](docs/research.md#自选股自动解读)。在「原文」中点「用此原文解读」，即可让本机模型直接处理当前阅读的正文。优先使用通过检查的供应商正文，阅读器和本机解读共用读取结果。收到 HTTP 403 后停止自动访问该页面。网页链接统一使用内置浏览器，可点「导入可见正文」把文字带回客户端。研究功能使用独立的本机运行环境。

在 Finder 按 ⇧⌘G，输入 `~/Applications`，双击 **Sell the News.app**。首次按本机约定查找 `~/QuantData/US_Equities`，找不到时点「选择行情目录」。读取既有历史行情和 LEAN 回测无需 API 密钥。自动同步沿用已配置的本机行情服务和 Alpaca 权限，详见[同步与快照](docs/minutes.md#自动同步与快照)。

## 分钟行情

点「5分」查看纽约时间的常规交易时段。旁边的箭头可切至 15、30、60 分钟，时段菜单可加入盘前盘后。按 ← → 逐根回放前，在「历史回放」设置截止时间。分钟线使用未复权价格。查看[分钟数据与 SPY 验收](docs/minutes.md)。

## Backtest Lab

新任务统一使用原生 QuantConnect LEAN 2.5.18356。见 [0.5.0 迁移与 SPY 验收](docs/lean-migration.md)。[0.4.1 审计](docs/financial-audit.md) 作为历史记录保留。

按 ⌘2 打开「策略搭建」，⌘1 返回行情。可直接选择已保存策略，也可以打开「策略库」编辑模板。首选未复权日线，运行前核对代码、成本和股票池。已完成的结果在「任务记录」，含归档的 Walk-forward 可从「参数实验」选择。实验室使用同一行情目录，额外只读 calendar、corporate_actions 和 security_master，结果写入应用支持目录内的 Lab/lab.sqlite。

- [策略编写、导入和参数实验](docs/strategy.md)
- [架构、成交规则、偏差和指标公式](docs/engine.md)
- [Backtest Lab 验收与实际运行结果](docs/backtest-report.md)
- 开发时先执行 `bash scripts/engine.sh` 准备 .tools/dev，修改 Python 后再执行一次同步。发行版内置 CPython 3.13.18 与 DuckDB 1.5.6。首次构建需有 python3 与 pip 引导 uv，版本见 scripts/runtime.sh。仅运行单次 SPY 发行验收使用 `bash scripts/verify.sh`。

## 日常操作

- 任意工作区按 ⌘K 输入证券代码或功能名称，↑ ↓ 选中，回车打开，Esc 关闭。点星标增删自选。自选栏可切换日收盘和延迟成交快照，悬停查看成交时间及对比日期。历史回放只显示历史行情。
- 「日线 / 周线 / 月线」切换周期。标题显示该周期最后一根与前一根的收盘变化。图表悬停查看 OHLCV，点按 MA5、MA20、MA60 显示或隐藏均线。滚轮缩放、拖动平移。向左按 200 根分批加载，均线历史不足留空。
- 点击图表旁的「回放」设置截止日，或右键单根日线指定日期。方向键在常规模式切换自选，回放时按所选周期逐根移动。日线跳过无记录日，周月按实际交易日聚合。周中、月中只计入已到日期，向前一步先完成当前未结束的周期。退出或重开回到最新记录。
- 底栏数据日期或右上角齿轮可打开设置。展开「行情覆盖与质量检查」后才开始查询异常和重复。可切换涨跌色、切换路径。支持选 QuantData、US_Equities 或 parquet。本机行情服务发布并核验后自动刷新，回放期间等退出后刷新。自定义目录需手动刷新。原目录不可用时重新选目录。

## 读取边界

分钟线只读同一目录的 `parquet/intraday_5m/year=YYYY/bucket=N/bars.parquet`。日线只读 `parquet/daily_bars_{raw,split,all}/year=YYYY/data_N.parquet`。依赖现有下载器字段 symbol、trade_date（DATE）、OHLCV、feed、adjustment、ingested_at。内存 DuckDB 直接读取正式分区，绑定路径、代码和日期。避免符号链接与含通配符的路径。检测暂存发布目录及文件标识、大小和修改时间的变化，发现变更则拒绝混读。行情截止日只取 trade_date。设置、自选和目录存在 `~/Library/Application Support/com.sellthenews.desktop/`。

默认未复权，拆股复权与全复权使用各自原表 OHLCV。无效价格、负成交量、缺失 OHLCV 跳过，零成交量保留。同日多条按入库时间取最新有效记录，同时间按来源和 OHLCV 确定顺序。日线截断后再按周一开始的自然周或自然月分组，首开、最高、最低、末收、量合计，以实际末日标识。没有逐日应到名单，完整度未知。复权序列可能包含后续企业行动，当前代码集合含退市、后上市及复用代码，回放不保证消除前视或幸存者偏差。

## 重新构建

本机在项目根目录执行 `bash scripts/rebuild.sh`。脚本运行 npm ci、前端及 Rust 测试、类型检查、Vite 构建、Tauri 打包、arm64 瘦身和本地签名。输出 `src-tauri/target/release/bundle/macos/Sell the News.app`，不会覆盖安装版。全新环境需要 Apple Silicon、Xcode 命令行工具、Rust stable、Node 24 与 npm，首次取依赖需要网络。保留 package-lock.json 和 src-tauri/Cargo.lock。应用运行不需要构建工具。

图表采用 TradingView Lightweight Charts™，见 [TradingView](https://www.tradingview.com/)、[NOTICE](public/NOTICE)、[Apache 2.0](public/Apache-2.0.txt) 与[依赖许可](public/ThirdParty.txt)。测试方法和限制见[验收记录](docs/verification.md)。
