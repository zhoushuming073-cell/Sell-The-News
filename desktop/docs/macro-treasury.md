# 美国财政部每日收益率曲线

财政部[名义与实际收益率 XML](https://home.treasury.gov/treasury-daily-interest-rate-xml-feed)可直接按年读取，无需新账号。该接口用于尽早显示官方日值。已有的 FRED 历史证据和宏观模型保持独立。

## 三种读数

| 界面序列键 | 财政部字段 | 含义 |
| --- | --- | --- |
| [DGS2](https://fred.stlouisfed.org/series/DGS2) | BC_2YEAR | 2 年恒定期限名义收益率 |
| [DGS10](https://fred.stlouisfed.org/series/DGS10) | BC_10YEAR | 10 年恒定期限名义收益率 |
| [DFII10](https://fred.stlouisfed.org/series/DFII10) | TC_10YEAR | 10 年恒定期限实际收益率，依据 TIPS 曲线 |

序列键用于界面对齐，三项数值全来自财政部，单位均为百分数。按[财政部方法](https://home.treasury.gov/policy-issues/financing-the-government/interest-rate-statistics/treasury-yield-curve-methodology)，常规交易日约美东 15:30 采集指示性买价，估算固定期限的平价收益率，通常在美东 18:00 前可查，实际更新时间可能提前或延后。固定期限读数不能代表最新发行的单只十年券此刻的成交收益率。

同日名义 10 年减名义 2 年可估计曲线斜率，同日名义 10 年减实际 10 年可估计通胀补偿。差值乘以 100 转为基点。名义与实际曲线会分别更新，应在两项日期一致后计算。通胀补偿也受通胀风险和流动性影响。

## 时间和可用性

`research/macro_treasury.py` 提供 `fetch(session, end)`，截止日为美东 YYYY-MM-DD，每个分项保留自己的交易日。

- 外层 `date` 为所有分项中最新的日期。不能据此给尚未更新的分项改日期。
- `items[序列键]` 中的 `date` 取 `NEW_DATE`，`value` 保留官方百分数，`url` 指向对应年份的官方 XML。图表 `rows` 按日升序排列，最多 90 个点，不补周末或缺值。
- `observed` 仅记录该条 XML 的 `entry.updated`，转换为 Unix 秒。缺失、无时区或早于观测日时留空。源站修订可能改写此值，不能用它模拟成交时间、原始发布日期或本机收到时间。未使用整份文件的更新时间。
- 丢弃观测日或条目更新日晚于查询截止日的记录。该接口为当前版本，回放仍须按本地首次归档时间筛选。不得用一次采集取得的 90 日图表回填过去的可见性。
- 名义与实际曲线各发一次年度请求。年初历史不足时再读上一年。1 月前十日允许当年 404 或空表，沿用前一年实际日期。每次请求禁止重定向，连接和读取超时为 4 秒和 10 秒，单份 XML 解压限 1 MiB，以已锁定的 defusedxml 禁止外部实体及 DTD。

## 更新、断流与回放

名义与实际曲线分别校验。单个来源断流时，另一份符合要求的曲线仍可入库。缺失或倒退的分项保留原有日期和修订时间，界面提示更新中断。超过 12 个自然日的报价在行情和核心监测中同时停用。往年历史请求失败时保留当年已核验的日值和实际可用图表。返回中的 `failed` 标明失败分项或 `history`，`retryAfter` 表示服务端要求的等待秒数。遇到 HTTP 429 或明确的 Retry-After 后停止本轮同一主机的后续请求，失败重试至少间隔 10 分钟，服务端要求更久时遵从该时限。

最新页独立读取行情归档。财政部单项观察日与 FRED 相同或更新时优先展示财政部曲线，保留原 FRED 值供对照。利差优先采用同日已发布的 FRED 序列。仅当两条财政部曲线同日，且该日较 FRED 利差更新或 FRED 缺失时，才显示对应的推算值。两条曲线更新不同步时保留可核实的旧观察日或留空，禁止用不同日期凑出新读数。只有两项修订时间都可靠时才显示推算值的 XML 更新时间。

FRED 连接中断时，最新行情与核心监测继续读取本地已获得的新报价，模型日期、估计、情景与已保存的报告保持原样。首次建档若仅有财政部、黄金或 ECB 参考汇率，界面展示已有读数并标为建档中，临时结果不会写入模型档案。历史回放只使用所选美东日终前本机实际收到的归档，当前连接故障和后来的修订不会追溯覆盖早期结果。

## 跨年复核

2027 年 1 月 1 日实测当年两种表均为 HTTP 404，前一年的[财政部名义曲线](https://home.treasury.gov/resource-center/data-chart-center/interest-rates/pages/xml?data=daily_treasury_yield_curve&field_tdr_date_value=2026)与[财政部实际曲线](https://home.treasury.gov/resource-center/data-chart-center/interest-rates/pages/xml?data=daily_treasury_real_yield_curve&field_tdr_date_value=2026)均可读。最新观测日为 2026 年 12 月 31 日，2 年名义 4.98%，10 年名义 5.21%，10 年实际 3.01%。对应条目的更新时间分别为美东 14:37:54 和 14:37:53。当时 [FRED 的 DGS10](https://fred.stlouisfed.org/series/DGS10) 尚只更新至 12 月 30 日。两者的发布间隔并不固定。

## 盘中现券来源排查

- [FINRA Treasury TRACE](https://www.finra.org/sites/default/files/2024-03/Regulatory_Notice_24-06.pdf) 对活跃名义券提供日终和历史成交数据。[Finnhub 政府债券](https://api.finnhub.io/pricing-bonds-api-finra-trace)也明确为日终数据。
- [Alpaca 固定收益文档](https://docs.alpaca.markets/us/docs/fixed-income-1)面向 Broker API 合作伙伴。示例字段 `close_yield_to_maturity` 为收盘到期收益率，现有股票行情授权不能证明可取实时国债行情。
- [Cboe TNX 看板](https://www.cboe.com/data/quotes/TNX/dashboard)明确禁止自动提取延时表格。未读取其内部接口。
- [CME BrokerTec 活跃美债](https://www.cmegroup.com/market-data/browse-data/catalog/brokertec-us-treasuries-on-the-run.html)提供盘中数据，须事先取得对应许可。未发现符合免新凭证、无新增付费、可在客户端自动使用且能核对报价时间及延迟声明的现券盘中接口，因此没有接入该功能。期货、ETF 和拍卖最高收益率都不作为现券替代。

离线验证执行 `python -IB tests/research/test_macro_treasury.py` 和 `python -IB tests/research/test_macro_quote_recovery.py`。
