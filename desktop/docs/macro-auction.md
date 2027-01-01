# 十年期名义美债拍卖

研究中心用最近两次拍卖观察单次发行规模和一级市场需求。数据来自[美国财政部 Fiscal Data 拍卖更新表](https://fiscaldata.treasury.gov/datasets/treasury-securities-auctions-data/treasury-securities-auctions-data-updated/)，通过[官方 API](https://fiscaldata.treasury.gov/api-documentation/)读取。结果链接只允许指向当前拍卖日的 TreasuryDirect 结果 PDF，文件名缺失或不合规时回到财政部数据集。

## 取数和时点

`research/macro_auction.py` 的 `fetch(session, end)` 接收美东截止日 YYYY-MM-DD。按竞争性投标截止日 `comp_auction_close_date` 向前查 120 天。要求 `security_type=Note`、`original_security_term=10-Year`，通胀保护和浮息标记均须为 No。续发的剩余期限常见 9 年 11 个月，原始期限仍为十年。按拍卖日分组，保留同一 CUSIP 的多次续发。

拍卖日、发行交割日、到期日和客户端首次获取时间分别使用。接口返回当前修订版本，历史截止日只能限制拍卖日期。回放还须由上层按本地归档的首次可见时间筛选，禁止把事后抓到的数据提前放到拍卖日开盘。抓取器只读，无自行存储或重试。沿用宏观资产后台统一限频、失败重试及保留上次成功归档的机制。

## 字段口径

| 返回字段 | 单位和定义 |
| --- | --- |
| date / maturity / reopening | 美东拍卖日、到期日、是否续发 |
| amount | `offering_amt` 公告发行面值，单位美元。实际获配总额可能因舍入略有差异。净融资还要计入到期偿还。 |
| bidCover / previousBidCover | 财政部直接发布的 `bid_to_cover_ratio`，公众投标面值除以公众获配面值，单位倍。前次缺失、无效或相隔超过 50 天则留空。 |
| highYield | `high_yield` 最高中标收益率，原单位为百分数，例如 4.977 表示 4.977%。 |
| indirect | `100 × indir_bid_comp_par_awarded / subtot_comp_inside_awrd`，间接投标人占发行规模内竞争性获配面值的百分比。只在 `indirct_ppt_inside_amt=Yes`、分母为正且金额有效时计算。 |
| url | 当期拍卖结果或官方数据表 |

[财政部投标说明](https://www.treasurydirect.gov/help-center/faqs/auction-faqs/)按申报通道划分投标人。间接投标人可能包括美国境内机构，不能据此计算外资持仓。最高中标收益率是单次拍卖结果。计算拍卖尾差需要拍卖截止前可核实的同券发行前交易收益率；本模块不以每日收益率曲线或盘后行情替代。

## 核对与测试

[2026 年 12 月 8 日官方结果](https://www.treasurydirect.gov/instit/annceresult/press/preanre/2026/R_20261208_2.pdf)为十年期续发，到期日 2036 年 11 月 15 日。公告面值 390 亿美元，投标倍数 2.64，最高中标收益率 4.977%，间接获配比例为 28,470,252,400 ÷ 38,785,052,400 ≈ 73.4052%。前一次名义券拍卖为 11 月 10 日，倍数 2.46，期间的十年期 TIPS 排除。

单测执行 `python -IB tests/research/test_macro_auction.py`。仅使用离线样本。固定 HTTPS 官方地址，禁用重定向，连接和读取超时分别 4 秒和 10 秒。解压后限 512 KiB，拒绝截断分页、同日冲突、无效日期和关键字段异常。
