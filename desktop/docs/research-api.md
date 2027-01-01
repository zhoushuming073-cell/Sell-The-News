# 新版客户端接入指南

本页描述无状态的旧版快照兼容接口。2.5 客户端的本机集成路径另从留存的 `macro:state:v1` 获取[同期宏观判断](macro-environment.md)，通过 `macroFactor` 提供给个股研究。下文的旧版分数不可用于复现环境页。

推荐从独立接口开始。一个请求只含一个研究对象，关联公司的新闻按股票代码分组。接口读取该时点的输入快照，返回估值、宏观环境、同行比较、产业链路径、强度、支撑压力位与数据缺口。计算过程无需网络、钥匙串或应用数据库。

## 先验证输入输出

在项目根目录下用 Python 3.12 运行。产业链路径使用 NetworkX 3.7。仅在缺少该包时安装它。系统需提供纽约时区数据。

```bash
python3 -m pip install networkx==3.7
python3 research/integrated/research_api.py < examples/research-v1.json
```

[完整输入](../examples/research-v1.json)全部为虚构数据。该例的基准 DCF 为 80 美元，反向 DCF 隐含增长率约为零，外部目标均价为 95 美元。上游停工与本公司订单增加同时出现，结果保留正负两侧证据。只有一根日线，支撑与压力为 78 和 82 美元，ATR 留空。仅用来核对接线和公式。

若桌面端使用其他语言，可启动上述脚本，一次向标准输入发送一个 UTF-8 JSON 对象，读取标准输出。返回码 0 表示成功，输入异常返回码 1 并含 `error`。Python 客户端也可直接调用。

```python
import json
import sys
from pathlib import Path
sys.path.insert(0, str(Path("research/integrated").resolve()))
from research_api import evaluate

snapshot = json.loads(Path("examples/research-v1.json").read_text())
report = evaluate(snapshot)
assert report["result"]["settled"] == 1
assert abs(report["company"]["model"]["implied"]) < 1e-8
assert report["result"]["support"] == 78
print(report["factors"], report["result"])
```

独立入口使用同目录的 `common.py`、`news.py`、`valuation.py`、`regime.py`、`industry.py`、`relations.py`、`signals.py`。无须覆盖现有客户端的路由、Rust 代码或窗口。本分支另附参考工作台，若已有本地实现，可以只迁移计算文件并复用兼容的公共函数。外部 Python 项目有同名模块时优先使用独立子进程。

## 输入约定

顶层必需 `version=1`、`symbol` 和 `at`。建议所有时点使用带时区的 ISO 8601 字符串。行情日和结算日按纽约日期解释。盘前需由客户端按交易所日历提供 `market.trading_day`。每次传入同一证券、可比币种及同一拆股口径。数据不齐可省略整个子模块。缺失方向输出 null，不填零。

| 输入 | 对应入口 | 关键内容 |
| --- | --- | --- |
| company | [company 与 calculate](valuation.md) | quote、target、assumptions 分别带 source 和 available。价格与目标均价为美元每股，模型金额与股数按百万，利率 10 表示 10%。published 省略时按 available 计龄 |
| market | [regime.evaluate](regime.md) | quotes 为盘前报价，macro 为已选好历史版本的读数。trading_day 未核实时传 null |
| events | [news.aggregate](../research/integrated/news.py) | 大写股票代码映射到事件列表。每条含 headline、source、published、available、score 和 confidence |
| network | [industry.evaluate](industry.md) | peers、form、filings、edges。有效关系须有已核实状态、原文依据和有效时间 |
| bars | [signals.evaluate](signals.md) | 完整日线 OHLCV、date 和 available。推荐至少 15 根。收盘价用于参考价位，估值使用 company.quote |
| history | [signals.evaluate](signals.md) | 历史预测锁定时间 asOf、目标交易日 date、当时各来源 scores、收盘标签 actual 和标签可用时间 available |

`available` 应取公开时间、实际接收时间、模型推理完成时间中最晚者。调用方负责保留历史版本，禁止把事后估值或新闻分析回填到过去。日线与历史标签必须带时区。支持的代码为美股格式，交易日历及资产身份由外部系统核实。

## 每日执行顺序

1. 在目标开盘前构造一次快照。程序从个股新闻、企业估值、宏观环境与行业传导得到四个方向分数。各来源的 `confidence` 为输入覆盖或可靠度折扣，未经概率校准。
2. 读取 `result.weights`、`coverage`、`buy`、`sell`、`support`、`resistance`、`pivot`、`atr14` 和 `warnings`。买卖强度以 100 为上限。单项贡献等于方向分数乘权重、覆盖度和 100。两侧分别求和。
3. 每只证券、每个目标交易日只保存一次预测。保存当时权重大于零的四项原始方向分、当时输入版本及实际锁定时间。目标为下次开盘至收盘，盘前指当日，盘中及盘后指下一交易日。若回放，避免写入正式预测库。
4. 目标日收盘后用开盘到收盘的方向 −1、0 或 1 生成标签，下一次调用传入 history。无历史时以等先验起步，缺数据会压低强度。[算法说明](signals.md)列出了损失函数、时间折扣和局限。客户端若不传历史，独立接口不会自行学习。

## 真实数据与本地版本

- [Alpha Vantage](https://www.alphavantage.co/documentation/) 的 EARNINGS_ESTIMATES 通过 `expectations.fetch(symbol,key)` 拉取。已有该服务的 JSON 响应可传 `expectations.parse(payload,symbol,received)`。使用 EPS、营收均值、覆盖人数、EPS 相对 30 日前的绝对修正。财期末不代表可用日，抓取前回放不可读取。按美股美元口径展示，需核对币种。预期修正单列展示，未自行折算成短线方向。
- [Finnhub](https://finnhub.io/pricing-stock-estimates) 的目标价通过 `valuation.fetch(symbol,key)` 获取，取决于订阅授权。接口也接受自有来源目标价。分析师均值、模型内在价值、股价隐含增长三者分别展示，均值不能代表所有投资者的定价预期。
- 新闻可直接由本地模型提供。单条方向在 −1 至 1，可信度在 0 至 1。最近 72 小时内按规范化标题合并，按可信度与 12 小时半衰期加权，最多取 100 条。转载改写可能残留。可选 `news.fetch(symbol,key)` 调用 Alpha Vantage NEWS_SENTIMENT，只读指定个股的情绪分，把相关度作为可信度代理。两个 Alpha Vantage 接口均为按需请求，使用方负责凭据、订阅和限流。
- 工作台适配层在 `service.py` 与 `daily.py`。新增操作 valuation、estimates、regime、industry、news、daily。写入需显式操作。新闻批量入库使用 `op="news", action="import", events=[...]`，盘前使用 `op="regime", quotes=[...]`。这两类写入都从实际接收时起可见。daily 的 archive 操作重新计算并锁定，后续重算不会覆盖。历史窗口最多 320 根日线，限过去 550 个自然日。日线按入库时间及常规收盘时间过滤，早收市按 16:00 保守处理。历史补录的行情在最初交易日回放时可能不可见。
- 不自动下单。行业传导为同向衰减情景。强度只用于生成可复查的研究假设。上线前应按时间切分历史，比较等权、单来源及去掉各来源的结果，另计交易成本、滑点和资料缺失。

## 验证

```bash
python3 -m unittest discover -s tests/workbench -v
npm test
npm run build
```

完整测试需要原工作台研究依赖。独立入口可直接使用上面的 JSON 样例。模拟行情和模拟供应商响应只验证接口行为。
