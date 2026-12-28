# Backtest Lab · 策略开发手册

## 运行第一个策略

在行情窗口按 ⌘2，打开「策略管理」。选择「双均线交叉」，点「配置回测」，核对 SPY、2022-01-01 至 2025-12-31、100000 USD、未复权、每日、次日开盘、10 / 40 / 0.9。点「开始回测」并在确认框检查版本与任务数。完成后点「查看」。按 ⌘1 返回行情。任务切换页面后继续运行。

建议先看「审计」的版本与数据质量，再读绩效。净值图下方拖动滑块选区间，滚轮缩放、拖动平移。点交易行，在同一行情图表里复盘买卖点和区间，右侧查看因素、理由和分红。图中按本次运行的价格口径读取当前行情源，若数据已更新，可能不同于历史成交记录。逐日回放从期末开始，点播放从首日重放，支持拖动和选日期。

on_close 回测的「股息可用日」默认为发放日。除息日持有的股息权益先进入应收，发放前不能用于买入。旧版预设或快照使用原除息日规则。全复权行情不另入账股息。详见[执行规则](engine.md)。

## 收盘时使用当天的 5 分钟数据

在「配置回测」选择未复权、指定池（最多 32 个代码），勾选「5 分钟研究数据」。此选项默认关闭。对 on_close 策略开放，原生 QCAlgorithm 接口保持原有日线订阅。以下片段可加入已有 on_close 函数。

```python
def on_close(ctx):
    bars = ctx.bars_5m("SPY")
    # 检查首半小时窗口，缺线时放弃该信号
    if len(bars) < 6 or bars[0].time[11:] != "09:30" or bars[5].finish[11:] != "10:00":
        return
    ctx.log(f"开盘半小时最高价 {max(b.high for b in bars[:6])}")
```

返回只读元组，按纽约时间升序，仅含当日常规时段。每根有 time、finish（YYYY-MM-DDTHH:MM，左闭右开）、open、high、low、close、volume、trades 和 vwap（可为空）。未启用或请求池外标的会报错。单日缺行情返回空元组，区间内全池无分钟数据则任务失败。缺线不插值，审计中的 minuteGaps 按缺线的证券日计数。不要假设每天都有 78 根。提前收市日通常 42 根。日线与分钟线可有不同的成交过滤和收盘竞价口径。

回调频率仍由日、周、月配置决定。收盘后才提供当日数据，不能按当天早盘价格回填订单。详见[分钟验收与边界](minutes.md)。

## 本地文件与版本

- 「新建」给出最小模板。修改名称和代码后按 ⌘S 保存。⌘F 搜索，行号旁可折叠，点底部错误跳到首处问题。运行时异常看任务的「原因 / 重试」。历史版本恢复会创建新版本，已完成的运行保留当时源码。
- 用「导入 .py」选 UTF-8 脚本，或「导入项目」选含 main.py 的目录。入口也可单独命名 strategy.py 或 algorithm.py，导入后统一叫 main.py。辅助文件按相对路径保留，支持根目录模块和带 __init__.py 的包，使用绝对模块名导入。仅收集 Python 文件，跳过隐藏项、构建产物、虚拟环境和符号链接。最多 150 个文件、2 MB、12 层。没有自动安装依赖、加载任意二进制或资源的功能。
- 「打开策略目录」进入 `~/Library/Application Support/com.sellthenews.desktop/Lab/Strategies`。可用 Codex 或其他工具在这里编写单文件或 main.py 项目。点击「读取策略目录」后选择条目，载入副本。外部修改后重新载入。保存不会回写外部文件。
- 静态检查使用 AST、语法编译和字面量提取，不执行模块顶层。仅确认后才在独立进程加载。仅使用可信代码。策略只能在任务临时目录写入文件，禁止联网和派生子进程，限制读取用户目录，能读授权的整组行情分区。这不保证对抗恶意代码、阻止主动读取未来分区或资源耗尽。不要在源码中保存凭据。内置 CPython 3.13 的精简标准库、NumPy 2.3.5、pandas 2.3.3、LEAN Python API 和本地项目模块可用，无 pip 环境。

## 原生 Python 策略

客户端 0.5.0 使用 LEAN。可从项目导入含一个 QCAlgorithm 子类的 main.py。采用小写 initialize、on_data、on_order_event 和 on_end_of_algorithm。使用 get_parameter 获取界面参数。导入时只做静态检查，用户确认后才加载代码。

```python
from AlgorithmImports import *

class SpyStudy(QCAlgorithm):
    def initialize(self):
        self.settings.daily_precise_end_time = True
        self.asset = self.add_equity("SPY", Resolution.DAILY, fill_forward=False,
                                     data_normalization_mode=DataNormalizationMode.RAW).symbol
        self.size = int(self.get_parameter("shares", "1"))
        self.sent = False

    def on_data(self, data):
        if not self.is_warming_up and not self.sent and data.bars.contains_key(self.asset):
            self.market_on_open_order(self.asset, self.size)
            self.sent = True
```

在面板指定起止日期、资金、基准及供数范围，股票池包含源码订阅的标的。日期与资金在 initialize 后由面板设置，避免在源码中重复定义。原生策略自管交易、复权、结算和风控。研究参数需有常量名称。原生脚本的 debug 和自定义图表不会自动等价转入客户端候选和复盘字段。

目前仅支持本地美股日 K 文件。预热可使用起始日前至多 400 个自然日的本地记录，受源数据边界约束。没有 QC 云端基本面、通用 add_universe、Research、分钟或实时服务。使用全市场日线横截面时采用下方的 on_close 接口。外部依赖、云端 Object Store 和所有 QC 策略并未逐项兼容。

