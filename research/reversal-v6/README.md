# Reversal V6 · 日线反弹与盘中确认

An offline PyTorch research model for screening daily reversals and timing entries with completed five-minute bars. This directory includes training, calibrated walk-forward weights, replay and offline tests. Bring your own licensed market data. The MIT license in this directory covers its original code, documentation and weights only.

V6 把一次反弹研究拆成三个问题。股价是否触及学到的下轨？同股历史和因子残差是否支持反弹？盘中是否出现可以按预定条件成交的时机？本目录可独立运行，无需桌面端、API 密钥或券商账户。

## 快速检查

使用 Python 3.12，在本目录运行。测试只用人工构造的短序列验证程序行为，测试序列不参与研究结果。

```sh
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python -m unittest -v
```

## 用自备行情回放

将下表中的四个文件放在同一目录。以美国常规交易时段、美东交易日为准。日期格式为 YYYY-MM-DD。分钟数据须按交易所实际开市日历切分，不含盘前盘后。

| 文件 | 字段与约定 |
|---|---|
| symbols.txt | 以空白分隔的研究标的，必须包括 SPY、QQQ。顺序决定分钟张量的第一维及训练抽样顺序 |
| daily.csv | day,sym,o,h,l,c,v,factor。日线开高低收、成交量与拆股累计因子，包含研究标的及 SPY、QQQ、SOXX、XBI、IEF、VIXY。六个基准每个交易日都需有记录 |
| sessions.csv | day,bars。每个交易日一行，正常交易日 78 根，提前收盘日 42 根 |
| minutes.csv | day,sym,slot,o,h,l,c,v,vwap。仅研究标的，slot 从 0 开始，0 表示 09:30 至 09:35。缺失的整根线省略 |

日线与分钟线的价格和 VWAP 使用同一连续股本口径。拆股生效时，将当日及此后原始价格乘以截至当日累计的新旧股数比，成交量除以该比值。factor 保存该比值，用于还原模拟成交时的报价。无拆股时可省略该列。不要用未来才生效的调整填补过去。日线缺失可省略该股票当日记录。请自行检查代码更名、停牌及异常数据。

```sh
python reversal.py pack ./data
python reversal.py replay ./data --output results
python reversal.py train ./data --fold 2-3 --output trained
python reversal.py replay ./data --weights trained --output results-refit
```

pack 将 CSV 转为 lengths.npy 和 sip.npy，重复执行会重建这两个文件。后者维度为标的数 × 交易日数 × 78 × 6，最后一维为开高低收、成交量和 VWAP。日期升序，缺口及提前收盘后的时段为 NaN。更换标的、排序或日历后重新执行 pack。输出目录须为新路径。

replay 只处理 [folds.json](weights/folds.json) 中各自的验证区间。若只在部分时段回放，至少提供之前 60 个交易日和之后 10 个交易日，建议前置一年以上以积累历史特征。截短区间可能改变历史统计和连续信号的合并边界。单独运行某一期时，合并从该期开始。训练需覆盖所选期的全部分界日期，并在训练截止日前提供足够历史。省略 --fold 将依次重训全部八期。若要研究其他年份，可另存一份 folds.json，设置新的非重叠日期范围，使用 --weights 指向其所在目录并重新训练。训练时重新估计阈值。

- daily_predictions.csv 包含日期、下轨、次日开盘买入后先涨 5% 的估计概率 p_first 和日线信号 signal。下轨价格采用连续股本口径。
- episodes.csv 每轮一行，entry、et 和 price 表示美东模拟入场日期、时间及原始报价。score 为盘中先涨与先跌概率之差。repeats 仅供事后统计。
- scored 表示观察期完整，pass 表示未满足条件，unavailable 表示无可用执行点，watch 表示监测尚未结束，pending 和 incomplete 表示已入场但观察期未满或行情不全。

## 模型与时间边界

1. [日线特征](daily.py)与[神经网络](models.py)使用此前 60 日的 OHLC 学习通道端点，并用滞后多因子回归残差、历史波动和同股已到期结果判断反弹。日线收盘后，触及下轨且先涨概率达到校准期触轨样本第 80 百分位才产生候选。
2. [分钟模型](minute.py)将最近最多 12 根已收完的五分钟线编码，结合量价、跳空、VWAP、基准和历史信息。每只股票首个信号及其后 10 个交易日合并。前三个交易日，在开盘后 15、30、60、120、180、300 分钟检查。先涨概率减先跌概率须达到校准期第 75 百分位和零二者中的较高者。
3. [执行回放](reversal.py)在观察结束后多等待一根完整 K 线，以其后首根线开盘价模拟成交。观察末价和成交价都不能超过信号收盘价的 105%。仅取首次合格机会。执行日前缀缺线或分钟开盘与日线开盘偏差超过 1.5% 时停用该观察点。时间、限价、合并窗口及阈值分位数均为预先指定的规则。
4. [训练](train.py)按时间扩展，训练与校准、校准与测试之间各隔至少 10 个交易日。未来收益仅用于监督目标和事后评估。同股历史标签滞后 11 日。两组随机种子为 137 和 641。每期 NPZ 含通道、日线判断、分钟确认三个阶段的纯数值参数，读取禁用 pickle。
5. weights/final.npz 是截至 2026-12-30 的全样本分钟研究权重，未校准，不参与历史回放。可用 python reversal.py final ./data --output trained-final 重训。不可用该权重倒推早期表现。

## 历史研究记录

原研究使用本地 31 个标的，8 个验证窗口覆盖 2018-12 至 2026-12 的部分交易日。636 轮合并机会中，550 轮有完整的模拟入场及结果。下表统计入场后的盘中触及情况，截止日按原始日线信号计算，晚入场的观察时间更短。

| 统计量 | V6 |
|---|---:|
| 第 5 个交易日结束前曾涨 5% | 44.91% |
| 第 10 个交易日结束前曾涨 5% | 64.18% |
| 第 10 个交易日结束前曾涨 10% | 36.36% |
| 入场前三个交易日内曾跌 5% | 39.27% |
| 观察期内曾跌 5% | 60.91% |
| 持有至截止日收盘的逐笔平均涨跌 | +0.92% |

上下阈值可在同一轮内都被触及。入场日仅从成交线起计，同根线双触发或后续同日双触发的先后顺序保留为未知。触及率无法直接表示盈利概率。结果未扣交易成本，未模拟盘口、滑点和资金约束，存在自选样本偏差及多轮研究复用历史样本的问题。原始行情、个人名单、逐笔记录和密钥均未公开，使用其他数据时结果会不同。仅供研究，不作投资建议。
