# 美股行情页的成交价

主图标题、自选和热度 100 的价格使用 Alpaca 返回的最近一笔有效成交，单位为美元。主图下方的开高低收和均线仍按所选周期、复权方式和历史文件显示。切换自选列表的价格列可以对照本地日收盘，主图标题保留当前股票的成交来源。热度排名与成交额沿用原榜单，悬停可见公司、榜单成交额、行情来源和成交时间。

## 行情源和时段

- 只使用本机既有的默认 Alpaca 授权。[批量快照接口](https://docs.alpaca.markets/us/reference/stocksnapshots-1)先请求 SIP。仅当服务明确返回 SIP 订阅限制时，同一账号才改查 IEX。常规交易时段优先用该来源的成交推送，在盘前、盘后和推送断线时沿用同源快照。交易时段内每批约 3 秒校准一次，采样间隔内可能有多笔成交。报价以交易所时间为准，无法保证每次都取得新成交。
- SIP 汇总全市场，IEX 只反映一家交易所。IEX 可能长时间没有成交，价格可能偏离其他市场。涨跌以同一来源、成交日期的前一个交易日收盘为基准，成交缺失或无法连续核验前收时留空。来源差异见 [Alpaca 行情 FAQ](https://docs.alpaca.markets/us/docs/market-data-faq)。
- 通过 [Alpaca 交易日历](https://docs.alpaca.markets/us/reference/legacycalendar)读取当日常规和延长交易时间，使用纽约时区，按实际日历处理夏令时、休市和提前收市。IEX 的采集范围额外限制在美东 08:00 至常规收盘后一小时。参见 [IEX 交易时段规则](https://www.sec.gov/files/rules/sro/iex/2026/34-106810.pdf)与 [IEX 假期及提前收市公告](https://notifications.iex.io/tradingalerts/804)。日历无法验证时每 30 秒检查一次行情，界面显示“时段待核验”，不标实时。休市保留最近成交和时间，原代码范围每 10 分钟复查一次，开市边界提前唤醒。
- 只有当前交易时段内、距当前不足 60 秒、行情包收到不足 12 秒的成交才显示实时并启用翻价。旧成交、断流、时段未确认和休市都停止滚动。单场成交与全市场价格、历史复权和原始成交价之间可能有差异。
- 原有延迟 SIP 全市场快照继续单独供预盘研究和自选备用。备用列表明确标注延迟或缓存，至少有 15 分钟源延迟，加上批次、休市与缓存时间。历史回放关闭行情订阅，并隐藏当前热度榜和现价。

## 常规盘中的推送

交易日历确认进入常规交易时段且快照正常时，后台只为活动行情页建立一条同源股票 WebSocket 连接。默认权限下最多订阅 30 只，按选中代码、自选或热度榜可见行的顺序分配。其余代码继续使用原快照。更换列表时先退再订，离开页面会释放连接。股票连接与新闻的 `/v1beta1/news` 分属不同端点，互不改订。遇到连接或代码限额时保留快照，等待至少 5 分钟。参见 [Alpaca 行情订阅范围](https://docs.alpaca.markets/us/docs/about-market-data-api)和 [WebSocket 限额](https://docs.alpaca.markets/us/docs/streaming-market-data)。

每只股票在两次校准间只保留一笔更新，通过约 150 毫秒的窗口合并推送。此间隔用于减少界面重绘，无法承诺交易所到屏幕的总延迟。合格推送的筛选遵循 [Alpaca 最新成交口径](https://docs.alpaca.markets/us/reference/stocklatesttrades-1)和 [成交条件表](https://docs.alpaca.markets/us/docs/market-data-faq)，使用其中的保守子集。

- 确认同一来源且有成交、订正和撤销三个通道的订阅回执。按代码和交易带检查每项成交条件，仅当所有条件都能无条件更新分钟和日线开收盘价时才接受。零股、盘外、条件不明、报价或仅成交量更新一律交由原快照处理。
- [RFC 3339](https://www.rfc-editor.org/rfc/rfc3339) 成交时间保留纳秒精度排序，丢弃重复、乱序、明显超前或到达时已落后超过 3 秒的推送。界面用美东时间。当天首笔先于同日快照时，不沿用前一天的涨跌基准。
- 处理 [交易订正和撤销](https://docs.alpaca.markets/us/docs/real-time-stock-pricing-data) 时，按代码、成交场所和交易编号撤回受影响的价格。订正消息本身不产生新成交价。下一次有效快照或新合格成交负责恢复。确认更慢的快照与新推送冲突时，只在成交后 6 秒内短暂保留推送，随后以快照为准。
- `streamCount` 为当前已确认的推送订阅数量，`quotes[代码].ws` 为真表示当前这一笔来自筛选后的推送，`ts` 为成交时刻，`at` 为报价包的时间，均为 Unix 秒。推送断开后恢复同源快照。快照核验中断超过 10 秒则释放推送，等待重新确认来源和会话。

## 调度与数据隔离

行情工作区激活且绑定本机行情服务时，前端先监听 `stn:stock-quote`，再通过 `stock_subscribe` 发送订阅 ID 和代码列表。当前代码排第一，可见列表上下留少量缓冲，去重后最多 128 个。滚动合并请求，30 秒续订，离开工作区或隐藏页面时取消，90 秒无续订自动停查。

日历常驻进程通过独立线程合并请求。每轮批量查询，403 权限错误不轮换账号，429 遵循限额重置时间并至少等待 60 秒，其他连接异常逐步退避。订阅切换共用限速器。授权每 6 小时重新核验。消息只包含行情、订阅 ID、来源、时间与可显示的状态，旧 ID 的回包会被忽略。该通道只保留内存状态，不写研究数据库、预盘缓存、历史行情或回测输入。

## 验收

在具备项目 Python 依赖的环境中执行以下离线测试。界面测试使用本地 Chromium、项目开发服务器和模拟 Tauri 事件，不连接外部行情。

```sh
python -IB -m unittest discover -s tests/research -p 'test_market_live.py'
python -IB -m unittest discover -s tests/research -p 'test_market_stream.py'
python -IB -m unittest discover -s tests/research -p 'test_providers.py'
node tests/ui/market-live.mjs
node_modules/.bin/tsc --noEmit
```

2027 年 1 月 1 日美东休市时，本机默认授权只读核验结果为 SIP 订阅不足、IEX 成功，日历确认为休市。AAPL、SPY、QQQ、NVDA、MSFT、IWM、GLD、TSLA 均有最近成交。另行只读验证了 IEX 股票流的鉴权、AAPL 和 SPY 三类通道的订阅及退订。官方测试流的 FAKEPACA 测试代码返回带纳秒时间的成交，测试数据未进入客户端。常规盘中切换与动画使用模拟成交验证，实际盘中延迟有待开市后观察。
