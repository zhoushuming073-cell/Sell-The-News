# Backtest Lab 0.4.1 金融计算审计

2026-12-26 · Apple Silicon 原生进程 · 仅本机历史回测

**结论**　审计发现了前视、资金可用时间、仓位约束与记录准确性问题，已修复并更新安装包。本次同数据、同信号、同成交规则的五组比较中，两个引擎独立生成的 88 笔成交均一致。账户权益存在可解释的股息精度差异。归一股息精度后，5,015 个日末权益均在 0.000001 美元容差内。这是针对所列样例和假设的工程审计，不保证所有策略或市场事件无误。

> 历史说明。以下文件名和复现命令指 0.4.x 版本，旧引擎与专用测试已随 0.4.2 源码归档。0.5.0 见[迁移记录](lean-migration.md)。

## 已修正项目

| 问题与影响 | 修正与证据 |
|---|---|
| 拆股复权在除息日开盘前读取当日收盘价比，造成前视和价格舍入误差 | 使用前一交易日原始量与复权量之比，由前收盘校验。前一日缺数、重复或比例异常时，若涉及持仓或基准则停止，避免静默漏计。2024-03-05 NVDA 原价每股 0.04，复权每股 0.004，10 股原价与 100 股复权均记 0.40 |
| 旧版将尚未发放的股息当作购买力 | 默认除息确认权益、发放日转可用现金，缺日期保持应收。新开仓不享当日股息，除息日卖出保留权益。可选除息日立即可用，方便与 LEAN 比较 |
| 除息、拆股同日的金额可能随行动 ID 排序变化 | 统一先按隔夜股数计息，再拆股。库中有 16 个同代码同日同时出现现金股息和拆股的组合。单位按拆股前每股处理，审计页提示需核对个别公告。原价在途股数、触发价和风控参考价同步换算 |
| 未成交卖单可能提前腾出总仓位。例如上限 50%，已有 500 美元仓位，限价卖单未触发，仍有 500 美元现金可买另一只 | 按信号日估值二次校验已释放额度。收盘卖出不能支持开盘买入，未知日内顺序不允许提前动用卖款或额度。跳空不重算订单股数 |
| 缺失或零量日仍可能按旧价加仓 | 拒绝信号日无可交易行情的新增敞口。旧持仓沿用估值并允许退出请求。未触价 DAY 单的失效事件放在成交处理之后 |
| 费用滑点下记录的仓位偏大、区间退出遗漏当日开盘的有利或不利变化 | 用成交参考市值除以计费后的权益记录买入批次占比。区间退出纳入已知开盘，仍不把未知先后的全天极值计入已平仓批次 |
| 可变因子对象能在后续回调改写历史决策 | 每个交易日复制策略请求及候选快照。未来追加同一数组不再改变过往记录 |
| 低波动基准方差被固定阈值当成零 | 按实际非零样本方差求 Beta。低振幅同序列验证 Beta=1。资金利用率单列持仓市值，未到账股息不计作持仓 |

修复代码见 [account.py](../lab/account.py)、[engine.py](../lab/engine.py)、[feed.py](../lab/feed.py)、[metrics.py](../lab/metrics.py) 和 [新增反例](../tests/lab/test_finance_audit.py)。

## 原生 LEAN 对账

