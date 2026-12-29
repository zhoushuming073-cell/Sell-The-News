# Sell the News · 研究工作台

基于 0.6.0 的集成分支。行情窗口点击「研究」或按 ⌘3。进入时沿用行情的证券代码和回放截止时间。工作台内可以独立改变证券和截止时间，点「读取快照」。所有时间输入按纽约时间解释。清空时间并刷新可返回最新记录。

## Apple Silicon 安装

沿用[客户端构建要求](../README.md)。在仓库根目录执行

```bash
cd desktop
bash scripts/install-research.sh
bash scripts/rebuild.sh
open "src-tauri/target/release/bundle/macos/Sell the News.app"
```

安装脚本把研究用 CPython 3.12 虚拟环境放在用户应用支持目录，不会替换已有 3.13 或 LEAN。首次安装需要网络、可引导 uv 的 Python 和 pip。若 LightGBM 提示缺失 libomp，安装 Homebrew 的 libomp 后重试。不要覆盖原安装版，先从构建目录验证。仅使用行情和回测时可以跳过研究环境。依赖和许可证见 [requirements.txt](../research/requirements.txt)，[macOS 锁文件](../research/macos.lock)由 uv 按 arm64 / Python 3.12 解析。采用 3.12 是因为 pyqlib 0.9.7 提供 cp312 universal2 轮子，本次没有发现 cp313 macOS 轮子。

**Ollama 可选。** 在 desktop 目录单独执行下列脚本。脚本优先使用已经安装的应用，否则从官网下载 DMG，通过 macOS 签名和系统策略检查后安装在 `~/Applications`。再启动应用，下载约 6.6 GB 的模型，运行 list 和 show 验证。本脚本和下文的推理测试都不会在客户端启动、构建或研究环境安装时自动运行。

```bash
bash scripts/install-ollama.command
```

