# V7 独立架构审查

审查对象包括 `research/reversal-v6`、`research/strategy2-box-reversal` 和 `feature/integrated-market-research`。本报告只审查代码与已提交研究记录，未把历史胜率当成模型正确性的证据。

## 结论摘要

V6 可以作为市场客观学习基线和盘中执行基线，但不能直接作为 V7 的“通道识别真值”。它对每个有足够历史的股票都运行通道回归与下轨候选评分，没有显式的 `NO_STRUCTURE` 拒绝状态。V7 应把通道有效性作为独立目标，并保留拒绝输出。

Strategy 2 提供了比 V6 更完整的箱体生命周期、冻结参考边界、失效状态、事件去重、成本和持仓仿真规范。它适合作为 V7 的结构标签和执行标签参考，不能直接把其固定阈值当作真实通道的监督真值。

`feature/integrated-market-research` 已有策略编辑器、历史版本、回测任务、结果审计及 Python 研究接口，但没有人工 K 线标注、盲测锁定、逐步揭示未来、标注修改记录或人工标签与客观标签分离的 schema。Human Training Lab 需要新增独立数据模型和页面状态机。

## V6 审查

### 可保留模块

- `daily.py` 的 60 日因子残差、同股历史结果、市场基准输入，可以作为客观学习特征的初始实现。
- `models.py` 的 Rebound、Entry、Confirm 三阶段拆分有利于把形态、日线筛选和盘中执行分开验证。
- `train.py` 的扩展时间窗口、双随机种子、10 个交易日的训练/校准/测试间隔和 `.npz` 权重格式值得保留。
- `test_reversal.py` 已有未来扰动测试、执行缓冲、持有期、冷却合并和权重检查。它可以扩展为 V7 的时间边界测试。
- `reversal.py` 的首次合格时点、105% 价格上限、5 分钟完整 K 线缓冲、`pass/unavailable/incomplete/watch` 结果状态适合作为执行日志基础。

### 需要修正或隔离的问题

1. **强行拟合通道**。V6 的 Rebound 通过历史价格序列输出上下轨，但没有独立训练目标判断“是否存在稳定双向结构”。因此随机游走、单边趋势和结构破坏也可能获得轨道输出。V7 需要 `structure_state` 和 `structure_valid` 两个独立输出，并允许 `UNKNOWN`、`NO_STRUCTURE`。
2. **通道有效性和交易吸引力混在一起**。触及下轨、预测未来上涨、等待后的执行分属三个目标。不能用 `p_first` 或触轨条件替代通道有效性。
3. **评分阈值是相对分位数**。V6 的第 75/80 百分位阈值是校准样本内的相对排名，不等于概率大于某个经济意义阈值。V7 必须报告 Brier、可靠性曲线、有效样本数和不确定性，不能把分数直接称作上涨概率或仓位。
4. **数据和样本偏差**。31 只自选股是事后固定样本，存在选择偏差。V7 的人工标注可继续使用这 31 只，但报告必须区分“个人自选股研究”和点时宇宙外推。若要比较泛化，必须引入预先登记的外部股票池或 QuantConnect 点时宇宙。
5. **模型复用造成研究自由度**。V6、V5、V4 已多次查看相同区间。V7 的人工融合应使用新的锁定样本，或者明确把其作为探索性研究，不能把融合后的结果继续标作独立样本外。
6. **人工标签不存在**。V6 没有人工判断输入，因此不能通过修改 V6 权重模拟“人机协同”。人工模型必须单独保存、单独训练、独立验证，再用时间隔离的基础模型 OOF 预测训练融合器。
7. **结果标签不可直接当交易收益**。V6 的 5%/10% 触及标签允许同一持有窗口内先跌后涨，并不等价于净盈利。V7 要增加实际成本后的净收益、MAE、MFE、持仓状态和同日冲突规则。

## Strategy 2 审查

### 值得复用

- `PivotQuantileBox` 明确使用右侧确认后的历史 pivot，边界冻结后不因后续价格重写，符合点时研究要求。
- `UNKNOWN`、`FORMING`、`STABLE`、`DECAYING`、`INVALIDATED` 生命周期适合成为 V7 结构标签。
- 失效线、上破完成、连续触及去重和重新激活规则均有明确时间定义。
- F1–F6 因子、单因子消融、`C_NO_WARN`/`C_WARN`/概率筛选/动态仓位的实验阶梯有较好的证伪纪律。
- 预注册 protocol、成本情景、Bootstrap、BH-FDR、Holdout 和失败标准都应保留。
- 合成随机游走、单边趋势和结构性反例测试应直接扩展到 V7。

### 不应直接照搬

- 60 日窗口、0.10/0.90 分位数、2.5 ATR、75% containment 等是研究协议参数，不能直接作为人工标签的“真值”。V7 应同时记录规则判定和人工判断，允许二者冲突。
- Yahoo Finance 本地面板仍有退市和历史成分 survivorship bias。Strategy 2 文档已经披露这一点，但不能把报告中的结果视为无偏泛化证明。
- QuantConnect Morningstar 当前分类字段存在回填污染风险，Strategy 2 的禁止字段清单应成为 V7 数据接入审计规则。
- 动态仓位依赖持仓、费用、滑点和现金约束。V7 第一阶段只研究信号与择时，不能提前把位置大小接入人工模仿模型。

## Integrated Research Workbench 审查

### 可复用组件

