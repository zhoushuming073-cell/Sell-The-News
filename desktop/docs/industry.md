# 行业比较与产业链传导

在「综合研究」分别同步目标和同行的 SEC 申报。切回目标，在行业页输入最多 24 家同行并选季度或年度口径。点「预览」检查报告期、有效样本和申报依据，点「保存比较池」后综合评分才能读取该版本。空池可用于停止同行比较。保存仅在最新时点开放，按保存时间追加版本，历史查询不读取未来版本。自选同行可能有选择偏差，回放时手动预览尤其需要检查当期成分。

在「同行与产业链」的供货关系核验区维护有来源和原文证据的供应商与客户，分别为相关公司同步或导入新闻。网络图箭头从供应商指向客户。行业页的箭头则表示事件影响的假设路径，点击路径可核对各段关系和相关新闻。即使没有保存比较池，仍可查看传导分。

## 独立接入

在项目根目录下以 `PYTHONPATH=research/integrated` 启动 Python 3.12。沿用 `industry.py`、`common.py`、`relations.py`、`news.py` 和原环境的 NetworkX。直接调用 `evaluate` 无需桌面进程、数据库、密钥或行情目录。以下数据均为虚构示例。

```python
from industry import evaluate

at = "2025-08-08T15:00:00Z"
filings = [
    dict(symbol=name, period="2025-06-30", ref=name + "-Q2",
         available="2025-08-02T04:00:00Z", source="https://example.org/sec",
         data=dict(form="10-Q", metrics=dict(revenue=100, gross=gross)))
    for name, gross in [("AAA", 40), ("BBB", 30)]
]
edges = [
    dict(available="2025-08-01T14:00:00Z", source="https://example.org/link",
         data=dict(supplier="CCC", customer="AAA", status="verified",
                   start="2025-07-01", end="", evidence="示例供货协议"))
]
news = {"CCC": [
    dict(headline="示例工厂暂停生产", source="https://example.org/event",
         published=at, available=at, score=-0.8, confidence=1.0)
]}
result = evaluate("AAA", at, ["BBB"], filings, edges, news, form="10-Q")
assert result["peer"]["score"] == 1
assert result["chain"]["score"] == -0.4
assert result["paths"][0]["path"] == ["CCC", "AAA"]
print(result["factor"])
```

- 提供大写代码、ISO 时间戳和真实的最早可用时间。无时区按纽约时间处理。传入截至该时点选定的同行列表。外部调用只做预览，调用方负责版本化同行名单。申报和关系可提供多个版本，按代码与申报编号、供应商与客户分别去重。取截止前可用的最新版本，同秒取输入靠后者。可选的 `published` 会推迟过早的 `available`。
- 申报科目使用美元金额和同一报告期，10-Q 为单季，10-K 为全年。支持 `revenue`、`gross`、`income`、`assets`、`liabilities` 和已计算的 `margin` 小数。缺项省略。新闻按股票代码分组，沿用 `news.aggregate` 的截至时点去重、72 小时窗口和 12 小时半衰期。
- 返回 `rows`、`summary`、`paths`、`peer`、`chain` 和 `factor`。后三项均含分值、置信度、最新有效输入时间和说明。缺失时 `score` 和 `available` 为空，`confidence` 为零。已有本地数据库时可用 `industry.factor(store, symbol, at)`，其中 `at` 为标准化 UTC 时间。工作台请求 `op="industry"` 默认只读，`action="preview"` 或 `"save"` 接收逗号分隔的 `peers` 和 `form`。

## 计算口径与限制

1. 用目标最新同类申报期作锚，匹配前后 45 天内最近的一份同行申报。10-Q 超过 230 天、10-K 超过 500 天排除。营收同比要求同类申报间隔 330–380 天。毛利率、净利率以营收为分母，资产负债率以资产为分母。分母非正时跳过。营收规模只展示。
2. 各指标分为胜出同行占比减落后占比，资产负债率低者优先，平局计零。有效指标等权平均。同行置信度为有效比较对数除以四倍的同行数量，分母中同行数量下限为三。期间匹配无法消除不同财年、行业和会计口径差异。
3. 仅沿已核实、在生效日及之后且早于失效日的边向同一方向追溯两跳。每家公司仅保留一条最短路径，同长先取上游，再按遍历时的代码顺序选择。新闻分每跳乘 0.5，再按新闻置信度加权平均。传导置信度为所有可达公司新闻置信度的均值乘 0.5，缺失公司计零。此规则假设同向影响，未校准合同金额、替代供应、反向价格效应和跨公司重复报道。
4. 两分项按置信度加权，整体置信度为两项均值，缺失项仅拉低置信度。以上参数是可解释的研究假设，置信度衡量输入覆盖与权重，不能解读为收益概率。

离线验证命令为 `python -m unittest discover -s tests/workbench -p test_industry.py -v`。
