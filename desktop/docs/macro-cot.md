# 黄金、美债与美元指数的 CFTC 期货持仓

研究中心使用美国商品期货交易委员会（CFTC）的 [Legacy – Futures Only 数据集](https://publicreporting.cftc.gov/Commitments-of-Traders/Legacy-Futures-Only/6dca-aqww/about_data)，数据集编号 `6dca-aqww`。三个市场统一使用传统分类中的非商业交易者，仅计期货，涵盖该合约各到期月。非商业交易者包含多种参与者，无法从这组汇总数单独识别对冲基金或推算其实际杠杆。分类口径见 [CFTC 报告说明](https://www.cftc.gov/MarketReports/CommitmentsofTraders/AbouttheCOTReports/index.htm)。

| 客户端关联 | 官方合约代码 | 交易所代码 | CFTC 合约名 | 解读范围 |
| --- | --- | --- | --- | --- |
| 黄金 XAU | `088691` | CMX | GOLD | COMEX 黄金期货，排除微型合约 |
| 10 年期美债 DGS10 | `043602` | CBT | UST 10Y NOTE | CBOT 标准 10 年期国债期货，排除 Ultra 合约 |
| 美元指数 DXY | `098662` | ICUS | USD INDEX | ICE 美元指数期货 |

DGS10 只是页面关联键。净多头指向国债期货价格方向，收益率与债券价格通常反向变动。所有持仓数据都按合约张数汇总，跨品种的单张名义价值和利率风险不同，不能直接相加或当作资金流量。

## 字段和时间边界

`research/macro_cot.py` 的 `fetch(session, end)` 接受美东自然日截止日期，返回最新观测日 `date` 和按关联键索引的 `items`。每项包含以下字段。

| 字段 | 口径 |
| --- | --- |
| `date` | CFTC 的持仓观察日 `report_date_as_yyyy_mm_dd`，保留原始日历日期 |
| `name`、`group`、`url` | 中文合约名、非商业交易者、CFTC 数据集链接 |
| `net` | 非商业多头 `noncomm_positions_long_all` 减空头 `noncomm_positions_short_all`，单位为张，跨月价差仓位不另加 |
| `openInterest` | 该合约全部未平仓量 `open_interest_all`，单位为张 |
| `share` | 净持仓除以全部未平仓量，乘以 100，已按百分数返回，可为负值 |
| `weekly` | 当日净持仓减去恰好七个自然日前的同合约净持仓，单位为张。比较期缺失、冲突或异常时为 `null`，真实零变动保留为 0 |

[CFTC 发布日历](https://www.cftc.gov/MarketReports/CommitmentsofTraders/ReleaseSchedule/index.htm) 列出的通常发布时间为美东周三、周五 15 时 30 分，分别对应周一、周三的持仓，节假日可能调整。相邻两期有时只隔两天，不能把官方相邻报告增减字段直接标成一周变化。

采集器的 `end` 仅限制持仓观察日。今天查询历史报告仍可能得到后来更正的版本。调用方 `macro_assets` 按合约保存本地实际首次采集时间，回放只允许使用当时已获取的快照。禁止将观察日、预排发布时间当作首次可用时间回填。

## 采集和校验

单次请求固定访问 [CFTC 官方 JSON 接口](https://publicreporting.cftc.gov/resource/6dca-aqww.json)，查询截止日向前 28 天的三个代码。保留 21 天的最大观测时距，另取 7 天用于对照。禁用重定向，连接与读超时分别为 4 秒、10 秒，每个数据块检查 20 秒总耗时预算。响应正文按解压后 64 KiB 限制，达到 32 行查询上限时视为可能截断并拒收。

按合约代码、交易所、合约名和 `FutOnly` 联合校验。未平仓量必须为正整数，非商业多头和空头须为非负整数且各自不超过未平仓量。对同日同合约的重复行、错配或异常数据单独跳过。本批只交付同一观察日的合约，不把旧合约的数据标为新日期。整批没有可核验合约时返回错误，由调用方保留原有快照及其时间。

## 公开源核对记录

2027 年 1 月 1 日从客户端采集入口实测，接口当时可见的最新观察日为 2026 年 12 月 28 日。比较期为 12 月 21 日。下表仅用于核对计算，不作为客户端后备值。

| 合约 | 净持仓（张） | 未平仓量（张） | 净持仓占比 | 七天变化（张） |
| --- | ---: | ---: | ---: | ---: |
| COMEX 黄金 | +166,059 | 370,175 | +44.86% | −3,754 |
| CBOT 10 年期美债 | −804,483 | 6,284,659 | −12.80% | −71,277 |
| ICE 美元指数 | +17,927 | 49,537 | +36.19% | −444 |

项目根目录可运行 `python -m unittest discover -s tests/research -p 'test_macro_cot.py'` 作离线回归。测试用模拟响应，不发起网络请求。