也可以自行从 [Ollama 官网](https://ollama.com/download/mac) 安装并启动，再手动运行以下命令。若希望禁用云功能，可为服务端设置 OLLAMA_NO_CLOUD=1。

```bash
ollama pull qwen3.5:9b
ollama list
```

在「数据与模型」点击「检测 Ollama」。若本地已有 qwen3.5:9b，工作台优先选中它。也可以改选其他已安装的本机模型。服务只请求 127.0.0.1:11434 的 tags 和 chat，拒绝 HTTP 重定向，不向模型提供工具。

安装研究环境并缓存苹果的 10-Q 后，可在 desktop 中运行本机检查。第二条命令会实际推理并写入一条分析记录。请在文本分析页对照原文核查推断。

```bash
python3 scripts/check-research.py
python3 scripts/check-research.py --symbol AAPL --analyze qwen3.5:9b
```

## 五条研究流程

1. **企业**　在「数据与模型」填入真实的 SEC 联系身份，选择每类 1 至 8 份。读取 10-K、10-Q、8-K 正文，按 accession、报告期、美元和期间长度匹配 Company Facts。点申报记录查看文本或发往本地分析。三表为常用科目摘要。10-Q 现金流按披露的财年至今口径展示，不从半年数猜单季度数。10-K 与 10-Q 分开展示，未推算 Q4。「较上条」仅比较相邻已缓存同类申报。
2. **宏观**　最新时点可点「免密钥预览」读取 FRED 官方 CSV。完整历史版本需要[免费 FRED Key](https://fred.stlouisfed.org/docs/api/api_key.html)，按需保存到 macOS 钥匙串。通过 fredapi 同步七条序列的全部发布版本，达到分页上限时拒绝导入。每条序列单独提交，界面显示最近 360 个观测期，空值不插补。CPI 与 PCE 是指数水平。
3. **文本**　选择已下载申报或粘贴新闻并填写公开时间。优先取管理层讨论，否则取正文，最多处理前 6,000 字符，分成最长 260 字符的候选片段，最多 80 条。模型选择证据编号，系统回填逐字原文。证据属于输入文本，不等于模型判断有充分依据。模型不能证明事件已经计价。粘贴内容未核实，链接不自动抓取。
4. **机器学习**　先选择客户端行情目录，需 raw、交易日历和公司行动分区。输入 2 至 32 个股票代码。Qlib DatasetH 分段，LightGBM 以近 5、20 日动量、波动、价格均线比、已披露毛利率和有 ALFRED 历史版本的 DGS10、FEDFUNDS、VIXCLS、UNRATE 预测未来 5 或 20 个交易日价格收益。自选池不是无偏历史股票池。仅校正拆股，未计现金分红。最近最多 1,250 个交易日，每 42 日重训，训练窗最多 504 日，测试最多 126 日，训练标签终点严格早于测试窗。每次运行输出模型、输入面板摘要哈希、末窗增益、逐日排名和误差。MAE 越小越好，零收益基准用于比较。
5. **产业链**　手工录入供应商、客户、证据、公开时间、有效区间与核验状态。仅「已核实」关系进入网络，箭头从供应商指向客户。展示度中心性、上下游计数、无向最短距离。跳数不代表收益或风险传导概率。事件关系按录入及公开时间较晚者可用，不反推此前市场已知。

## 研究服务与历史边界

- [Rust 指令](../src-tauri/src/workbench.rs)按需启动独立进程。一次一项任务，支持取消，退出时清理。密钥通过 stdin 传递，不写入策略或进程参数。前端不直接访问外部网络。取消不会回滚此前已成功保存的独立申报和序列。
- [Python 服务](../research/service.py) 通过标准输入接收 input 与 files，返回 ok 和 data 或 error。view、original 只读快照与原文，sec、macro、preview 采集数据，models、ai 访问本机模型，edge 写关系版本，train 构建实验。行情路径由 Rust 提供，研究进程不执行策略。策略沙箱与 LEAN 成交逻辑未改动。
- 本机存储位于 `~/Library/Application Support/com.sellthenews.desktop/Research/`。research.sqlite 的 raw 表按 SHA-256 保存解析后的申报正文、Company Facts 响应、宏观观测或 CSV 等来源内容。records 追加保存类别、证券或序列、业务键、统计期、公开及可用时间、抓取时间、来源、哈希和结构化内容。业务键对应申报编号、统计日期或关系双方。相同内容去重。历史读取按可用时点筛选再取最后版本。SEC 接受时间不等同实际传播时间，保守采用申报日次日纽约零点与已知接受时间较晚者。仅有版本日的 ALFRED 也从次日计入。免密钥 CSV 从不进入 ALFRED 或历史查询。AI 和模型结果只在生成后可见。
- 模型输出位于 `Research/models/<运行编号>/`。predictions.csv 包含 date、symbol、prediction、rank、horizon，不含未来收益。evaluation.csv 另含 realized，禁止用于信号。通过回测实验室「导入 .py」选择 main.py，使用相同股票池、日频、未复权和次日成交。示例仅在预测日对正预测排名第一的标的给出目标权重，空白日期无操作。导出代码包含整份样本外预测，依赖示例按 ctx.date 读取，不能阻止修改策略后主动查看未来。该接口不改变原有文件或网络权限。

## 验证

```bash
cd desktop
npm test
npm run build
"$HOME/Library/Application Support/com.sellthenews.desktop/Research/venv/bin/python" -m unittest discover -v -s tests/workbench
```

以下是 Linux 隔离环境的集成记录。浏览器截图使用编译后的 React 前端，测试桥将研究指令转到同一 Python 服务，未模拟原生交易。截图没有证明 Mac 应用已经验收。

| 检查 | 结果 |
| --- | --- |
| SEC | AAPL 的 10-K、10-Q、8-K 各两份。季度申报 [0000320193-26-000020](https://www.sec.gov/Archives/edgar/data/320193/000032019326000020/aapl-20260627.htm) 已解析，经营现金流为累计值 |
| 宏观 | 7 项 FRED 官方公开 CSV 联网成功。没有提供有效 API Key，ALFRED 只通过离线版本隔离、错误输入和预览隔离测试 |
| 文本 | 云端 Linux 上的 Ollama 用真实 AAPL 季报测试。qwen2.5:0.5b 可通过结构校验，也出现了内容截断和误判，不据此评估准确率。qwen3.5:9b 已在 Linux 上拉取并校验，首次加载进程被终止，启用内存映射后，完整结构化分析在 420 秒时超时。另取同一申报开头 1000 字符，限制输出为三种表格类型之一，成功返回 10-Q（含加载约 49 秒）。此项只验证短请求。未在个人 Mac 上安装或实测 |
| Qlib + LightGBM | [Plotly 公开历史数据](https://github.com/plotly/datasets/blob/master/stockdata.csv)的 AAPL、IBM、MSFT、SBUX 收盘序列转为 Parquet，按原数据日期构造日历，未添加公司行动。5 日有效 484 条，MAE 2.654% 对基准 2.663%。20 日有效 424 条，MAE 5.484% 对基准 5.072%。样本仅证明流程可用，不能证明超额收益 |
| NetworkX | 依据 [Apple 披露的 Broadcom 合作协议](https://www.apple.com/newsroom/2023/05/apple-announces-multibillion-dollar-deal-with-broadcom/) 手工录入一条边，验证方向及距离，不代表当前完整供货情况 |
| 客户端 | 12 个新增测试、原有 3 个 Python 和 4 个前端测试通过。TypeScript、Vite、Rust 的 aarch64-apple-darwin cargo check 通过。六个入口在浏览器联调中可切换，另检查了最小窗口。原生 Mac 链接、签名、钥匙串、Rust 运行测试、完整 LEAN 撮合和有效 FRED Key 未验收 |

## 后续范围

尚无完整 XBRL 科目树、跨公司评分、持续新闻订阅、ALFRED 分页续传、自动获取产业链、新闻情绪因子训练、动态历史成分和退市收益重建、全量特征快照恢复。SEC 未涵盖全部修订表格和自定义标签。行情沿用现有最新分区，不能证明每条价格修订均为当时可得。不要用本版声称获得了严格无偏的历史绩效。

![企业研究](workbench/company.png)

![宏观观测](workbench/macro.png)

![供应链网络](workbench/network.png)
