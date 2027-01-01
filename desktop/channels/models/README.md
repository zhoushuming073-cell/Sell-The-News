# Sell the News · 冻结模型 1.8 和 1.9

此目录包含推理源码和六份冻结参数，使用项目根目录的 [MIT 许可](../../../LICENSE)。两版共用 V0 通道判断，允许输出无通道。1.8 按方向调用独立买点模型，1.9 分别评估形态与下沿位置。分数用于排序，不能直接解释为胜率。

| 目录 | 参数 | 模型作用 |
| --- | --- | --- |
| shared | v0.joblib、support.joblib | 判断结构、通道线与支撑 |
| v18 | v1_up.joblib、v1_down.joblib | 分方向评估买点 |
| v19 | shape.joblib、entry.json | 输出形态分与买点分 |

## 恢复及验证

从可信版本检出整个仓库，进入 desktop。将源码和 [权重清单](weights.json) 保持在同一提交。建议使用 Python 3.12 和 [锁定依赖](../../research/requirements.lock)。仅从可信来源加载 joblib 文件，哈希校验只能检测与清单的差异。

```sh
cd desktop
python3.12 -m venv .tools/check
.tools/check/bin/python -m pip install -r research/requirements.lock
.tools/check/bin/python -c 'from channels.models import weights; weights(); print("OK")'
.tools/check/bin/python -m unittest discover -s tests/channels
```

在 Apple Silicon Mac 上，也可用 `bash scripts/research.sh` 配置应用使用的 Python 环境，按[客户端说明](../../README.md)执行 `bash scripts/rebuild.sh`。

## 批量推理

以下示例使用模拟数据演示接口。每个窗口有 60 个连续交易日，按日期升序排列，列顺序为开、高、低、收、量。应只传入判断当日收盘及以前的数据，确保所有数值有限且为正。

```python
import numpy as np
from channels.models import predict

t = np.arange(60)
close = 100 + 0.1 * t + 5 * np.sin(t / 3)
bars = np.column_stack((close - 0.2, close + 1, close - 1, close, np.full(60, 100000)))
print(predict(bars[None, :, :])[0])
```

输出包括 `v0`、`v18_signal` 和 `v19_signal`。有通道时还会给出轨道价格、`v19_shape` 与 `v19_entry`。信号及后续成交是两个步骤，详见[反转与回测说明](../../docs/reversal/2.6.md)。

此备份可恢复冻结模型的推理。私人审核记录、个性化偏好库、训练数据和完整行情需要另外保管。