项目私有目录 .tools/lean 内安装 .NET SDK 10.0.405 arm64，编译上游启动器，引用 [QuantConnect.Lean.Engine 2.5.18356](https://www.nuget.org/packages/QuantConnect.Lean.Engine/2.5.18356) 及同版消息和任务队列包。上游版本锁定为 [78ec670f](https://github.com/QuantConnect/Lean/tree/78ec670f01303b9c2d6724b06af1033e3ceabbb3)。已升级审计环境中有警告的传递依赖，最终编译 0 警告、0 错误。回测进程使用 macOS sandbox-exec 禁止联网，没有使用云端账户、Docker、实盘经纪商或用户密钥。SDK 和 LEAN 不装入客户端。

以相同的本地 raw 日线、现金股息和拆股记录生成 LEAN 标准 equity 日线 ZIP、map 和 factor 文件。每个标的额外写入 2021 年最后两个交易日作为文件边界，策略从 2022 年开始，无预热。两只固定证券在测试段使用恒定代码映射。LEAN 记录了市场时间文件名回退，实际读取该提交的 market-hours-database.json。五个案例均验证日期与源表逐日一致，没有使用小时线补值。

独立 [C# 策略](../audit/lean/IndependentAlgorithm.cs) 用 QCAlgorithm 订阅日线、计算信号并提交 MarketOnOpenOrder，成交、拆股、分红和组合更新由 LEAN 执行。没有将客户端订单或净值作为 LEAN 输入。[LEAN 股票成交模型](https://github.com/QuantConnect/Lean/blob/78ec670f01303b9c2d6724b06af1033e3ceabbb3/Common/Orders/Fills/EquityFillModel.cs) [公司行动文档](https://www.quantconnect.com/docs/v2/writing-algorithms/securities/asset-classes/us-equity/corporate-actions)

区间 2022-01-01 至 2025-12-31，各 1,003 个交易日，初始 100,000 USD，整股，无杠杆敞口，T 收盘锁量，下一交易日开盘成交，立即结算、零滑点，除指定 1 美元费用案例外均为零佣金。对账时两边按除息日入账，另测默认发放日模式。双均线 10 / 40、目标 90%，箱体 20 日、阈值 0.15 / 0.60、目标 80%，买入持有目标 95%。

| 场景 | 成交数 | DailyCash 期末 | LEAN 期末 | LEAN 减客户端 USD |
|---|---:|---:|---:|---:|
| SPY 双均线 | 23 | 133625.422527 | 133625.445000 | +0.022473 |
| SPY 双均线每单 1 美元 | 23 | 133602.422527 | 133602.445000 | +0.022473 |
| SPY 箱体 | 40 | 96781.490756 | 96784.735000 | +3.244244 |
| SPY 买入持有 | 1 | 145540.130284 | 145543.960000 | +3.829716 |
| NVDA 买入持有 | 1 | 592436.350000 | 592436.350000 | 0 |

**逐笔差额**　[成交表](audit/fills.csv)列出信号日、成交日、两套股数、成交价、佣金和成交后现金。首次双均线交易 2022-03-25 发信号，03-28 开盘以 452.06 买入 198 股，零费时两边余 10492.12。2022-12-16 持有 215 股，源表每股股息 1.7814，LEAN 为 1.78，当日差额 −0.301 美元。此后差额为每次股息差乘隔夜股数的累计值。LEAN 的默认分红精度是两位小数。[Dividend.cs](https://github.com/QuantConnect/Lean/blob/78ec670f01303b9c2d6724b06af1033e3ceabbb3/Common/Data/Market/Dividend.cs)

[80 次现金股息](audit/dividends.csv)包含空仓日。独立 Decimal 账本由 LEAN 成交、原价收盘及原始公司行动构建。每日对比源精度和两位小数两个版本。扣除股息差后的最大日末残差为 0.0000000001 美元。刻意保留原始精度，避免把每股舍入误差带回正式研究。NVDA 在 2024-06-07 持有 315 股，06-10 每 1 股拆为 10 股后持有 3,150 股，06-11 按 3,150 股确认每股 0.01 股息。

## 绩效指标复核

[汇总及指标](audit/reconciliation.json)和[每日账户](audit/daily.csv)可直接复核。按各自定义检查，未用统一的数值强行代替两个框架的原生统计。

- DailyCash 按 1,003 个交易日、年化 252、无风险 0、样本标准差计算 Sharpe，首日收益为 0。独立 Decimal 重算 23 个汇总字段，包括回撤、CAGR、Alpha、Beta、下行风险、交易质量、利用率和双边换手。五组均在容差内，空值单独检查。基准用各自标的，原价加公司行动复合。
- LEAN 本次采用常数基准，避免引入不存在的小时行情。其原生 Alpha/Beta 不用于比较。由其返回的日历日 Return 序列跳过前两个样本后得到 1,460 个收益率，包含非交易日。年化分子为 (1 + 日均收益)^252 − 1。负收益子集的样本标准差用于 Sortino，DailyCash 则用所有交易日相对零目标的下行均方根。对五组分别重算 LEAN 的 Sharpe、Sortino、年化标准差，均与其展示精度一致。[StatisticsBuilder.cs](https://github.com/QuantConnect/Lean/blob/78ec670f01303b9c2d6724b06af1033e3ceabbb3/Common/Statistics/StatisticsBuilder.cs) [Statistics.cs](https://github.com/QuantConnect/Lean/blob/78ec670f01303b9c2d6724b06af1033e3ceabbb3/Common/Statistics/Statistics.cs)
- 以零费双均线为例，DailyCash Sharpe 为 0.799929，LEAN 重算 0.680752、展示 0.681。CAGR 分别为 7.555% 左右与 7.512%，前者按交易日计年，后者按经过的自然日 / 365。[PortfolioStatistics.cs](https://github.com/QuantConnect/Lean/blob/78ec670f01303b9c2d6724b06af1033e3ceabbb3/Common/Statistics/PortfolioStatistics.cs)

## 反例与安装验收

- [前视检查](audit/prefix-test.txt)对六个内置策略分别从第 83、271、611、835 个交易日之后改写全部未来 OHLCV、移除未来公司行动、改变未来基准。24 次对照中，分界日前的订单事件、策略决策和账户一致。另用同一经济股数检查 NVDA 的三种原始 / 复权口径。全复权无二次分红拆股。供应商复权价经过取整，无法保证不同口径等额投资完全重合。
- 25 个 Python 用例、4 个前端模型测试、4 个常规 Rust 测试通过。重新执行 Rust 发行包集成测试，在单独的临时库完成 24 次运行、10,694 个日末账户检查和取消、失败回传测试。[发行包日志](audit/acceptance.log)
- 安装目录的 0.4.1 通过 codesign 深度严格验证。窗口实际运行默认股息模式的双均线，Run 前缀 df0f44e3。2025-12-31 持仓 120017.92、可用现金 13256.669759、应收股息 350.832768，合计 133625.422527。原来的 27 条记录、快照和策略版本逐表与备份比较，无旧行丢失或被覆盖，SQLite 完整性检查正常。

## 适用边界与复现

直接跨引擎验证限于上述原价单标的日线开盘单。组合、限价、保护单、零量、资金不足和同日双触发使用构造反例，不能据此认定与 LEAN 所有成交模型相同。日线无法确定分钟路径、真实竞价流动性或交易所暂停时点。供应商回溯调整、复用代码、历史成分、退市及复杂公司行动仍需单独审查。信号回调的正常 API 只提供已到达的行情，能直接读取已授权文件的第三方代码仍可能绕过时间约束。只运行可信策略。

在工程根目录执行以下命令。首次取 SDK 和官方依赖需联网。脚本不上传行情。对账使用固定测试日期和本机配置的数据源。

```bash
bash scripts/engine.sh
bash audit/native.sh
.tools/dev/runtime/bin/python3.13 -IB audit/reconcile.py
.tools/dev/runtime/bin/python3.13 -IB audit/causality.py
.tools/dev/runtime/bin/python3.13 -IB -m unittest discover -s tests/lab
```

若需直接核验已安装包，把 AUDIT_LAB 环境变量设为应用内 Contents/Resources/Backtest/lab。审计引擎与 SDK 留在项目 .tools/lean，约 1 GB。正式客户端不调用 LEAN，原生环境只供独立验证。
