# 企业估值与反向 DCF

## 给新版桌面端的最小接口

从项目根目录运行以下例子。只需 `research/integrated/valuation.py` 和同目录的 `common.py`，使用 Python 标准库。纯计算无需 SQLite 文件、行情库、密钥或界面。示例数字只用于验证公式，不对应证券。

```bash
PYTHONPATH=research/integrated python - <<'PY'
from valuation import assumptions, calculate, reverse

inputs = {
    "method": "FCFF", "flow": 100, "netDebt": 200, "shares": 10,
    "years": 5, "discount": 10, "terminal": 0,
    "bear": -5, "growth": 0, "bull": 8, "eps": 5, "pe": 17,
}
result = calculate(inputs, price=80)
base = result["cases"][1]
print(round(base["total"], 2), round(base["equity"], 2), round(base["value"], 2))
# 1000.0 800.0 80.0
assert abs(result["implied"]) < 1e-8
assert result["multiple"] == 85
assert abs(reverse(assumptions(inputs), base["value"])) < 1e-8

# 用经营现金流估算股权现金流，股权成本 10%，每股价值 85 美元
equity = dict(inputs, method="FCFE", bridge=True, operating=120, capex=30, netBorrowing=-5)
print(round(calculate(equity)["cases"][1]["value"], 2))
PY
```

- `calculate(inputs, price=None)` 校验输入并计算。显式股价优先，其次用 `inputs.price`，缺失时仍可做正向估值。
- `assumptions(inputs)` 将界面字符串转为数值，按模型保留适用字段并求基期现金流。无效输入抛出 `ValueError`。
- `dcf(a, growth, rate)`、`reverse(a, price)` 与 `model(a, price=None)` 接收已校验的 `a = assumptions(inputs)`。函数中的增速和折现率均以百分数表示，填 8 代表 8%。
- `cases` 依次为悲观、基准、乐观。每项含逐年现金流 `cash`、逐年现值 `pv`、终值现值 `terminalPV`、合计现值 `total`、股权价值 `equity`、每股价值 `value`、年增速 `growth`、折现率减/加 1 个百分点后的每股价值 `lower` 和 `higher`。减息后若折现率非正或不高于永续增速，`lower` 为空。

## 输入单位

金额统一为百万美元，股数为百万股，股价和每股收益为美元/股。百分数以百分点输入。

| 字段 | 说明 |
| --- | --- |
| `method` | `FCFF` 代表企业自由现金流，`FCFE` 代表股权自由现金流 |
| `flow` | 已标准化的正基期全年现金流。设 `bridge=true` 后改用下方现金流推算字段 |
| `shares` | 正稀释股数。需与参考价采用同一拆股口径 |
| `netDebt` | 仅 FCFF 必填。有息债务减可扣除现金，净现金为负。其他优先索取权需自行调整 |
| `years` | 显性预测年数，1 至 20 的整数 |
| `discount` | 企业使用 WACC，股权使用股权资本成本，0.01% 至 100% |
| `terminal` | 永续增速，−20% 至 20%，须低于折现率 |
| `bear`, `growth`, `bull` | 预测期现金流年复合增速，按非递减顺序，−99% 至 200% |
| `operating`, `capex` | 推算时必填。经营现金流和以非负数表示的资本支出 |
| `interest`, `tax` | 企业推算时必填。非负利息费用与税率 0% 至 100% |
| `netBorrowing` | 股权推算时必填。新增借款减偿还本金，可为负 |
| `eps`, `pe` | 可选，须同时为正。未来一年 EPS 和目标远期市盈率，相乘得到独立的 `multiple` 每股估值 |
| `price` | 正参考价，可选。仅供试算或缺少本地报价时使用 |

推算假定经营现金流已扣除现金利息。FCFF 近似为经营现金流减资本支出，再加利息费用乘以一减税率。FCFE 近似为经营现金流减资本支出，再加净借款。应计利息、一次性收支、受限现金或非经常性融资可能造成偏差，遇到这些情况可直接填入标准化 `flow`。

