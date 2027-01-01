# 盘前市场情绪与宏观环境

2.5 客户端的[宏观环境](macro-environment.md)使用本机按取得时间留存的两状态模型。集成工作台的 `climate` 提供同期判断和证据，`macroFactor` 仅在方向得到确认且快照仍有效时输出负的同期收缩概率，覆盖率按同期输入数除以五。期限利差推算单独显示。本文独立快照接口中的 `factor` 及原有阈值保留给旧版调用方，不代表新环境页的判定方法。

在工作台选择股票，切到市场情绪页，按纽约时间查看快照。历史回放建议指定具体时分，例如 08:35。只选日期时，服务默认截止当日 16:00，此时盘前线仅供回看。点击「刷新快照」重新读取本地数据。最新模式按需补充 Alpaca 交易日历并留存本机快照。历史回放仅采用已留存的盘前报价。

## 直接接入其他版本

把 `research/integrated` 加入 Python 模块路径，保留同目录的 `common.py`。只调用纯函数 `evaluate` 需要 Python 3.12 标准库和系统时区数据，无需界面、数据库、DuckDB 或密钥。以下数值仅为测试。

```python
from regime import evaluate

snapshot = evaluate(
    at="2025-03-10T08:07:00-04:00",
    trading_day=True,
    quotes=[
        dict(symbol="SPY", price=101, previousClose=100,
             observed="2025-03-10T08:05", available="2025-03-10T08:06",
             source="测试行情源"),
    ],
    macro=[
        dict(code="VIXCLS", value=30, date="2025-03-07",
             available="2025-03-08T00:00", source="测试历史版本"),
        dict(code="PCEPI", value=103, delta=3, date="2025-01-01",
             available="2025-03-01T00:00", source="测试历史版本"),
    ],
)
assert snapshot["factor"]["score"] == -0.3333
assert snapshot["factor"]["confidence"] == 0.45
assert snapshot["environment"]["PCE 同比"] == "高于 2%"
```

- `at`、`observed` 和 `available` 用 ISO 日期时间。无偏移量时按纽约时间解释，输出时点采用 UTC，精度到秒。`trading_day` 来自接入方的交易日历。传入 `None` 表示当日待核实，报价不计分。周末始终休市。
- 每个代码提供一条截至指定时点已知的最新盘前记录。价格与前收必须同口径。前收由调用者按上一交易日确定。`observed` 是报价观测时间或已完成柱的结束时间，`available` 是整条记录最早可用时间。函数不回填未来或跨日报价。
- 每个宏观序列最多一条。`date` 为观察期起始日，`value` 为原始读数，`delta` 可省略。VIXCLS、DGS10 用上一个有效日读数作差，FEDFUNDS、UNRATE 对上月作差。利率和失业率以百分点输入，增加 15 个基点传 0.15。CPIAUCSL、PCEPI 传同比百分数，GDP 传季环比百分数。`available` 取原值与比较基期对应版本可用时间中的较晚者。调用方负责版本选择和比较口径。
- 返回 `session`、`quotes`、`macro`、`environment` 和 `factor`。因子由 `score`、`confidence`、`available` 和 `detail` 组成。无有效成分时分数和可用时间为空，覆盖率为零。

## 使用本地研究库

```python
from common import Store, cutoff
from regime import inputs, factor, save_quotes

store = Store(research_directory)
try:
    snapshot = inputs(store, "AAPL", cutoff("2025-03-10T08:07"), files)
    current = factor(store, "AAPL", cutoff(None), files)
    # 接收实时适配器送入的非空报价列表时才调用
    # save_quotes(store, quotes)
finally:
    store.db.close()
```

`files` 由宿主提供，包含 `calendar` 和 `minutes` 两组可信 Parquet 路径。交易日历按 `trade_date` 选前一交易日。分钟文件路径遵循 `year=YYYY/bucket=N/bars.parquet`，采用行情库相同的 32 桶定位。取上一交易日最后一根完整常规柱收盘价，支持半日市。盘前只读纽约当日 04:00 起已完成的 5 分钟柱。09:25 柱在 09:30 才可见，此时已退出盘前评分。未复权，跨除权日及代码复用需要另行核实。分钟行情以柱结束为可用时间，无法还原供应商传输延迟和事后更正。

`save_quotes` 每批原子追加 1 至 100 条外部报价到独立研究库，不更改原行情分区。使用示例中的报价字段，来源可用时间可省略，默认等于观测时间。拒绝未来、周末、盘前时段外及非正价格的报价。回放仅从实际接收时间起可见，过往补录不会出现在当时的快照。查询按同日最新完整观测选择，观测时间相同时优先外部报价。若日历缺失、未覆盖或当日休市，报价不计分。工作台请求 `op="regime"` 默认只读，传入 `quotes` 才写入，回放模式拒绝写入。

## 解释与限制

| 成分 | 权重 | 单项分数 |
| --- | ---: | --- |
| SPY、QQQ、IWM | 各 20% | 盘前相对前收涨跌幅 ÷ 2% |
| VIXCLS | 25% | (20 − 最近有效收盘) ÷ 10 |
| DGS10 | 15% | −收益率变化 ÷ 15 基点 |

单项限制在 [−1, 1]。只用有效项加权平均，覆盖率为有效权重之和。得分 ≥ 0.25 为偏好风险，≤ −0.25 为规避风险，其间为中性。个股相对 SPY 的涨跌差仅作对照，两者观测时刻可能略有差异。盘前数据超过 15 分钟或到 09:30 即退出评分。此后仍可能仅由 VIX 和美债形成低覆盖率判断。权重和阈值为启发式设定，未做预测校准。

从「宏观经济」读取本机 FRED 快照，按抓取时间留存版本，回放只采用当时已入库的数据。VIX 是历史收盘序列。VIX 和美债以观察日后 7 个自然日为限，日值比较最多跨 7 天。联邦基金利率与失业率、CPI、PCE、GDP 分别自观察期起始日保留 75、90、100、210 天。宏观方向单独比较 PCE 同比和 2% 参考线、失业率和联邦基金利率的月变化，缺少相应基期或已过期则不判断。月平均利率变化不等同于单次政策决定。
