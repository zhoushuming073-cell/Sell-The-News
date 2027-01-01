# 盈利与估值

从研究中心进入「宏观经济 → 宏观环境 → 盈利与估值」。此页将本机跟踪公司的财报和盈利预期，与用户提供的标普 500 指数记录分开呈现。每个中位数的分母按该列的有效观测计算。单家公司只占一个席位，缺失不补零。

## 从价格变化看盈利和估值

标普 500 记录可同时提供未来 12 个月的指数每股收益和远期市盈率。若同一来源在 25 至 35 天前也提供了完整数据，取最接近 30 天的那组，展示两项变化率及其乘积的变化率。设每股收益增速为 g，市盈率变化率为 m，乘积的变化率等于 (1+g)×(1+m)−1。预测窗口滚动也能改变 EPS，辨别分析师是否修正时应查看固定财年的修正广度。

远期盈利收益率按 100 / 远期 PE 计算，单位为百分比。与同一观察日的 [DFII10](https://alfred.stlouisfed.org/series?seid=DFII10) 做差，结果为百分点。只接受在查询日已生效的 ALFRED 版本。实际利率缺少同日数据时不做差。该差值借鉴[美联储金融稳定报告的资产估值讨论](https://www.federalreserve.gov/publications/2026-may-financial-stability-report-asset-valuations.htm)，只适合观察相对估值，无法直接给出未来超额回报。使用 DFII10 的这一实现与报告的利率估计及数据源可能不同。

## 公开的月度隐含股权风险溢价

[Aswath Damodaran 在 NYU Stern 发布月度结果](https://pages.stern.nyu.edu/~adamodar/New_Home_Page/home.htm)，并在[年度数据说明](https://aswathdamodaran.blogspot.com/2026/01/data-update-1-for-2026-push-and-pull-of.html)中说明其数据可公开使用。页面取过去十二个月现金流、调整派付率这一模型的隐含溢价，单位为百分比。该模型以市场价格和预期现金流反推贴现率，模型假设会影响结果。使用时请将它同上面的盈利收益率差值分别解读。

- 后台 `macro_earnings_public.refresh_public(e)` 检查 NYU 的访问规则，并且只访问固定的 NYU 官方主页和[月度工作簿](https://pages.stern.nyu.edu/~adamodar/pc/implprem/ERPbymonth.xlsx)。成功后至少等待 24 小时，网络失败后至少等待 2 小时。没有自动跳转、登录或前台联网。
- 主页必须同时给出作者、观测日期及相符的派付率定义。历史工作簿要求美国标普 500 月初数据、相同派付率口径以及与主页相符的当月值。只在此前连续 60 个月齐备时计算月变化和历史分位。历史分位为过去 60 个月中比当前值小的占比加上相同数值占比的一半。
- `public_erp_v1` 按观测日和本机可用时间追加版本，`public_meta_v1` 保存限频与失败状态。历史查询只使用当时已保存的记录。工作簿中的旧月份只用于评估此次观测的相对位置，不能凭当前下载恢复过去的本机快照。超过 45 天标为过期。
- 来源页面同时列出多种模型。出现标签改变、未来日期或版本倒退时，保留最后一条可核实记录。工作簿暂时不可用时可独立展示已核验的主页数值。

## 指数数据覆盖边界

[FactSet 使用条款](https://www.factset.com/legal)和 [LSEG 网站规则](https://www.lseg.com/en/policies/website-terms-of-use)限制自动化采集。[美联储的公开估值附表](https://www.federalreserve.gov/publications/2026-november-financial-stability-report-accessibility-tables.htm)将远期市盈率的来源列为 LSEG I/B/E/S，[联储的说明](https://www.federalreserve.gov/disclaimer.htm)另列第三方材料的授权要求。客户端不从这几处自动提取受限制数据。

[State Street 的 SPY 基金资料](https://www.ssga.com/library-content/products/factsheets/etfs/us/factsheet-us-en-spy.pdf)采用财年口径估值，[美国金融研究办公室](https://www.financialresearch.gov/financial-vulnerabilities/sources/)采用十年通胀调整盈利口径。NYU 月度估值模型也不能直接给出一致预期的未来 12 个月 EPS。标普 500 远期 PE、滚动 EPS 及固定财年修正广度仍由授权资料提供。

## 自选样本

- 使用客户端研究名单，沿用现有的 SPY 与 QQQ 排除规则。只读取已有财报、SEC 记录和经授权同步的一致预期。打开该页不会对供应商发起网络请求。
- 读取距美东截止日不超过 155 天的最近单季。财报和研究库中的 [SEC 原始申报](https://www.sec.gov/search-filings/edgar-application-programming-interfaces) 按当时可见版本去重，同一申报优先使用含完整单季数字的公司财报。只有全年数据时标为「仅有年报」，不拿上一季补位。跨公司的季度结束日会不同。
- 同比基期需位于本期结束前 350 至 378 天，双方都有财季标签时还须为上财年同季。若出现多个候选或基期不为正，对应增长率缺失。上年亏损而本期盈利的每股收益单列「扭亏」。盈利率以单季营业利润、净利润分别除以正收入。
- 稀释 EPS 取已提取的 SEC 数据。若当季稀释 EPS 与 Finnhub 同季实际 EPS 的绝对值之比超出三分之一至三倍，则将该公司 EPS 同比标为「每股口径待核」。这是本地质量筛查，不能识别所有拆股、会计调整或重述。系统不会利用该比值推算拆股比例。
- EPS 和营收惊喜分别使用已有 [Finnhub](https://api.finnhub.io/docs/api) 的对应实际值与预期值。百分比为 100×(实际−预期)/|预期|。预期为零时留空。EPS 口径可能含会计调整，禁止将 SEC 稀释 EPS 拼入这组预期。计算结果只在本机收到该条历史记录后可见，不能据此证明公告前预期的具体数值。
- 「一致预期」同步产生的 [Alpha Vantage EARNINGS_ESTIMATES](https://www.alphavantage.co/documentation/) 只使用未来 375 天内最近结束的财年及其 30 天 EPS 变化值。观测必须在最近 7 天内收到，若分析师数量为零、变化值缺失或对应财年不匹配，予以剔除。样本中各公司财年截止日可能不同。
- 盈利修正广度为 100×(上修公司数−下修公司数)/(上修公司数+下修公司数+持平公司数)。持平仍在分母内，一家公司最多计一次。[Givoly 和 Lakonishok 对盈利预测修正的信息研究](https://www.sciencedirect.com/science/article/pii/0165410179900065)解释了为何需要单独观察修正方向。上面的 30 天窗口和筛查门槛属于本地研究选择。

## 导入授权记录

在最新时点展开「导入标普 500 授权数据」，粘贴带表头 CSV，点击「校验并预览」。确认上修、下修及持平三列均是同一财年、同一过去 30 天窗口、按公司去重的数量。核对所有更正和授权后，点击「确认保存到本机」。不要粘贴 API 密钥、账号或授权链接。

```csv
date,source,ntm_eps,forward_pe,up,down,flat
```

| 字段 | 要求 |
| --- | --- |
| date | 美东观测日期，格式 YYYY-MM-DD，同一批内唯一，不得晚于当日 |
| source | 数据提供方简称，1 至 80 个可打印字符 |
| ntm_eps | 标普 500 未来 12 个月 EPS，正数，可空 |
| forward_pe | 与上述 EPS 同一口径的远期市盈率，正数，可空 |
| up, down, flat | 固定财年 EPS 上修、下修、持平的公司数。三列同填或同空，填入时合计 1 至 500 |

每行至少提供一项指标。每批最多 2,048 行、512 KB。同日更正按整行替换，预览展示新旧内容，旧版仍保留。重复导入相同内容不会增加副本。预览后遇到并发更正将拒绝提交，需重新预览。估值和广度分别选择各自有数据的最近日期，超过 31 天的指数数据只供查阅。缺少可用指数修正时提供自选修正结果，明确标记样本范围。

## 可用时间与接口

- 本机存档文件为研究数据目录下的 `macro-earnings.sqlite`。表 `captures` 保存当时的名单和可用数据，按美东日或输入变化追加。表 `observations` 按实际保存时刻追加授权指数记录，导入更正不会回写旧时点。库内所有入库时刻都用 UTC 秒记时。
- 历史查询按指定美东日期的日终过滤。自选只显示截止日及之前七天范围内真正保存的名单，并再次检查报告和预期时效。没有快照的历史时点保持空白。指数记录只从实际导入时刻起可见。
- 桌面入口 `macro_lab` 使用 `section="macroEarnings"` 和可选 `asof`。默认 `action="read"` 返回 `head`、`local`、`index`。`preview` 接收 `csv` 并返回变更和预览令牌，`save` 需要相同 `csv`、`token` 和 `authorized=true`。历史模式禁止导入。
- Python 接口 `earnings_head(e, cut)` 为纯只读。增长与利润率字段均以百分数表示，`growthN`、`incomeN` 与 `revenueN` 分别标明 EPS、净利润和营收同比的样本数。`revisionN`、`revisionScope`、`revisionDate`、`revisionAvailable` 描述修正口径，`valuationSource`、`valuationDate`、`valuationAvailable` 描述指数估值。空值表示证据不足。
- 这些观测用于解释公司与指数两种口径的资金定价环境。自选样本可能严重偏向特定行业，行业占比、数据权限和更新时点都会改变结果。
