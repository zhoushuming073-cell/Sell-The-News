# 宏观发布与调查预期差

## 研究用途

经济数据是否改善，与市场此前已经预期多少，是两个不同问题。[Andersen、Bollerslev、Diebold 与 Vega 的公告研究](https://www.nber.org/papers/w8959)从宏观预期与公布数据的偏差出发，研究价格发现。[美联储关于美股宏观新闻反应的研究](https://www.federalreserve.gov/econres/feds/decoding-equity-market-reactions-to-macroeconomic-news.htm)进一步区分了活动和价格类消息。客户端逐项展示有时间证据的意外，保留单位和来源，不把不同方向的意外相加，也不把正差值直接解释为利好。

## 时间和证据

只读入口为 `research/macro_surprises.py` 的 `summary(e, cut, live, archives)`。它读取本机经济日历、调查时间线和已下载的 [ALFRED 历史版本](https://fred.stlouisfed.org/docs/api/fred/realtime_period.html)。读取使用现有 SQLite 库的只读连接，不发送网络请求，不初始化数据表，不刷新缓存。

- `cut` 是美东日历日期。历史截止该日结束，最新模式取当下可见记录。全部提交和观察时间戳用 UTC 秒存储。美东日期按纽约时区换算，包含夏令时。
- 发布前调查须有本地首次采集时间，严格早于预定公布时刻，且不晚于回放截止。来源后续重复核对时间不覆盖首次采集时间。尚未到期的调查只展示最近一条，不给初值、差值或标准化结果。
- 事件以指标组、公布时间和参考期匹配。已有主日历时检查是否改期。回放早于本地日历的抓取时间时，只采信当时已保存的调查键。没有单列参考期字段的早期记录，仍须有完整事件键。来源明确给出错误月份或错误周末的记录不参加计算。
- 仅使用同一口径的初次调查。先取各渠道在截止前的最后一版有效调查，再按 Algovex、Helious、Forex Factory 依次选择主来源。保留各渠道间最小和最大值。渠道可能转述同一机构的调查，区间不代表统计置信区间。
- 事后获取的调查须有截至当日的获取凭证，仅供复核。手工收录且缺少获取时间的历史文章仅能进入最新模式的事后参考区。同一事件已有可核验的发布前调查时不会重复进入参考区。事后资料不进入模型或标准化历史。
- [FRED 的观测版本区间](https://fred.stlouisfed.org/docs/api/fred/series_observations.html)精确到日。只接受目标期首次有效版本与发布日期匹配的读数，利率决议看次日生效的上限。没有初值、只有延迟回填、发布日与版本不符、基期缺失、档案过期均不补值。发布日期所列时刻不能当作数据已在那一秒送达的证明，日级回放不适合直接用于盘中执行研究。

## 口径

| 序列 | 参考期和换算 | 误差单位 |
|---|---|---|
| [PAYEMS](https://fred.stlouisfed.org/series/PAYEMS) | 季调非农就业总量月增，减去同一初次发布日期可见的上月水平，保留当次同时披露的上月修订 | 千人 |
| [ICSA](https://fred.stlouisfed.org/series/ICSA) | 截至周六的初请失业金人数，人数除以 1,000 | 千人 |
| [CPIAUCSL](https://fred.stlouisfed.org/series/CPIAUCSL)、[PCEPI](https://fred.stlouisfed.org/series/PCEPI)、[PPIFIS](https://fred.stlouisfed.org/series/PPIFIS) | 全项目季调价格水平相对上月的百分比变化，排除核心、同比等不同定义 | 百分点 |
| [RSAFS](https://fred.stlouisfed.org/series/RSAFS) | 季调零售和餐饮销售额环比，排除控制组 | 百分点 |
| [A191RL1Q225SBEA](https://fred.stlouisfed.org/series/A191RL1Q225SBEA) | 实际 GDP 初次估计的季环比年化率，二估和三估不参与 | 百分点 |
| [DFEDTARU](https://fred.stlouisfed.org/series/DFEDTARU) | 决议次日生效的目标区间上限，生效前不沿用前一日利率 | 百分点 |

按[BLS 的环比计算原理](https://www.bls.gov/cpi/factsheets/calculating-percent-changes.htm)，月率由同一发布日的两个相邻月水平计算。保留输入精度到最后一步，月率按常用调查报价保留一位小数。四舍五入和公开指数的精度限制可能使复算值与未公开精度的原始计算略有差异。

## 标准化与返回值

预期差为初值减主调查，标准化为本次预期差除以同指标、同渠道、同调查提供者此前各期预期差的样本标准差。分母不包含本次、未来、事后参考或重复渠道。至少 12 期历史且离散度非零才显示标准化数值。12 期是客户端的数据质量门槛，不能证明分布已稳定。经济日历保留独立发布明细，宏观环境的标准化值采用这里的事前存证要求。

| 字段 | 含义 |
|---|---|
| `windowDays`、`count`、`rows` | 含截止日的 365 天内已配对事件总数，按发布日期倒序展示至多 6 条。更早的有效留存可以进入标准化分母 |
| `referenceCount`、`references` | 仅有事后依据的已发布事件数，最多返回 3 条 |
| `pending` | 最近一项尚未公布、预期已留存的事件，缺失时为空 |
| `missing` | 在可见排期或调查键中，已到公布时刻但缺少发布前调查或匹配初值的记录数，包含仅有事后参考的记录 |
| `at`、`pollAt`、`day`、`period`、`version` | 预定时刻、发布前采集时刻、美东公布日、参考期、初次有效版本日。事后调查没有 `pollAt` |
| `expected`、`actual`、`error`、`n`、`z` | 主调查、初值、差值、历史期数、未去均值的标准化差值 |
| `source`、`sources`、`range` | 主渠道及调查提供者、渠道数量、各渠道末次有效值区间 |

## 核验

2027 年 1 月 1 日在本地库的只读副本上，过去一年有 1 组符合事前存证的完整记录，另有 30 组仅可回看。2026 年 12 月 31 日的初请失业金人数为 188 千人，主调查为 185 千人，各渠道末次调查区间为 185 至 188 千人。差值为 +3 千人，落在来源区间内，不能解释为所有来源都低估了公布值。12 月 29 日和 30 日回放分别只能看到当时的 185 和 189 千人预期，不能提前看到初值。此结果是当时本地数据的核验记录，后续会随新调查和归档范围而变动。

离线测试使用 `python -IB -m unittest discover -s tests/research -p 'test_macro_surprises.py'`。