## 兼容已有策略的日线接口

```python
PARAMS = {"window": 20, "weight": 0.7, "enabled": True}


def on_close(ctx):
    if not ctx.params["enabled"] or "SPY" not in ctx.bars:
        return
    n = ctx.params["window"]
    closes = ctx.history("SPY", n)
    if len(closes) < n:
        return
    average = sum(closes) / n
    distance = closes[-1] / average - 1
    ctx.candidate("SPY", distance=distance)
    if distance > 0 and "SPY" not in ctx.positions:
        ctx.target("SPY", ctx.params["weight"], "站上均线", distance=distance)
    elif distance <= 0 and "SPY" in ctx.positions:
        ctx.close("SPY", "回到均线下方", distance=distance)
```

PARAMS 必须是入口文件顶层的普通赋值，键为合法标识符，值为数值、布尔或字符串字面量。读取 ctx.params 获取覆盖值。仓位 0.7 表示 70%。引擎面板的仓位、止损等按百分数填写。费用和滑点输入基点，1 bp 为万分之一。权重等策略参数与引擎上限分开，前者表示目标，后者执行约束。

| 接口 | 语义 |
|---|---|
| ctx.date / cash / receivable / equity | 交易日 ISO 日期、收盘可用现金、应收股息及含应收的资产 |
| ctx.bars[s] | 当日有效 OHLCV，属性 open / high / low / close / volume。缺行情时没有该键。全市场包含有日线的各类证券，非指数成分 |
| ctx.history(s,n) | 含当天的最近 n 次有效收盘，最多 512 条。返回副本，缺失不补齐，原价模式在拆股日换算旧历史 |
| ctx.positions / state | 持仓股数的只读映射与策略私有字典。每个 Run 从空状态开始 |
| ctx.target(s,w,reason,**factors) | 按目标权重调仓。默认 T 收盘锁量，T+1 开盘执行。整股目标向下取整 |
| ctx.order(s,qty,kind='market',price=None,reason='策略委托',**factors) | 增量股数，正买负卖。market 按配置，open / close 指定次日开 / 收，limit / stop 需价格，take 仅卖出 |
| ctx.close(s,reason,**factors) / ctx.liquidate(reason) | 指定持仓或全部持仓目标归零 |
| ctx.cancel(s) | 撤回本轮尚未提交的请求，不能撤销已成交或强制风控 |
| ctx.candidate(s,**factors) / ctx.log(text) | 保存候选、因子及日志。概率可用 probability=0.62 等自定义字段，所有值必须能以有限 JSON 表示 |

每天更新历史和保护单。on_close 只在所选频率的首个区间交易日调用，包括区间首日。每轮每代码一张单，重复单拒绝。未成交 DAY 单当日失效。历史不足由策略负责跳过。不要把过往状态原样用于新一折。交易明细按 FIFO 批次配对，部分卖出会产生独立平仓记录。

## 示例与研究流程

六个例子位于 [lab/templates](../lab/templates)。SPY 买入持有保留 5% 跳空缓冲。双均线按快慢线相对位置持仓。箱体按收盘在窗口内相对位置交易。多股等权建议选择 MSFT、NVDA、AAPL 并按月调仓。动态仓位按 20 日波动和趋势控制敞口。截面动量建议先试 2024 年 1 至 2 月、全市场、周频。代码与股票池可分别修改。

1. 在「回测配置」先定基准、时段、股票池及成本。用「保存预设」复用。历史任务的「复制配置」应用到当前策略版本，「按快照重跑」用原始代码和参数重新读取当前行情。
2. 「参数实验」支持一个或两个数值轴。网格穷举，随机搜索用指定种子对离散组合不放回抽样。成本压力替换成交额费率与单边滑点，保留固定和每股费用。因子消融对同一布尔参数开关各跑一次。路径敏感性需同时设置止盈与止损。
3. Walk-forward 按自然月滚动。预览各折日期，确认后按队列执行。训练集总收益前两组进入验证，验证收益最高者进入样本外，同收益按预先生成的编号优先。每段重新从初始资金、空持仓和空历史开始。样本外步长等于测试段长度，尾部不足整折跳过。任一上游组合删除、取消、失败或条件不一致，下游停止选参。每次样本外都独立保存，不将重新建仓的折拼成可交易曲线。
4. 所有任务均有独立 Run ID，可备注、重命名、归档、删除。多组对比最多八条曲线，按真实日期对齐，异条件只并列展示。不要看完样本外再反复调参并宣称独立验证。狭窄候选集、短窗口和零成本容易高估效果。
5. 一批最多 128 个任务，串行运行。适当缩小候选日志，累计请求、候选、日志和每日持仓超过 25 万条时中止。退出应用会停止子进程，下次进入实验室将残留队列记作中断，不静默执行源码。重试会创建新 Run。备份时退出后复制整个 Lab 目录。

## 0.4.2 日终接口

- `ctx.config` 是只读的引擎标量配置。策略参数继续从 `ctx.params` 读取。
- `ctx.actions` 只含当前交易日的公司行动。拆股元组为 `(代码, "split", 新股数/旧股数)`，现金股息为 `(代码, "dividend", 金额, 发放日)`。账户已完成记账。策略只需调整自管历史。
- `ctx.fills` 仅包含本日实际成交的只读记录，字段为 symbol、qty（买正卖负）、fill（含滑点的成交价）、fee、phase。需要跟踪每个交易日时选择每日回调。
- 佣金在固定、每股和比例费率相加后应用单笔最低金额 feeMin，最后按成交额乘 feeCap 封顶。feeCap 在界面以百分比显示，配置中为小数，0 表示不封顶。两个新增项默认均关闭。