年末折现，设基期现金流为 F，显性增长率为 g，折现率为 r，永续增长率为 h，各比率已除以 100。第 t 年现值为 `F × ((1 + g) / (1 + r))^t`，终值现值为最后一年现值乘以 `(1 + h) / (r − h)`。企业口径扣除净债务一次，股权口径直接除以股数。负股权残值保留以提示假设冲突。反向 DCF 在 −99% 至 200% 区间二分求使每股价值等于参考价的 g，输出 `implied` 为百分数。未提供价格或区间内无根时返回空。该增速取决于其余假设，分析师目标价另列。

## 本地工作台与数据版本

`valuation.run(store, p, at)` 接收 UTC 秒级 ISO 截止时间，如 `2025-03-05T21:00:00+00:00`。宿主保留原始 `p.at`，空串表示最新，日期按美东 16 时截止，另用 `common.cutoff(p.get("at"))` 生成第三个参数。回放仅可读取或试算。请求共用 `op="valuation"`、`symbol` 和 `at`。

| action | 输入及效果 |
| --- | --- |
| `read` 或省略 | 只读。返回 `annual`、`quote`、`inputs`、`model`、`savedAt`、`target` 与 `factor` |
| `calculate` | 传 `inputs`，仅试算，评分仍用已保存假设 |
| `save` | 传 `inputs`，按当前时间追加假设版本 |
| `manual` | 传 `consensus` 对象，含 `source` 来源与期限、`published` ISO 时间、`mean` 目标均价。可加 `low`、`median`、`high`、`count`。请勿在来源中粘贴带凭据的链接 |
| `sync` | 仅本次通过标准输入接收 `key`。使用固定 HTTPS 主机和 `X-Finnhub-Token` 请求头，禁止重定向，仅保存经过字段校验的结果 |

宿主可向 `run` 注入 `p.quote = {"price": 80, "available": "2025-03-05T21:00:00+00:00", "source": "本地收盘"}`。仅采纳截止前可用的报价。桌面服务端自行读取本地行情，忽略外部请求中的报价。独立接入时请先处理代码复用、拆股与价格时效。

SEC 提示使用截止前最近一期 10-K。按申报编号、财年末、330 至 380 天期间与单位匹配，存在多值冲突则留空。资本支出仅覆盖购建固定资产现金支出，股数为加权平均稀释股数。点击重填会清空缺失项，须复核最新股本与债务。保存的是用户校正后的假设，来源编号作为录入起点保留。

[分析师目标价接口](https://finnhub.io/docs/api/price-target) 使用 `GET /api/v1/stock/price-target`，需具备美国市场 Price Target [订阅权限](https://finnhub.io/pricing-stock-estimates)。[认证说明](https://finnhub.io/docs/api)列出请求头用法。无权限、响应错误、代码不符或缺少更新时间均不生成替代数据。发布时间使用服务端 `lastUpdated` 或手录时间，未声明时区按美东解释，统一转为 UTC。记录仅从本地实际保存时刻可见，优先使用可见记录中发布时间最新的一条。无法自动验证手录报告真实性，目标价预测期限按原始来源核对。

`factor(store, symbol, at, price)` 用传入报价和已保存材料评分。基准 DCF 自保存起 180 天内权重 0.6，目标均价自发布起 90 天内权重 0.4。各项将相对股价的差值比例除以 0.5 并截断到 [−1, 1]，有效项加权平均。置信度为有效权重之和，表示数据覆盖程度。以上为研究参数，未做收益校准。无正报价或两项均缺失时 `score=null`。旧假设和目标价不会自动调整拆股，发生股本变化时须更新。

在项目根目录下执行 `python -m unittest discover -s tests/workbench -p 'test_valuation.py' -v`。外部接口采用离线响应测试，未验证付费账户连通性。
