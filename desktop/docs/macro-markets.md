# 市场广度、风格与宏观敏感度

## 阅读顺序

在研究中心的「宏观环境」中进入「市场与行业」。先看等权相对表现和参与度，再从主要指数、11 个行业或风格比值中选择参照。点指数或行业 ETF 代码可以查看对应敏感度。也可以输入本机已有的股票代码，选择 63、126 或 252 个交易日，点「重新估计」。

- 等权指数与市值加权指数的差异提供集中度线索。[标普道琼斯指数的说明](https://www.spglobal.com/spdji/en/education/article/sp-500-equal-weight-index-faq/)介绍了权重与再平衡。客户端使用 [RSP](https://www.invesco.com/us/en/financial-products/etfs/invesco-sp-500-equal-weight-etf.html) 和 SPY 的全复权价格比，仍会受到基金费率及跟踪误差影响。
- 参与度覆盖本机有成交的证券，含 ETF 等品种。分母随本地覆盖、上市时间、停牌和交易量变化。它与标普 500 成分股、NYSE 全部股票等口径不同。
- 风格比值包括等权、小盘、纳指、科技、可选消费、金融、半导体、价值、动量、质量及低波动。每种比值都是代理量。例如 QQQ 跟踪纳斯达克 100，同时带有行业与上市地偏好。
- 11 个板块以 XLK、XLC、XLY、XLP、XLF、XLI、XLE、XLB、XLV、XLU、XLRE 代表。按 20 个交易日相对 SPY 的变化降序排列，无共同观测的项排在最后。上涨行业数只统计有完整首尾报价的行业。
- [Cboe 的 VIX 说明](https://www.cboe.com/tradable_products/vix/faqs)解释了 VIX 采用未来约 30 天的期权隐含波动口径。对照项取 SPY 过去 20 个交易日对数收益的样本标准差，乘以 √252 再转为百分数。二者方向和期限不同，差值为近似波动落差，不能直接当成可交易的波动率溢价。

## 现货与利率的 ETF 对照

在宏观环境首屏展开黄金、美债或美元指数，可以参考本机 ETF 的交易日走势。对照价格以美元每份计量。现货、指数、收益率和 ETF 各有独立单位及交易时段，任何缺值均保留原位。

| 交易代码 | 对照对象 | 解读限制 |
| --- | --- | --- |
| [GLD](https://www.ssga.com/us/en/individual/etfs/spdr-gold-shares-gld) | 黄金信托 | 每份的基金价格与每盎司金价有单位差异，另有费用和跟踪误差。 |
| [IEF](https://www.ishares.com/us/products/239456/ishares-7-10-year-treasury-bond-etf) | 7 至 10 年美债 | 全复权表现受久期及利息分配影响，不能当作 10 年期美债收益率。 |
| [UUP](https://www.invesco.com/us/en/financial-products/etfs/invesco-db-us-dollar-index-bullish-fund.html) | 美元指数期货 | 收益受期货滚动、抵押品利息和费用影响，与外汇即期指数有差异。 |
| [TLT](https://www.ishares.com/us/products/239454/ishares-20-plus-year-treasury-bond-etf) | 20 年以上美债 | 用于比较长期利率敏感性。 |
| [SGOV](https://www.ishares.com/us/products/314116/sgov) | 0 至 3 个月美债 | 用于比较短债总回报。上市前没有数据。 |

## 时点与修订

行情由桌面端传入已核准的全复权日线分区与美国交易日历。美东当天 16 时 15 分之前只取前一日及以前的日线。提前收市日同样采用这个保守边界。所有 ETF 切片以最后有效 SPY 交易日为锚，晚于截止日的交易日排除，已滞后超过一周时提示。

全复权日线使用本机**当前版本**，可能包含事后复权、补录及价格修订。历史画面属于事后描述性重建，不能直接送入要求严格时点数据的收益回测。ETF 与个股先过滤无效 OHLC、非正成交量和非全复权行，再按入库时间选择最新有效记录。市场广度按具体窗口排除重复日，避免重复行抵消缺失的交易日。历史样本不依赖今天的活跃名单。行情源自身的退市、换代码及历史覆盖偏差仍可能存在。

宏观值来自 [ALFRED](https://alfred.stlouisfed.org/help) 的日级版本区间。只纳入观测日不晚于截止日、且版本区间包含截止日的数值，撤回值作缺失。整个滚动图采用**同一个查询截止日**的宏观版本。在每个历史窗口结束日之后发布的修订可能体现在曲线上。来源面板列示各序列在该截面的最后观测、对应版本、查询范围及最近核对日期。所选日期超出档案范围时不借用最新值。

## 统计口径

| 项目 | 计算与限制 |
| --- | --- |
| 区间收益 | 交易日历固定间隔的两端价格比减一。比值变化使用分子收益因子除以分母收益因子后减一。缺少任一端即留空。 |
| 涨跌家数 | 比较相邻两个交易日的收盘。平盘计入分母，涨跌家数分别列示。 |
| 涨跌家数线 | 最近 20 个交易日从零累加每日上涨家数减下跌家数。单位为家次，同一只证券可能多次计入。任一日没有可比样本时暂停。若累计方向与同期 SPY 收益方向相反，提示背离。 |
| 上涨成交量 | 当日上涨证券成交量除以全部可比证券的当日成交量。 |
| 20 / 50 / 200 日均线 | 每个窗口单独统计有效样本，含当天，只有当日收盘严格高于均线才算站上。 |
| 新高与新低 | 252 个交易日内当日收盘严格高于前 251 日最高收盘或低于最低收盘。 |
| 波动落差 | [VIXCLS](https://fred.stlouisfed.org/series/VIXCLS) 减同日 SPY 的年化已实现波动。VIX 落后超过 5 个交易日或 21 个收盘有缺失时留空。 |

## 条件敏感度

[AQR 的宏观敏感度研究](https://www.aqr.com/insights/research/journal-article/exploring-macroeconomic-sensitivities)提供了按宏观变量分析风险暴露的思路。这里用日级共同样本估计以下五项对标的同期日收益的条件关联，各斜率只解释对应变量的边际变化。

| 变量 | 界面中的变动量 |
| --- | --- |
| 标普 500 代理 SPY | 日简单收益增加 1 个百分点。若标的本身是 SPY，删除这一项。 |
| [DFII10 实际利率](https://fred.stlouisfed.org/series/DFII10) | 上升 10 个基点。 |
| [BAMLH0A0HYM2 高收益债 OAS](https://fred.stlouisfed.org/series/BAMLH0A0HYM2) | 走阔 10 个基点。 |
| [DTWEXBGS 广义美元](https://fred.stlouisfed.org/series/DTWEXBGS) | 日简单收益增加 1 个百分点。 |
| [DCOILWTICO 西得州原油](https://fred.stlouisfed.org/series/DCOILWTICO) | 日简单收益增加 1 个百分点。 |

斜率单位为标的日收益的百分点。采用带截距的 [Huber M 估计](https://doi.org/10.1214/aoms/1177703732)，在窗口内标准化解释变量，用残差中位绝对偏差估计尺度，以 1.345 倍尺度为截断点，迭代完成后还原单位。区间使用 [Newey 与 West 的异方差和自相关一致协方差思路](https://www.nber.org/papers/t0055)，对截断得分应用 Bartlett 核与 5 期滞后，给出斜率上下 1.96 个标准误的近似区间。区间未调整多重比较和尺度估计误差。极端解释变量、遗漏变量与状态转移均可能改变估计。

每组数据要求证券和全部因子在相邻的两个交易日都有有效值。跳过相隔超过 5 个日历日的数据。缺失不会跨期做差、补零或延长窗口。函数以最近完整样本为终点，若距离市场收盘日超过 14 天则暂停。完整样本比例至少 80%，并且窗口有足够的日历长度。设计矩阵条件数过高、常数变量或迭代失败均停止估计。最多展示 7 个重叠窗口，每次移动 21 个交易日。这些是客户端的诊断设置，没有预设行业利好或利空。

## 接口和测试

桌面端调用宏观实验室的 macroMarkets 分支。调用方提供可选 symbol、window 和 asof，默认使用 QQQ、126 个交易日和美东当前日期。only 设为 pulse 时只读取 SPY 与 RSP，用于核心监测。设为 fit 时只重算敏感度。设为 proxies 时只读取 SPY 交易日锚点与上表五项全复权行情，跳过全市场扫描、宏观版本和回归。完整查询在内存中完成，无需配置额外凭据。

| 返回字段 | 内容 |
| --- | --- |
| items | ETF 对照项。level 取锚点日的全复权收盘，one、month、quarter 为 1、20、63 个交易日的百分比变化。rows 按交易日升序给出至多 90 个日期与收盘价，缺失值返回 null，整窗无行情时返回空数组。 |
| session、ingested、stale | 实际行情交易日、查询证券最近入库时间及滞后标记。 |
| indices、sectors、ratios | 指数、行业、风格序列及固定窗口变化和走势。 |
| breadth、volatility | 本机可比样本、覆盖分母以及同日波动对照。 |
| fit | 实际窗口、完整样本数、因子变动单位、斜率、区间、滚动历史或拒绝理由。 |
| sources | 各 ALFRED 序列的版本与档案覆盖。 |

使用客户端研究环境中的 Python 执行离线回归测试。

~~~sh
"$HOME/Library/Application Support/com.sellthenews.desktop/Research/venv/bin/python" -IB -m unittest discover -s tests/research -p 'test_macro_markets.py'
~~~
