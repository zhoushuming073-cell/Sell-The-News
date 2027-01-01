# 每日买卖强度与参考价位

`research/integrated/signals.py` 的 `evaluate(at, bars, factors, history)` 仅依赖 Python 3.12 标准库和纽约时区数据。按单一证券计算，无网络、数据库和系统时钟依赖。目标为下次开盘至收盘的方向。程序分别展示正负证据，允许双方同时有分。分数不代表涨跌概率、建议仓位、预期收益或订单。

## 独立运行

在桌面项目根目录执行以下虚构样本。方向分数为 −1 至 1，可信度为 0 至 1，时点须带时区。传入日线按当前股数口径折算，单位为美元。

```sh
PYTHONPATH=research/integrated python3 - <<'PY'
from signals import evaluate

at = "2025-03-10T20:00:00Z"
bars = [dict(date="2025-03-10", open=99, high=103, low=97,
             close=100, volume=100, available=at)]
factors = {
    key: dict(score=x, confidence=c, available=at, detail="示例")
    for key, x, c in [("news", 1, 0.8), ("valuation", -0.5, 1),
                      ("macro", 0, 1), ("industry", 0.4, 0.5)]
}
r = evaluate(at, bars, factors, [])
assert (r["buy"], r["sell"], r["support"], r["resistance"]) == (25, 12.5, 97, 103)
history = [dict(date="2025-03-10", asOf="2025-03-10T13:29:00Z",
                available=at, scores={"news": 1, "valuation": -1}, actual=1)]
print(evaluate(at, bars, factors, history))
PY
```

首次计算时，新闻贡献 20 分，行业贡献 5 分，估值提供反向的 12.5 分。宏观方向中性。加入此前已锁定且结算的一次预测后，正向预测更准的新闻相对估值获得更高权重。

## 计算过程

1. **先验与更新**。借鉴 [Freund 和 Schapire 的 Hedge 算法（1997）](https://doi.org/10.1006/jcss.1997.1504)，四个来源初始权重相同。对已结算日，取开收方向 `y = sign(close − open)` 和当时保存的预测分数 `x`，损失为 `L = (x − y)² / 4`，范围为 0 至 1。历史缺报按中性分 0 处理，避免把沉默算成预测正确。每个交易日仅使用一次。
2. **遗忘旧信号**。令 `d` 为目标日期至评估日期的纽约自然日差，先验 `pᵢ ∝ exp(−0.25 × Σ 2^(−d/30) × Lᵢ)`，在四个来源上归一化。实现先减去各日共同的中性损失，归一化结果相同。学习率 0.25、半衰期 30 日是控制单次调整幅度和遗忘速度的设计参数，未做收益优化。
3. **可信度与覆盖度**。当期可信度 `cᵢ` 由各来源提供。分数越界、时间缺失、超过评估时点或可信度无效均剔除。设 `mᵢ = pᵢ × cᵢ`，`coverage = Σ mᵢ`。展示权重 `weightsᵢ = mᵢ / coverage`。买入强度为 `100 × Σ mᵢ × max(xᵢ, 0)`，卖出强度同理取负方向。这样即使仅剩一个满可信度的来源，冷启动时其强度至多 25 分。无来源时权重全零、强度为空。有效中性证据可产生零分。
4. **价位**。取最新完整日线的高、低、收盘价 H、L、C，按[传统枢轴](https://www.tradingview.com/support/solutions/43000521824-pivot-points-standard/)计算 `P = (H + L + C) / 3`。具备 15 根日线时，取最近 14 个[真实波幅](https://www.fidelity.com/learning-center/trading-investing/technical-analysis/technical-indicator-guide/atr) `max(H, 前收) − min(L, 前收)` 的简单平均 A，包含跳空。支撑为 `min(2P − H, C − A/2)`，压力为 `max(2P − L, C + A/2)`。半个平均波幅是防止窄幅日挤压区间的经验下限。日线不足时仅用枢轴，区间无效时留空。价位与方向独立，即使因子缺失仍可展示。

## 时间边界和局限

- 仅使用截至 `at` 已可用的记录。按纽约工作日 09:30 前锁定预测，标签与日线须在 16:00 或以后可用。早收市也保守等至 16:00。交易所休假日、证券身份、拆股、因子发布日期及各来源时效由上游核验。时点伪造或事后改写的数据无法由本函数识别。
- 同一日取可见的最近日线版本和最早有效预测。选中时点存在内容冲突时舍弃该日。最新有效日线距评估已超过 5 个自然日或无有效日线时，强度和参考价位均留空。缺口可能使波幅跨越多个交易日。
- `settled` 记录去重后的结算数。只有实际归档并可匹配的日期进入训练，可能存在选择偏差，且可用历史受行情窗口影响。新闻与行业可能重复反映同一事件，慢变估值与次日方向的关联也可能很弱。历史更新使用归档方向分，当期另乘可信度。折扣和可信度是工程扩展，不沿用原论文的理论保证。未计收益幅度、交易成本或滑点，未经样本外收益验证。

## 离线验证

```sh
python3 -m unittest discover -s tests/workbench -p test_signals.py -v
```

测试覆盖先验、损失与衰减、低覆盖、无效输入、重复冲突、夏令时开收盘边界、自然日过期、跳空与价位退化。
