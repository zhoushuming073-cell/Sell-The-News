# 1.2.0 验证手册

从项目根目录运行。Python 使用客户端已安装的环境。所有报告数均为一次本地实测，后续采集不保证相同。不要公开原始新闻、申报人联系信息、密钥、用户持仓或数据库。official.csv 仅含公开申报索引，但可推断当时的自选范围。

```bash
rt="$HOME/Library/Application Support/com.sellthenews.desktop/Research"
py="$rt/venv/bin/python"
old="../Sell-the-News-备份/v0-before-audit/research.sqlite"
a=audit/v120
for suite in tests/workbench tests/research tests/lab "$a"; do
  "$py" -B -m unittest discover -s "$suite" || exit 1
done
npm test
bash scripts/test.sh
npm run build
```

## 本机冻结数据与滚动检查

```bash
"$py" -B "$a/fixtures.py" .tools/a120 "$(mktemp -d)/reference.csv"
"$py" -B "$a/verify.py" --capture .tools/a120 --baseline "$old" --db .tools/a120/research-shadow.sqlite
"$py" -B "$a/replay.py" --capture .tools/a120 --baseline "$old" --live "$rt/research.sqlite"
"$py" -B "$a/verify.py" --db "$rt/Integrated/research.sqlite"
```

fixtures.py 完全独立于研究客户端、新闻库和适配器。读取各公司原始 recent 数组，按返回顺序取每家前六份合格申报，包括修订，输出文件必须尚不存在。原始文件、私有行情、模型、密钥与冻结 SQLite 不打包。本机 .tools/a120/capture.sqlite 是真实多源输入库，events.sqlite 加入事件与选句，research-shadow.sqlite 为隔离评分副本。replay.py 会复制输入到临时目录重新运行规则。当前库的 ID、延迟、队列会随时间和缓存淘汰变化。measurements.txt 与 replay.txt 为冻结结果。后者含历史补抓，时延单位为秒，按版本计。

## 重新取样

```bash
sample="$(mktemp -d)/capture"
"$py" -B "$a/capture.py" "$sample" sec live companies
"$py" -B "$a/fixtures.py" "$sample" "$sample/frozen.csv"
```

需本机已配置 SEC 身份、Alpaca 及 Finnhub。先冻结自选池及同一时段的数据库快照，记录起止 UTC。避免与临界额度的生产任务同时执行。可选 docs 仅探测公开端点，跳过已知拒绝项，不自动跟随跳转。新采样不含旧商用 RSS 抓取或原始基线。live 限 35 页，控制台最后的分页标志为真时必须列为截断。companies 取 UTC 日期减 7 日到今天，端点可能含首尾，合计不能当独立新闻数。不要将新窗口与旧窗口直接作召回比较。

## 独立人工复核

1. 保留 official.csv 不变，复制两份。两位审核者不看算法输出与事后价格，独立阅读申报原文和当日可获得的预期证据。记录原句及定位，分别标记 manualType、manualDirection（-1、0、1）、severity（0 到 1）、duplicateOf（同事件主申报 ID）、expected（已预期、超出、低于、未知）、reviewer、note。方向不清留空，不能改成中性。建议把重大阈值预先固定为 0.75。以发行人规模、法律约束、现金流、持续时间判断，在 note 区分题材、确认与执行。
2. 对分歧单独裁决，保留两份原表及裁决理由。不同公司或原文多事件要拆分建立另一个测试版本。补充重复稿、传闻、误导措辞、行业及市值分层时保留旧版分母。此批 197 份申报不是经人工去重的 197 个独立经济事实。
3. 分渠道冻结同期预测，按 accession 对齐。同一事件无显式 ID 的新闻须先独立核实实体、业务对象、事件日期和金额，保留原 URL 和抓取时间。每份被捕捉的申报一行，字段为 id,symbol,kind,direction,materiality,scored,evidence。scored 为该披露是否独立产生一票，0 或 1。未抓取整行缺席，拒判方向留空。同一 ID 多行会报错。空白模板不作预测。不同渠道执行时保持相同标签与区间。

```bash
"$py" -B "$a/verify.py" --labels reviewed.csv --predictions predictions.csv
```

重大与普通召回按审核行中 ID 是否被捕捉计算，分类和实体按全部已审核行计算，未命中计错。Macro-F1 需三个真实类齐备，拒判计相应类的漏判。负面漏判包括弃权。强度只比较双方都有数值的行，报告样本数与并列平均秩。重复率仅限有独立计分状态的多份披露组，另需逐篇核对同一申报的转载。证据有文本不代表语义正确。未审核数必须一起报告。

## 收益验证

固定每个开盘日首次锁定的有效行情池。verify.py 要求同一开盘日全部锁定对象均可评分、已经结算、终止日相同且签发早于纽约开盘。缺一即跳过该日，报告锁定条数、有效结算数与实际使用期数。每期至少 10 只，Top 5，按评分降序，同分按代码逆序，不重叠持有，组一最高。超额为开盘到到期收盘的价格收益减 SPY 同期价格收益。Rank IC 为当期 Spearman，ICIR 不年化，五组报毛超额均值。组合每轮按完整买卖一趟各扣 10 bp，未根据换手降低费用，换手为 Top 5 名单替换率，初期为 1。下行为负净超额的均方根（正值记零），回撤按净超额复合序列相对峰值计算。缺数的整日剔除同样可能有选择偏差，发布结论前需核查退市、停牌、公司行动、价格版本和可交易性。没有股息、行业对照和成交冲击校准。不可用结果留空。单元测试的构造输入只检验公式。

## 生产申报分类核对及可选回归

```bash
out="$(mktemp -d)"
"$py" -B "$a/predictions.py" "$rt/research.sqlite" "$out/sec.csv"
"$py" -B "$a/verify.py" --predictions "$out/sec.csv"
export LAB_SOURCE="$(cat "$rt/../source")"
export MARKET_ROOT="$LAB_SOURCE"
export LAB_RUNTIME="$HOME/Applications/Sell the News.app/Contents/Resources/Backtest"
export LAB_VERIFY="$(mktemp -d "$PWD/.tools/lab-XXXXXX")"
export LAB_SIGNALS="$PWD/.tools/signals.json"
bash scripts/test.sh local_sample -- --ignored
bash scripts/verify.sh
bash scripts/test.sh packaged_model -- --ignored
bash scripts/test.sh packaged_lab -- --ignored
```

predictions.py 在不读取人工方向与强度的情况下，核对过去 7 天内冻结清单中 Submissions 的 ID，导出未审阅的候选预测。复现首次窗口使用 --cutoff 2026-12-30T10:32:09+00:00 及 v1.2.0-before-native 中的 research.sqlite。后续窗口须重新冻结同期清单，不能把近期预测与跨日期旧标签直接比较。当前索引无法完整还原过去每次选句，复盘只用当时冻结版本。scored 表示曾参与影子评分，未证明跨媒体重复投票。没有审核时输出 pending。可选回归使用本机实际行情和已有信号文件，策略在临时目录离线运行，不能视为影子模型投资表现。
