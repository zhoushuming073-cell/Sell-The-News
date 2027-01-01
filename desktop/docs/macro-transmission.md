# 美股的外部传导、政策风险与杠杆调查

这三组信息用于复核美股面临的需求、成本与融资风险。每组的标题对应一个有日期的主观测，其他指标保留原本的单位和发布频率。它们不参与美国经济收缩概率或个股打分，避免把同一类市场变化重复计入。

## 海外与供应链

达拉斯联储的[全球实际经济活动指数](https://www.dallasfed.org/research/igrea)基于 Kilian 的干散货航运研究，衡量全球工业品市场活动相对趋势的偏离。标题只看该偏离的正负。需求增强和运力受限都可能抬高价格，解读需同时检查运费、铜价、能源和公司披露。纽约联储 [GSCPI](https://www.newyorkfed.org/research/policy/gscpi) 的定义更广，本版没有把美国远洋货运价格改名为 GSCPI。

| 系列 | 频率 | 客户端口径 |
|---|---|---|
| [IGREA](https://fred.stlouisfed.org/series/IGREA) | 月 | 相对趋势偏离百分比，按达拉斯联储方法说明展示 |
| [WPU30130101](https://fred.stlouisfed.org/series/WPU30130101) | 月 | 美国远洋货运生产者价格同比，前一年同月缺失则留空 |
| [PCOPPUSDM](https://fred.stlouisfed.org/series/PCOPPUSDM) | 月 | 全球铜价月均美元/公吨，另列相隔三个月的百分比变化 |
| [DHHNGSP](https://fred.stlouisfed.org/series/DHHNGSP) | 日 | 亨利港天然气现货，美元/百万英热单位 |
| [GASREGW](https://fred.stlouisfed.org/series/GASREGW) | 周 | 美国普通汽油零售价，美元/加仑 |
| [ECBDFR](https://fred.stlouisfed.org/series/ECBDFR) | 日 | 欧元区存款便利利率，百分比 |
| [IRSTCI01JPM156N](https://fred.stlouisfed.org/series/IRSTCI01JPM156N) | 月 | 日本隔夜拆借市场利率，百分比 |
| [IRLTLT01JPM156N](https://fred.stlouisfed.org/series/IRLTLT01JPM156N) | 月 | 日本十年期国债收益率，百分比 |
| [DEXKOUS](https://fred.stlouisfed.org/series/DEXKOUS) | 日 | 每美元所需韩元数，上升表示韩元对美元走弱 |

## 政策风险

[Baker、Bloom 与 Davis 在《经济学季刊》的论文](https://doi.org/10.1093/qje/qjw024)介绍了用新闻文本度量政策不确定性的方法。媒体报道密集可能反映分歧和关注度，不能据此推算战争、制裁或新规出台概率。

- [USEPUINDXD](https://fred.stlouisfed.org/series/USEPUINDXD) 是美国政策不确定性日度新闻指数。以最近公布日为终点，计算连续七个日历日的均值。取此前 52 个相互不重叠的七日窗口作为比较样本。分位等于（低于本周的窗口数 + 0.5 × 等于本周的窗口数）÷ 52 × 100。
- 第 90 分位及以上显示偏高，第 10 分位及以下显示偏低。两条提示线属于客户端的观察规则。比较期共需 371 天数据。对照周缺一天就不算分位，当周缺一天则连均值也不算。
- [EPUTRADE](https://fred.stlouisfed.org/series/EPUTRADE) 与 [EPUNATSEC](https://fred.stlouisfed.org/series/EPUNATSEC) 分列贸易政策和国家安全相关的月度新闻指数。三个月变化采用指数点差，两者不直接比较绝对数值。

## 杠杆调查

| 系列 | 频率 | 解读与边界 |
|---|---|---|
| [EXHE2C1Q8NP](https://fred.stlouisfed.org/series/EXHE2C1Q8NP) | 季 | 美联储 SCOOS 中报告对冲基金客户提高杠杆的交易商占比减去报告降低的占比，正负决定标题，零表示净反馈相抵 |
| [NFCILEVERAGE](https://fred.stlouisfed.org/series/NFCILEVERAGE) | 周 | 芝加哥联储杠杆分项，正值表示相应的金融条件偏紧，不能直接读作杠杆水平偏高 |
| [BOGZ1FL663067003Q](https://fred.stlouisfed.org/series/BOGZ1FL663067003Q) | 季 | 美联储金融账户中的券商客户应收款，含融资贷款和其他应收款。证据表将百万美元除以 1,000 转为十亿美元，季环比使用相隔三个月的同口径余额 |

[美联储 2026 年 12 月原表 Exhibit 2、Panel 1](https://www.federalreserve.gov/data/scoos/scoos-202612-accessible.htm) 明确列为净百分比，2026 年各季度数值与 FRED 一致。FRED 单位栏曾显示受访者人数，客户端按原表采用净百分比。调查只显示受访交易商报告的方向差，无法推导基金总杠杆倍数、净多空头寸、保证金余额或真实交易资金流。合约仓位需另查 [CFTC 持仓报告](https://www.cftc.gov/MarketReports/CommitmentsofTraders/index.htm)。

## 版本与缺口

- 沿用客户端的 ALFRED 版本区间，观测日与版本生效日都不能晚于所选美东日期。变动和分位以各输入版本日期中最晚者为可用日，撤回值记缺失。所有判断均为日级，不能据此还原盘中具体发布时间。
- 月度 IGREA、贸易和国家安全政策指数，按观测月首日起 120 天过期。券商客户应收款按季首日起 220 天过期。这些是为发布滞后设置的客户端上限。其他序列沿用主程序的频率上限。
- 本地 2027 年 1 月 1 日核验中，这 15 个序列均有实际数据。SCOOS 在 ALFRED 的首个可用版本是 2025 年 9 月 25 日，早一日回放只保留当时已发布的其他观测。版本窗口、最早可用日和观测期长度各不相同。
- 本模块通过已有 FRED 密钥和宏观版本服务更新，无新增配置。离线回归运行 `python -IB -m unittest discover -s tests/research -p 'test_macro_transmission.py'`。

## 附录　小样本协方差核验

美国同步活动模型与上面的三个传导主题分开计算。模型每期只有三到五个可用维度，采用 [Chen 等（2010）式 22 和 23](https://arxiv.org/pdf/0907.4698#page=8) 的有限维 OAS 收缩表达式，保留两处 `2/p`。设 `p` 为维数、`n` 为训练月数、`S` 为按扩张和收缩两组的样本均值分别去中心后合并的残差协方差，分母为 `n`。

```text
a = tr(S²)
b = tr(S)²
ρ = min(1, ((1 − 2/p) × a + b) / ((n + 1 − 2/p) × (a − b/p)))
S* = (1 − ρ) × S + ρ × tr(S) / p × I
```

如果分母非正，取 `ρ = 1`。求逆前给对角线加 `1e-8` 以处理近奇异情况。该表达式的理论条件包含高斯样本等假设。月度序列可能自相关，实装还估计了两套类别均值，故应用于残差的 OAS 只作近似正则化。

本机以 2027 年 1 月 1 日为截止日，按各月末可用版本回放。241 个已可核验的同步目标月中，有限维公式的 Brier 误差为 0.03267，省略两处 `2/p` 的简式为 0.03258。两者 AUC 均为 0.9876。采用有限维表达式是为了保留原论文对较小维度的修正。此次检验只覆盖两轮美国衰退，不能证明预测优势。期间若存在缺月，以已知衰退标签的连续时段统计轮次，同一轮衰退不会因模型漏报一个月而重复计数。
