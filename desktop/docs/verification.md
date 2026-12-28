# v0.1 本机验收记录

> 本文记录当时的本地验收过程。文中提到的本地输出文件和旧版专用文件未随本版源码发布。

2026-12-26，macOS 27.0，Apple Silicon，Xcode Command Line Tools，Rust/Cargo 1.101.0，Node 24.14.0，npm 11.6.2。Rust 使用默认用户目录，Node 和 npm 只安装在项目的 .tools 中，未改 Shell 启动文件。旧项目仅参考本地 stock-radar 的中文说明，未改写、提交或推送。

## 真实源与计算

核对了下载器 README、公开存储实现、发布分区、临时目录、文件占用和实表。未读取密钥，未触发下载。未发现行情文件写入句柄。行情为 Alpaca SIP，2016-01-04 至 2026-12-24，共 11 个年分区每口径。未复权 29,012,864 条、23,453 个代码，拆股和全复权各 28,880,535 条、23,301 个代码。AAPL 三个口径各 2,761 条。全复权源有异常值，客户端过滤后绘图。下载器审计报告记录了 712 个失败记录，不能据日期推断全市场完整。应用不打开下载器的 DuckDB 或 SQLite 状态库。

| 检查 | 实测结果 |
| --- | --- |
| npm test | 前端 4 组通过，覆盖均线历史不足、无未来填充、日期、搜索和报价精度 |
| bash scripts/test.sh | Rust 4 组通过。隔离 Parquet 覆盖空库、缺列、中文空格路径、切换数据源、发布中、重复日、停牌缺口、零量、异常、节假日短周、跨月分页、价格及自选截断 |
| 周五暴涨用例 | 回放周三最高 14、量 21。周五才变为 999 和 1,021，重复日采用最新有效记录 |
| 脚本 scripts/verify.py | 单独运行默认跳过的 local_sample 集成测试，另用 Python DuckDB 只读逐日记录、按固定日期范围用 Python 首末值、极值和加总复算。AAPL、MSFT、NVDA 三种口径各核对 11 月 27 日、11 月 23–27 日短周（4 日）、11 月整月（20 日），27/27 组日期、天数与 OHLCV 一致 |
| npm run package | tsc --noEmit、Vite、Tauri release 成功。Vite 忽略 lucide-react 中的 use client 指令，图标在实机正常。主程序和 DuckDB 均 arm64，本机 ad hoc 签名通过 codesign --verify --deep --strict |
| Finder 与本机操作 | 从 Finder 双击启动，原生选择器切至 parquet 再切回 US_Equities，⌘K 搜索 GOOGL，日 / 周 / 月、回放、右方向键跨周末、加入自选、⌘Q 重开均通过。成功恢复 GOOGL 和路径，之后清理测试项。最终从 ~/Applications 双击打开，停留在 AAPL 日线 |
| 离线 | 单独用 sandbox-exec 对安装版施加 deny network*，未断开整台 Mac 网络。成功启动、切股、切换全复权再还原、逐根回放并查看周月线。11 月 30 日周一的周K只有当天 1 条，月K有 20 条。无 Vite 服务器、无应用监听端口 |
| 时间 | 最终安装包禁网运行，WebView 导航开始至图表提交后第二次动画帧为 846 ms。MSFT、NVDA、AAPL 三次切股从发出查询至同一绘制检查点分别为 55、61、46 ms。均为本机单次抽样，系统缓存可能已热，不含 Finder 调起进程时间。设置页可查看本次运行的采样 |

在项目目录复测，真实数据核对使用本机已有的 Python DuckDB。仅核对脚本依赖 Python。

```sh
export PATH="$PWD/.tools/bin:$HOME/.cargo/bin:$PATH"
npm test
bash scripts/test.sh
export MARKET_ROOT="$HOME/QuantData/US_Equities"
"$MARKET_ROOT/.venv/bin/python" -IB scripts/verify.py
npm run package
codesign --verify --deep --strict "$HOME/Applications/Sell the News.app"
```

## 界面验收

使用原生窗口辅助功能与窗口截图核验 1280×800 和 940×600。Browser 插件不可用，另以 Playwright 1.66.1 在本机 Chrome 内拦截请求，直接提供构建产物并模拟 Tauri IPC 响应，隔离检查 840×540、920×600、1280×800、1586×992。测试含拖动补历史、重置、快速切股乱序返回、回放、侧栏折叠及均线开关。页面标题正确、无白屏、无错误覆盖层、无控制台错误或警告、主要控件未溢出。模拟层未进入安装包。

用 view_image 对照 设计参考（`concept.png`）、同尺寸浏览器渲染和最终实机图。已检查顶栏周期按钮、侧栏选中行、等宽数字、深色网格、三色均线、成交量共轴、底栏及回放条。修正了系统窗口按钮垂直位置和缩放后的区间刷新。首屏沿用主要标签，实际行情替代示意数值，自选明确为「日涨跌幅」，可见区间显示起止日，增加本地读取时间，保留 TradingView 署名。紧凑窗口收起品牌并移动侧栏按钮。未见影响使用的布局偏差。

主界面（`screenshots/main.png`） · 历史回放（`screenshots/replay.png`） · 紧凑视图（`screenshots/compact.png`）

## 仍有边界

未人为启动或中断下载器制造真实写入竞争，更新保护用隔离目录模拟。目录交换期间若分区变化会要求刷新。未验证其他 macOS 版本、Intel 或跨机器分发。应用采用本机签名，未公证。名单与复权的历史偏差详见 README。
