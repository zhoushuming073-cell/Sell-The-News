# V7 纯形态识别最小研究模块

`shape.py` 是 V7 的第一阶段独立模块。它用过去窗口识别是否存在可交易的双向通道，并允许输出 `insufficient`、`random`、`forming`、`decaying` 或 `broken`，不会对每一段价格强行拟合上下轨。

`effective_channel_probability` 是结构评分。未使用人工标签校准时，它不是统计概率，也不代表上涨概率。调用 `ChannelDetector.fit` 时，应使用盲测标签并按时间隔离训练和测试，之后才可以把它视为经过校准的分类器输出。

## 使用

```python
from shape import ChannelDetector

result = ChannelDetector().analyze(close_history)
print(result.state, result.effective_channel_probability, result.can_trade_channel)
print(result.upper, result.lower)
```

只向 `analyze` 传入决策时刻已经可见的价格。输入内部缺失会拒绝判断。通道有效性依赖双边触及、交替触及、历史边界修复、拟合残差和波动尺度。纯随机游走、单边趋势和异常宽通道不会自动变成交易通道。

## 验证

```bash
python -m unittest -v
```

测试包含合成上行震荡、随机游走、单边趋势、内部缺口以及未来扰动检查。合成数据只验证程序行为，不代表真实金融实证结果。
