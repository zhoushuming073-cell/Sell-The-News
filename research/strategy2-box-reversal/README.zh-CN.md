# 策略二｜美股箱体反弹与失效预警（QuantConnect Cloud 可复现研究项目）

> **研究边界**：本项目仅用于美股多头短线的量化研究与历史回测（允许长期空仓），严禁在未经 QuantConnect Cloud 点时（Point-in-Time）独立验证前连接实盘券商或部署实盘交易。

## 1. 核心研究问题

> 两只美股今天都在各自箱底附近，过去也都反弹过多次。仅凭今天收盘前已经知道的信息，能否提前判断哪只仍具备修复能力，哪只正在从区间震荡转向单边下跌？这种概率区分在扣除真实交易费用、滑点、整股约束与现金限制后，能否改善资金分配？

## 2. 目录结构

```text
research/strategy2-box-reversal/
├── README.md                    # 英文说明、云端部署指南与参数表
├── README.zh-CN.md              # 中文说明、云端部署指南与参数表
├── protocol.md                  # 事前研究协议与版本变更日志（v1.0.0 -> v1.0.3）
├── factors.md                   # 六因子 F1–F6 精确定义、假设、缺失处理与二期研究计划
├── experiments.md               # 完整分层实验记录（A–E、留一消融、Dev/Val/Holdout、Bootstrap CI）
├── quantconnect/                # 可直接导入 QuantConnect Cloud 的独立 Python 项目（单文件均 < 30 KB）
│   ├── main.py                  # QCAlgorithm 主入口（零改码参数切换、点时动态股票池、公司行为处理）
│   ├── config.py                # 策略参数与单一来源费用/滑点模型（严防重复扣费）
│   ├── box_models.py            # Bar、FrozenBox、ShadowBounds、BoxState、TouchEvent 数据结构
│   ├── box_engine.py            # 主方法（确认拐点+分位数箱体）与稳健性方法（分位数通道箱体）
│   ├── factors.py               # 严格因果的 F1–F6 因子实现（零未来泄露、点时 SPDR 行业代理）
│   ├── state_machine.py         # 生命周期状态机（FORMING/STABLE/DECAYING/INVALIDATED）与 A–E 闸门
│   ├── probability_model.py     # 严格滚动校准的分层经验贝叶斯与纯 NumPy L2 逻辑回归（OOF Platt 校准）
│   ├── position_sizer.py        # 满足反事实单调性的美元净期望仓位模型与固定仓位对照
│   └── strategy_core.py         # 研究端与云端逐字节共享的日频策略内核
├── src/                         # 本地实证回测引擎、Yahoo Finance 数据缓存加载器与报告生成器
├── tests/                       # 23 项单元测试、反事实仓位测试、5 组合成重放测试与研究/云端一致性测试
└── reports/                     # 获准公开的聚合结果、三层研究报告与 5 组逐日重放记录
    ├── aggregate_results.json
    ├── research_report.md
    └── replay_cases.md
```

## 3. QuantConnect Cloud 导入与运行步骤

[`quantconnect/`](quantconnect/) 目录共 9 个 `.py` 文件，**每个文件均小于 30 KB**（完全符合 QuantConnect 免费版每项目 25 文件、单文件 32 KB 的配额限制），且仅依赖 LEAN `AlgorithmImports`、Python 标准库与云端内置的 `numpy`。

### 逐步操作说明
1. 登录 QuantConnect Cloud Algorithm Lab，新建一个 **Python** 项目（例如 `SellTheNews_Strategy2`）。
2. 将 [`quantconnect/main.py`](quantconnect/main.py) 覆盖复制到云端项目的 `main.py`。
3. 将 [`quantconnect/`](quantconnect/) 中的其余 8 个 `.py` 文件原名新建/上传到**同一项目根目录**：
   `config.py`、`box_models.py`、`box_engine.py`、`factors.py`、`state_machine.py`、`probability_model.py`、`position_sizer.py`、`strategy_core.py`。
4. 在 QuantConnect IDE 右侧 **Parameters（项目参数）** 面板中配置实验参数（**无需修改任何源代码**）：