- `desktop/src/lab/types.ts`、`Lab.tsx`、`Editor.tsx`、`Results.tsx` 已提供策略、版本、运行、任务、结果和回测导航。
- `desktop/lab/store.py` 已具备 SQLite WAL、版本快照、源码摘要、结果压缩、运行状态和输入指纹。
- `desktop/research/` 已有 news、fundamentals、macro、industry、valuation、regime、signals 等模块，可作为 V7 融合接口的上游，不应在第一阶段直接混入形态模型。
- `desktop/docs/workbench.md`、`verification.md`、`backtest-report.md` 可作为审计页面和输出结构参考。

### 缺失的 Human Training Lab 能力

- 没有基于真实 K 线的上轨、下轨、有效通道和生命周期标注表。
- 没有 blind mode 的可见截止日、标签锁定和按交易日逐步揭示未来。
- 没有事后研究模式与可执行盲测标签的物理隔离。
- 没有人工修改历史、标注理由、置信度、风险等级、拒绝理由和比较选择记录。
- 没有人工标签版本、客观市场标签版本、数据快照指纹和训练集导出清单。
- 没有不确定性、人机分歧、随机样本和困难负样本的主动学习队列。

建议新增独立数据库表或版本化 JSONL，而不是复用 `strategies` 或 `runs` 表。最小表为：

- `label_sessions`：session_id、mode、symbol、timeframe、visible_end、dataset_fingerprint、created_at、user_id。
- `human_annotations`：annotation_id、session_id、channel_valid、market_state、lifecycle_state、upper_points、lower_points、decision、reason_codes、risk_level、confidence、locked_at、revision。
- `annotation_events`：annotation_id、event_type、before_json、after_json、event_time，用于保留修改记录。
- `objective_outcomes`：session_id、entry_convention、horizon、target/stop/time-out、net_return、MAE、MFE、data_complete。
- `model_predictions`：model_version、session_id、structure probabilities、market probabilities、human probabilities、fusion output、uncertainty、feature attribution。

## V7 研究闭环建议

1. **Phase 0 审计和固定协议**。保留 V6 权重，冻结 V7 的 universe、时间区间、执行、成本和标签版本。先运行合成随机游走、单边趋势和已知震荡路径。
2. **Phase 1 纯形态模型**。比较 PivotQuantileBox、分位数回归、LightGBM/MLP、HMM/HSMM 和变点检测。首要指标是 `NO_STRUCTURE` 误识别率、结构状态宏平均 F1、触底后的净收益，而不是单一胜率。
3. **Phase 2 Human Training Lab**。先做真实历史回放、日线/分钟 K 线、盲测锁定、逐步揭示、事后研究隔离和 JSONL/SQLite 可追溯导出。人工标签初期至少保留随机样本、模型高不确定性样本和人机分歧样本。
4. **Phase 3 人工模型**。训练行为克隆模型和偏好模型，加入 confidence calibration。人工标签不足时只输出 `cold_start`，不能假装模型已学会用户经验。
5. **Phase 4 人机融合**。只使用各基础模型的滚动 OOF 预测训练 Stacking/条件权重。对人类经验设置可被市场结果降低到接近零的权重，融合器本身也必须在独立 Holdout 上评估。
6. **Phase 5 经济价值**。比较立即、15/30/60 分钟、次日和放弃。使用真实可执行成交价、费用、滑点、现金、持仓成本和风险敞口。买入和卖出分别建模。
7. **Phase 6 多源信息**。为 news、fundamentals、macro、industry 统一接口，字段包含 observed_at、effective_at、source_time、valid_until、confidence、surprise、direction、decay_half_life、coverage 和 revision。长期估值与分钟择时必须保留不同时间尺度。

## V7 关键防泄漏检查

- 人工盲测标签必须在显示未来前锁定，服务端拒绝接收 `visible_end` 之后的行情特征。
- 事后标签不得进入 point-in-time 决策模型训练，除非明确作为隔离的形态预训练并单独报告。
- 每个基础模型的 OOF 预测必须在融合训练之前生成，融合器不能读取基础模型训练集的 in-sample 预测。
- 结构 pivot 需要右侧确认，确认延迟必须写入 `available_at`。
- 新闻、财报、宏观数据分别记录观测时间、官方发布时间、修订时间和系统抓取时间，不能以当前修订值回填历史决策。
- 训练样本必须按股票和事件进行 purge，冷却合并不能让同一 episode 的未来结果出现在前一条样本的特征中。
- 任何调参后必须重新锁定 Holdout。不能在查看 Holdout 结果后调整通道、阈值、费用或标签定义。

## 建议的第一阶段可交付物

- `research/reversal-v7/protocol.md`：锁定数据、标签、执行、时间隔离和失败标准。
- `research/reversal-v7/shape.py`：纯形态特征、无结构拒绝、状态机和合成数据测试。
- `research/reversal-v7/human_schema.py`：人工标注 schema、revision log、盲测锁定和导出。
- `research/reversal-v7/fusion.py`：OOF 预测融合接口，初期只允许结构模型、V6 市场模型和人工模型。
- `research/reversal-v7/evaluate.py`：A–F 对照、校准、Bootstrap、净收益、MAE/MFE 和拒绝率。
- `research/reversal-v7/tests/`：未来扰动、盲测不可见性、pivot 延迟、episode purge、融合 OOF 和合成反例测试。

第一阶段不应修改客户端交易信号，也不应接入新闻/基本面/宏观输入。先把纯形态、人工标注、客观标签和 OOF 融合闭环跑通，再决定是否进入客户端。
