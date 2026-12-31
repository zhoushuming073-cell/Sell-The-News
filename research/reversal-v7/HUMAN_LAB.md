# Human Training Lab 数据规范

这是 V7 的独立人工标注后端。它不修改客户端，也不替换 V6 权重。使用 SQLite 保存标注、客观结果、比较偏好和审计事件。

## 盲测工作流

1. `create_session(mode="blind", visible_bars=...)` 创建会话。`visible_bars` 必须覆盖 `decision_index`，因此人工在决策时能看到的最后一根 K 线明确记录。
2. `view(session_id)` 只返回 `visible_index` 以前的行情。`advance()` 才能逐步揭示后续行情。
3. 在揭示未来前调用 `lock_label()`。标签保存可见区间的 SHA-256，并通过 revision 追加保存修改，不覆盖旧标签。
4. `record_outcome()` 只有在对应未来观察窗口已经揭示后才能调用。客观结果存放在独立的 `objective_outcomes` 表，不会写回人工标签。
5. `compare()` 保存两段行情之间的人类偏好，可用于后续偏好学习。
6. `export()` 导出 JSONL 和 manifest，适合建立版本化训练快照。

盲测会话在未来已经揭示后拒绝新的人工标签。事后研究用 `mode="posthoc"`，它可以看到完整行情，但数据仍与盲测标签分开，训练代码需要显式选择数据源。

## 标签字段

人工标签可以包含 `channel_valid`、`regime`、`lifecycle`、`action`、`risk`、`confidence`、`reason`、`upper_track`、`lower_track` 和 `model_override`。建议固定枚举值，并在外部的标签字典中版本化。客观结果使用 `horizon_bars`、收益、最大有利和不利波动、首个触发方向、实际动作及 `censored` 标记。

## 使用示例

```python
from human_lab import Bar, HumanLabel, HumanTrainingLab

bars = [Bar("2026-01-02", 100, 102, 99, 101)]  # 省略其余历史 K 线
lab = HumanTrainingLab("human-lab.sqlite")
sid = lab.create_session(
    symbol="AAPL", bars=bars, decision_index=0, visible_bars=1, mode="blind"
)
lab.lock_label(sid, HumanLabel(channel_valid=False, action="wait", confidence=0.6))
lab.advance(sid, 1)
lab.export("export-v1")
```

`test_human_lab.py` 覆盖未来边界、客观结果延迟、标签 revision、审计导出和事后模式隔离。合成测试数据只用于程序正确性，不用于金融结论。