| 参数名 | 默认值 | 可选值与用途 |
|---|---|---|
| `experiment_mode` | `E` | `A`、`B1`–`B6`、`B6_ALT`、`C_NO_WARN`、`C_WARN`、`C_LOO_F1`–`F6`、`D`、`E`、`E_MATCHED` |
| `single_factor` | `none` | 当 `experiment_mode=B` 时可填 `F1`–`F6` 选择单因子 |
| `start_date` | `2016-01-01` | 回测开始日期 `YYYY-MM-DD`（代码自动向前预热 200 个日历日） |
| `end_date` | `2025-12-31` | 回测结束日期 `YYYY-MM-DD` |
| `initial_cash` | `100000` | `100000`（主场景）或 `300`（小额合成压力情景） |
| `cost_scenario` | `standard_10bps` | `standard_10bps`、`standard_5bps`、`standard_20bps`、`small_300_synthetic`、`zero_cost` |
| `slippage_bps` | *（空）* | 可选单边滑点基点覆盖值（如 `5`、`10`、`20`） |
| `universe_size` | `150` | 每日流动性前 N 只美股（`price > $5`、`dollar_volume > $10M`、上市满 `90` 天） |
| `box_method` | `pivot_quantile` | `pivot_quantile`（主方法）或 `quantile_channel`（稳健性对照方法） |
| `prob_model` | `calibrated_logistic` | `calibrated_logistic` 或 `hierarchical_eb` |
| `exposure_scale` | `1.0` | `E_MATCHED` 敞口匹配固定仓位对照的缩放系数 |

5. **建议云端运行顺序**：
   - **第一步（短区间冒烟测试）**：设置 `start_date=2023-01-01`、`end_date=2023-06-30`、`universe_size=60`、`experiment_mode=C_WARN`，检查 Debug 日志中的 `[INIT]` 与 `[SUMMARY]` 漏斗计数，确认动态选股、预热、次日开盘 MOO 成交、费用与退出链路完全正常。
   - **第二步（正式分层对照）**：在 `2016-01-01`–`2025-12-31`（`standard_10bps`）依次跑完 `A`、`C_NO_WARN`、`C_WARN`、`C_LOO_F4`、`D`、`E`、`E_MATCHED`，并补充 `small_300_synthetic`（`initial_cash=300`）压力测试，将真实云端结果反馈用于二期迭代。

## 4. 本地测试与结果复现命令

```bash
# 运行全部 23 项单元测试、反事实仓位测试、5 组重放测试及研究端/云端一致性测试
pytest -v research/strategy2-box-reversal/tests/

# 复现 2016–2025 本地实证回测（自动拉取 Yahoo Finance 公开日线至被 gitignore 的 data_cache/）
python3 research/strategy2-box-reversal/src/run_research.py --stage primary
python3 research/strategy2-box-reversal/src/run_research.py --stage stress
python3 research/strategy2-box-reversal/src/run_research.py --stage robustness

# 由 reports/aggregate_results.json 重新生成全部 Markdown 报告
python3 research/strategy2-box-reversal/src/generate_reports.py
```

## 5. 验证状态与核心局限

| 验证层级 | 状态 | 说明 |
|---|---|---|
| Python 语法检查（`py_compile`） | **PASSED** | `quantconnect/` 全部 9 个文件（均 `< 30 KB`）与 `src/` 均通过编译 |
| 单元测试、重放样例与云端一致性（`pytest`） | **PASSED (23/23)** | 覆盖窗口截断、未来扰动不变性、触底去重、边界冻结、252 日平稳性、冷启动、标签成熟隔离、反事实仓位、`$300` 固定费用拒单、2 拆 1 拆股、跳空、同根 K 线冲突、5 组重放与研究端↔`main.py` 逐字节一致性 |
| 本地历史面板实证（`123` 只美股，`2016–2025`） | **PASSED** | 完整三层实证结果见 [`reports/research_report.md`](reports/research_report.md) 与 [`experiments.md`](experiments.md) |
| 本地 LEAN CLI 执行 | **NOT_RUN** | 当前远端 VM 未安装 LEAN CLI / Docker 引擎 |
| QuantConnect Cloud 编译与真实云端回测 | **NOT_RUN** | 当前环境无 QuantConnect Cloud 凭据；已按云端配额与 API 规范交付可直接导入的完整代码包 |

**主要局限声明**：
- 本地实证面板来自公开 Yahoo Finance 拆股复权日线，不含历史退市股票，因此相较 QuantConnect Cloud 的 Morningstar / US Equity Security Master 点时股票池仍存在**残余幸存者偏差**（虽已刻意纳入大量多年结构性下跌标的如 `INTC`、`BA`、`PYPL`、`ZM`、`PTON`、`TDOC`、`PARA`、`VFC`、`M`、`KSS`、`AAL`、`MRNA`、`NVAX`、`PLUG`、`ENPH`、`RIVN` 等以缓解偏差）。
- 经核对 QuantConnect 官方文档，Morningstar 的 `AssetClassification` 行业代码与 `DelistingDate` 字段在历史日期上均为当前值回填；因此 `quantconnect/main.py` 严格禁止使用此类回填字段，改用 `symbol.id.date` 控制上市时长，以 `Delisting`/`SymbolChangedEvent` 处理退市与更名，并以 9 只 1998 年上市的 SPDR 行业 ETF 做严格点时预冲击相关性回归来计算 F6。
- 首轮交付完全脱离新闻接口、付费外部 API 与私有本地数据独立运行；二期候选因子规划见 [`factors.md`](factors.md)。
