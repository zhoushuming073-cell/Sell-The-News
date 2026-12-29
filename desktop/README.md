# Sell the News for Mac · 0.6.0

这个目录包含 Apple Silicon 版客户端源码。首次使用请先按[重新构建](#重新构建)准备环境，在仓库根目录执行以下命令。

```sh
cd desktop
bash scripts/rebuild.sh
```

构建完成后，打开 `src-tauri/target/release/bundle/macos/Sell the News.app`。行情数据需要自行准备，目录结构见[读取边界](#读取边界)。本版本读取本地历史行情。

如果已将应用安装到个人应用程序目录，在 Finder 按 ⇧⌘G，输入 `~/Applications`，双击 **Sell the News.app**。首次按本机约定查找 `~/QuantData/US_Equities`，找不到时点「选择行情目录」。无需后台服务或 API 密钥。

## 研究工作台 · ⌘3

[五项研究集成、安装、运行证据和限制](docs/workbench.md)。可选 Python 3.12 环境通过 `bash scripts/install-research.sh` 单独安装。在「数据与模型」初始化各数据源。原有回测解释器与申报缓存互相隔离。

## 分钟行情

点「5分」查看纽约时间的常规交易时段。旁边的箭头可切至 15、30、60 分钟，时段菜单可加入盘前盘后。按 ← → 逐根回放前，在「历史回放」设置截止时间。分钟线使用未复权价格。查看[分钟数据与 SPY 验收](docs/minutes.md)。

## Backtest Lab

新任务统一使用原生 QuantConnect LEAN 2.5.18356。见 [0.5.0 迁移与 SPY 验收](docs/lean-migration.md)。[0.4.1 审计](docs/financial-audit.md) 作为历史记录保留。

按 ⌘2 或点击「回测实验室」进入，⌘1 返回行情。打开「策略管理」选模板，点「配置回测」。首选未复权日线，运行前核对代码、成本和股票池。已完成的结果在「任务记录」，含归档的 Walk-forward 可从「参数实验」选择。实验室使用同一行情目录，额外只读 calendar、corporate_actions 和 security_master，结果写入应用支持目录内的 Lab/lab.sqlite。

- [策略编写、导入和参数实验](docs/strategy.md)
- [架构、成交规则、偏差和指标公式](docs/engine.md)
- [Backtest Lab 验收与实际运行结果](docs/backtest-report.md)
- 开发时先执行 `bash scripts/engine.sh` 准备 .tools/dev，修改 Python 后再执行一次同步。发行版内置 CPython 3.13.18 与 DuckDB 1.5.6。首次构建需有 python3 与 pip 引导 uv，版本见 scripts/runtime.sh。仅运行单次 SPY 发行验收使用 `bash scripts/verify.sh`。

## 日常操作

- ⌘K 输入证券代码，↑ ↓ 选中，回车打开，Esc 关闭。点星标增删自选。自选栏为截至当前日期的日收盘和单日涨跌幅，悬停可见实际记录日。初始提供 8 个可移除的常用代码，报价均来自本地。
- 「日 / 周 / 月」切换周期。标题显示该周期最后一根与前一根的收盘变化。图表悬停查看 OHLCV，勾选 MA5、MA20、MA60。滚轮缩放、拖动平移、重置回到末端。向左按 200 根分批加载，均线历史不足留空。
- 「历史回放」设置截止日。方向键在常规模式切换自选，回放时按所选周期逐根移动。日线跳过无记录日，周月按实际交易日聚合。周中、月中只计入已到日期，向前一步先完成当前未结束的周期。退出或重开回到最新记录。
- 右上角数据日期或齿轮可检查覆盖、异常与重复、切换涨跌色、切换路径。支持选 QuantData、US_Equities 或 parquet。下载器完成后点「刷新」。提示更新中时等待发布完成再重试。原目录不可用时重新选目录。

## 读取边界

分钟线只读同一目录的 `parquet/intraday_5m/year=YYYY/bucket=N/bars.parquet`。日线只读 `parquet/daily_bars_{raw,split,all}/year=YYYY/data_N.parquet`。依赖现有下载器字段 symbol、trade_date（DATE）、OHLCV、feed、adjustment、ingested_at。内存 DuckDB 直接读取正式分区，绑定路径、代码和日期。避免符号链接与含通配符的路径。检测暂存发布目录及文件标识、大小和修改时间的变化，发现变更则拒绝混读。行情截止日只取 trade_date。设置、自选和目录存在 `~/Library/Application Support/com.sellthenews.desktop/`。

默认未复权，拆股复权与全复权使用各自原表 OHLCV。无效价格、负成交量、缺失 OHLCV 跳过，零成交量保留。同日多条按入库时间取最新有效记录，同时间按来源和 OHLCV 确定顺序。日线截断后再按周一开始的自然周或自然月分组，首开、最高、最低、末收、量合计，以实际末日标识。没有逐日应到名单，完整度未知。复权序列可能包含后续企业行动，当前代码集合含退市、后上市及复用代码，回放不保证消除前视或幸存者偏差。

## 重新构建

本机在项目根目录执行 `bash scripts/rebuild.sh`。脚本运行 npm ci、前端及 Rust 测试、类型检查、Vite 构建、Tauri 打包、arm64 瘦身和本地签名。输出 `src-tauri/target/release/bundle/macos/Sell the News.app`，不会覆盖安装版。全新环境需要 Apple Silicon、Xcode 命令行工具、Rust stable、Node 24 与 npm，首次取依赖需要网络。保留 package-lock.json 和 src-tauri/Cargo.lock。应用运行不需要构建工具。

图表采用 TradingView Lightweight Charts™，见 [TradingView](https://www.tradingview.com/)、[NOTICE](public/NOTICE)、[Apache 2.0](public/Apache-2.0.txt) 与[依赖许可](public/ThirdParty.txt)。测试方法和限制见[验收记录](docs/verification.md)。
