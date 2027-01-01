# 三地数据覆盖与试点选择

**优先验证美股，A 股有合规全历史源时可替补，港股排第三。** 这是核验顺序，正式试点市场未定。三地候选表来自公开目录和规则，表内区间是供应方标称范围或检索边界。美股免费示例的实测范围单列如下。凡写“待核”，均不得按已覆盖填入实验。“迄今”指来源持续更新，冻结时另记实际末日和数据延迟。计划先审计 2019–2024 年的交集，不能拿网页最早日期替代单个字段的首个可用日。

按用途区分三类权限。**公开**指免费查阅或按官方规则访问，仍须核实批量使用、保留、派生和再分发权。**订阅**指个人研究产品或商业 API 候选，当前均未获项目授权。**受限**指只有网站展示、权限不明或条款限制，不能作为生产基线。没有报价即保留待核项，不按免费估算。任何原始数据都不进仓。

## M1.5 增量核验与准入

2027-01-01 UTC 复核公开目录、字段定义、产品层级和使用条件。**US、CN_A、HK 各有 0 个可用于真实实验的批次**。本轮未发数据探针，未下载季度包、查询真实标的、注册、订阅或接受条款。下表的范围为官方标称，价格为核验时公开标价，币种分列。实际获准输入的起止、分层样本与缺失率须由[离线审计](history.md#离线覆盖审计)产生，空库存的缺失率未知。

| 分级 | 现状 | 实验用途 |
|---|---|---|
| `verified_real` 真实可用 | 三地均为 0，未收到经复核且可留存的六类文件和双向费表 | `eligible_for_real_experiment=false`，未得出实证结论 |
| `probe_only` 仅接口试通 | 沿用 M1 美国日线 100 行、银行监管季报 1 行的抽验统计 | 不留原文、不升格、不导入 |
| `synthetic` 合成演示 | 内置三地演示及临时目录的跨年、申报更正、停牌和退市用例 | 仅测工程，测试中权限替身只在隔离环境生效 |
| `pending_authorization` 待授权 | 以下各候选均未满足本项目的完整授权及交付条件 | 可分别补证，不因一家受阻暂停其他合法渠道 |

### US 优先核对

1. **合并年报和历史行业**。[SEC FSDS 目录](https://www.sec.gov/data-research/sec-markets-data/financial-statement-data-sets)核验时列 2009Q1–2026Q3，季度 ZIP、制表符文本，Linux 可离线解析，目录免费。[SEC 范围说明](https://www.sec.gov/files/financial-statement-data-sets.pdf#page=2)明确 2009Q1 只有列名、没有数据行，实际收录从 2009-04-15 提交的申报开始。按申报覆盖，新上市前空白、退市后的漏报和没有 XBRL 的区间须另核。季度包也会重处理，归档须固定包版本和校验值。[字段说明](https://www.sec.gov/files/financial-statement-data-sets.pdf)中 `SUB.adsh` 对多条 `NUM.adsh`，`SUB.sic` 为申报时分类，可空。`10-K` 原版起链，`10-K/A` 逐版核对，`fp=FY`，仅用空 `segments/coreg` 的同币种合并值。`NetIncomeLoss` 为 4 季度，`Assets` 为同期期末正值、0 季度，营收仅补充。`period/ddate` 会取整到月末，需核原件实际起止与货币主单位。`filed` 是日期，`accepted` 只审计。按 [EDGAR 传播与公平访问说明](https://www.sec.gov/search-filings/edgar-search-assistance/accessing-edgar-data)，部分晚间申报延至下一工作日传播。须另证逐版公开时间和按授权可用时间，仅有事后整理包不得倒签。缺经批准的机构和管理联系声明，维持停止请求，不借私人身份或重试被拒访问。
2. **历史名册**。[Massive All Tickers](https://massive.com/docs/rest/stocks/tickers/all-tickers) 按 `date` 逐日查，`active=true` 为当时仍交易，`active=false` 为截至该日已退出，需分别分页并比较相邻日期。[名册历史与映射](https://massive.com/knowledge-base/article/does-massive-have-a-downloadable-security-master)列 Basic 两年，Starter 及以上回至 2003-09-10，更新至最近可得日。股份类别标识会缺，CIK 只能定发行人。`delisted_utc` 可空，[收购示例](https://massive.com/knowledge-base/article/how-does-massive-handle-ticker-changes-and-acquisitions)还显示末价与对价可不同，不能由末价、消失日或终止标记填每股清算款、币种和到账日。
3. **量价另核**。[Massive 日线](https://massive.com/docs/rest/stocks/aggregates/custom-bars)须核 `adjusted=false`，无合格成交可缺行，停牌和开盘条件仍需状态带。[历史窗口](https://massive.com/knowledge-base/article/how-much-historical-stock-data-does-massive-have)按请求日滚动，上市股档案自 2003-09-10，OTC 另自 2021-12-31，退市逐股截至末次有效成交。[个人价格](https://massive.com/docs/flat-files/stocks/overview?assetClass=stocks&display=all&license=personal)为 Basic 两年 0、Starter 五年 29、Developer 十年 79、Advanced 全历史 199 美元/月。以本次核验日计，前两档日线不足 2019–2024 加 40 个交易日。Developer 仅历史长度可能够，须核退市样本及实际可用权。两接口在 Linux 可用 REST。
4. **退市样本和套餐**。[EODHD 退市文档](https://eodhd.com/financial-apis/delisted-stock-companies-data-2)按交易所取 `delisted=1`，与在市清单分开。公开示例仅核字段和查询路径，未发起逐股请求。2018 年以前退市只列日线，之后另列基本面、分红和拆股，2018 当年未明确归属。[方法说明](https://eodhd.com/help/methodology)提示可能在最后交易日前断档，日线 OHLC 原始但成交量按拆股调整，不能直接充当未复权股数。未见完整清算对价与实际到账证据。[套餐表](https://eodhd.com/pricing)列免费一年，EOD Historical 19.99 美元/月含日线、分红拆股，退市价格随 EOD 权限按可得范围提供，标称 30 年以上非逐股保证。Fundamentals 59.99 美元/月不含 EOD，All-in-One 99.99 美元/月兼含两类。Linux 可用 API。若适用[企业内部档](https://eodhd.com/commercial-pricing)，单席 499 美元/月，服务器下载选项加 200 美元/月，批量提取另核。以上均不保证补齐末笔、结算或留存。
5. **环境与保留期限**。[Norgate 美股档位](https://norgatedata.com/stockmarketpackages.php)前两档覆盖在市近 10/20 年，含部分退市类型从 Platinum 1990 年起、Diamond 1950 年起至今，年费各 630、787.50 美元。[NDU](https://norgatedata.com/ndu-installation.php)依赖 Windows，Linux 单机无法原生运行更新器。[个人许可说明](https://norgatedata.com/faq.php)允许有效订阅内个人导出到 Linux 研究，不得共享，到期须删除导出、标准化数据、时点快照及备份。与本项目持续冻结回读存在冲突，暂不选用。

### CN_A 替补与 HK 比较

- **CN_A**。[Tushare 名册](https://tushare.pro/document/2?doc_id=25)分 L、D、P 等状态，另取退市日期。[覆盖表](https://tushare.pro/document/1?doc_id=108)及下文日线目录标称历史日线、利润表、资产负债表、分红全历史持续更新，退市逐股首末日待核。Linux 可用 API。[频次和定价](https://tushare.pro/document/1?doc_id=290)列 120 分仅未复权日线，2000/5000 分档分别约人民币 200/500 元每年，专项和机构另询。先索取含退市整理及结算、沪深北停复牌与开盘涨跌停、历史行业、逐版合并年报实际传播时点和费率的获准样本。若这些证据较齐全可优先替补。
- **HK**。[HKEX 主板及 GEM 日档](https://data.hkex.com.hk/catalog/dataset/b58e943ed6b6471baa1f12a9b94afa27)核验时目录区间为 2011-06-01 至 2026-12-30，定长文件，月订阅 1,500 港元，历史选段另核。只能证明收市摘要字段，缺逐期退市状态、清算、开盘证据及早收日历。[港股名册](https://tushare.pro/document/2?doc_id=191)可按 L/D/P 分别查，[日线](https://tushare.pro/document/2?doc_id=192)和[财报](https://tushare.pro/document/2?doc_id=389)须独立开通。上列权限表标称日线全历史、财报自 2000 年，分别列人民币 1,000、500 元，期限及主体另核。Linux 能处理定长文件或 API。仍缺退市逐股历史、手数、报告币种、更正传播及分类变更。保留比较，不用公告网页抓取补齐。

### 按用途判定与最小补齐

各列表示**本项目当前**可执行的权利。「关」表示证据不足或许可不适用。公开可查、个人使用、技术可调用分别核对。自动访问和再分发不属于本地校验授权，均不默认开启。

| 来源及依据 | 自动访问 | 历史存储 | 研究派生 | 展示明细 | 再分发 |
|---|---|---|---|---|---|
| SEC FSDS 与申报附件 | 关，联系声明待批 | 关，包与附件分别核 | 关 | 关 | 关 |
| Massive [市场数据条款](https://massive.com/legal/market-data-terms-of-service)，名册与日线分别核 | 关，未开通 | 关，个人存储有范围 | 关，个人研究不外推 | 关 | 关 |
| EODHD [个人用途](https://eodhd.com/help/personal-use) | 关 | 关，服务器下载另核 | 关，个人回测有边界 | 关，个人自看不外推 | 关 |
| Norgate 个人订阅 | 关，更新器不适配 | 关，到期删除 | 关，仅限本人 | 关 | 关，不共享 |
| Tushare 沪深北及港股[使用协议](https://tushare.pro/document/1?doc_id=405) | 关，分接口核 | 关 | 关 | 关，个人查看不外推 | 关 |
| HKEX [历史产品授权](https://www.hkex.com.hk/Global/Exchange/FAQ/Market-Data/Getting-Market-Data/Historical-Data?sc_lang=en) | 关 | 关 | 关 | 关 | 关 |

实际支出为零。最小路径先核已有本地文件和使用主体，按市场逐类取得校验、留存、派生和本地展示依据，补独立上市及退市数量、行动目录、停复牌、每股结算与到账凭据、逐版传播记录、早收日历和双向费表。按上列价格，US 仅核历史长度可从个人 79 美元/月估算，若需企业服务器下载可参考另一供应方约 699 美元/月，均不含缺口补证或人工复核。无报价部分保留询价，不能按零成本计。先对 2018 边界和窗口内各年退出样本做获准小批对账，再审计全窗。未经授权不自动获取。接口、目录与合成验证均不能完成实证。

## M1 接入结论与证据

截至 **2026-12-31 UTC**，可重放三地授权文件的读入与更正选版。**可用于历史研究的实源批次为 0**。下表的行数是接口抽验通过的记录数，未发请求写作「未请求」。无完整股票池、交易日历、修订时点、历史使用权的样本均不能回测。三地各两类的合成验收单独计数，见[本地接入与数据中心契约](source-contract.md)。

| 市场及数据 | 来源、核验日期与实测结果（UTC） | 缺口与可运行替代 |
|---|---|---|
| US 日线 | 12-31 沿用下文 M0 [Alpha Vantage 公开示例](https://www.alphavantage.co/documentation/#daily) HTTP 200，100 行。本轮复用同一解析器，离线复验，未扩大请求范围 | 仅示例。无逐日公开时刻、退市及公司行动。已获授权文件可用 `alpha_daily` |
| US 财报 | 12-31 [SEC EDGAR](https://www.sec.gov/search-filings/edgar-application-programming-interfaces) 前次 HTTP 403，0 行，`access_denied`，本轮未重试。12-31 **15:10:07** [FDIC BankFind](https://api.fdic.gov/banks/docs/) HTTP 200，1 行 | FDIC 仅抽验银行监管季报，缺上市发行人映射、口径、原版及更正传播时点。不能当控股公司合并报表。已获授权 XBRL 选列用 `sec_revenues` |
| HK 日线 | 12-31 [港交所收市统计](https://data.hkex.com.hk/catalog/dataset/b58e943ed6b6471baa1f12a9b94afa27) 未请求，待授权 | 缺历史批次、停复牌和竞价口径。已获授权文件可用 [`hk_daily`](https://tushare.pro/document/2?doc_id=192) 选列 |
| HK 财报 | 12-31 [披露易](https://www2.hkexnews.hk/Global/Exchange/Terms-of-Use?sc_lang=en) 未请求，自动获取受限 | 缺原件、双语去重、报告币种与修订链。已获授权文件可用 [`hk_income`](https://tushare.pro/document/2?doc_id=389) 营业额选列 |
| CN_A 日线 | 12-31 沪深交易所行情未请求，项目自动访问条件未核实 | 缺停复牌、除权与完整板块覆盖。已获授权文件可用 [`daily`](https://tushare.pro/document/2?doc_id=27) 选列 |
| CN_A 财报 | 12-31 沪深交易所披露未请求，项目自动访问条件未核实 | 缺实发时刻、更正链和北交所覆盖。已获授权文件可用 [`income`](https://tushare.pro/document/2?doc_id=33) 合并收入选列 |

### 访问和使用条件

以下是本次执行边界。表中「关」表示未取得足以支持本项目相应用途的依据。在线验证只返回脱敏统计，原文不打印、不落盘、不上传。存储、派生、展示、再分发分别核实，任一类别的允许不传递到其他类别。

| 来源与核对依据 | 自动访问 | 历史存储 | 研究派生 | 展示明细 | 再分发 |
|---|---|---|---|---|---|
| [Alpha Vantage §2–5](https://www.alphavantage.co/terms_of_service/) | 只保留符合个人非商业条件的手动官方示例。机构、团队用途需另核。A 股文档示例带 `full`，不试取 | 关 | 关 | 关 | 关 |
| [SEC 公平访问](https://www.sec.gov/search-filings/edgar-search-assistance/accessing-edgar-data) | 缺获准申报信息，停止 | 关 | 关 | 关 | 关 |
| [FDIC 开放 API](https://api.fdic.gov/banks/docs/) 与[报表口径](https://banks.data.fdic.gov/bankfind-suite/help?helpTopic=disclaimers-and-methodologies) | 官方提供程序查询，当前无需申领密钥。仅单次小样本；接口说明未作为后四项授权依据 | 关 | 关 | 关 | 关 |
| [HKEX 第 4、5 条](https://www.hkex.com.hk/global/exchange/terms-of-use?sc_lang=en) 与[披露易条款](https://www2.hkexnews.hk/Global/Exchange/Terms-of-Use?sc_lang=en) | 禁止自动抓取、挖掘等用途，未取得另行许可。历史产品另核合同 | 关 | 关 | 关 | 关 |
| [上交所](https://www.sse.com.cn/home/legal/) 与[深交所](https://www.szse.cn/application/laws/index.html)法律声明 | 非商业浏览下载条款未证明项目可自动采集。未用网页接口替代授权行情服务 | 关 | 关 | 关 | 关 |
| [Tushare 权限表](https://tushare.pro/document/1?doc_id=108)及上表接口说明 | 积分、账号或专项权限未取得。只按公开字段说明适配合成选列 | 关 | 关 | 关 | 关 |

### FDIC 抽验复现

仅在仍符合官方条件时手动运行一次。不要加入常驻任务或 CI。

```bash
uv run --locked python -m alphamind.sources --live fdic
```

固定使用[官方接口定义](https://api.fdic.gov/banks/docs/swagger.yaml)的示例机构，按报告期倒序取一条。按[字段字典](https://api.fdic.gov/banks/docs/risview_properties.yaml)检查机构证号、季末日期、总资产数值，不回显任何字段值。采集时刻来自响应收完时的 UTC 时钟，`published_at`、`available_at` 均为 `null`。与下文日线脚本共用单次请求、超时、响应上限、截断和错误处理。收到拒绝、限流或错误立即结束，不切换身份或镜像重试。独立的离线文件校验仍可运行。

## US

### 免费日线示例的只读试接

**2026-12-31 08:11:03 UTC**，加入响应长度校验后向 [Alpha Vantage 官方日线示例](https://www.alphavantage.co/documentation/#daily) 发起一次 HTTPS GET，HTTP 200，单一示例标的 **100 行**通过校验。只验证了请求、解析和字段一致性，未核对行情真实性、时效或交易日连续性。原始响应仅在内存处理，未写文件或数据库。脚本与 M0 应用、合成快照、模型和交易逻辑隔离，不产生信号、回测或业绩。

先核对 [Alpha Vantage 使用条款第 2–5 条](https://www.alphavantage.co/terms_of_service/)。默认许可限个人非商业用途，代表机构使用等情形另受限制。仅在符合条款时手动测试官方公开示例。团队使用、商业用途、历史留存、派生使用和再分发授权均未确认。示例无需提供个人密钥或注册账号。

在仓库根目录用 Python 3.12 复现。以下两条命令均不请求数据源。

```bash
uv run --locked python scripts/probe_daily.py
uv run --locked pytest -q tests/test_probe_daily.py
```

无参数只显示说明。离线实测 55 项通过，测试与 CI 使用合成响应替换网络连接，覆盖访问拒绝、重定向、限流、超时、供应方错误消息、畸形或超大响应、标的不符、重复日期或字段、缺列、非法量价及输出脱敏。标准库 `HTTPResponse` 直接读取合成报文，验证定长、分块及连接关闭三种结束方式和提前断开的处理。

日线脚本仅下列命令手动联网，每次运行只请求固定示例一次。不要循环执行或加入 CI、定时任务。

```bash
uv run --locked python scripts/probe_daily.py --live
```

网络操作超时 10 秒，响应上限 128 KiB，不跟随重定向，不重试。声明长度超限时直接返回 `response_too_large`。按 [RFC 9112 §6.3](https://www.rfc-editor.org/rfc/rfc9112.html#section-6.3) 核对定长响应的字节数，实收不足时即使 JSON 已闭合也返回 `transport_error`，不输出行数或采集时刻。分块传输按 [RFC 9112 §7.1](https://www.rfc-editor.org/rfc/rfc9112.html#section-7.1) 核对每块长度、分隔符、零长度末块、可选尾字段和最终空行。尾部提前断开也归为 `transport_error`。解码正文及分块行与尾字段分别限 128 KiB。

只接受 1–100 行，逐行核验日期唯一且格式有效、四价为正且开收盘在高低区间内、成交量为非负整数。成功仅输出来源标识、行数和时间字段。任何一行失败均拒绝整批，退出码为 1，只向标准错误输出分类。遇到 `access_denied`、`rate_limited` 或 `provider_message` 时停止，先核实访问条件及配额，不绕过限制。

| 时点 | 含义与本次处理 |
|---|---|
| `trade_date` | 当地行情所属日期，仅校验，不回显，也不推算发布时间 |
| `published_at` | 该版本首次对外公开的时刻。缺逐行证据，保持 `null` |
| `available_at` | 当时按授权和实际延迟可用于决策的时刻，不早于公开时间。无法证明，保持 `null` |
| `collected_at` | 本次收完响应的 UTC 时刻。它和供应方的最近刷新时间都不能代替历史公开或可用时刻 |

### 本次覆盖与缺口

| 数据域 | 免费试接证据与许可边界 | 仍缺少的证据 |
|---|---|---|
| 日线 | `TIME_SERIES_DAILY` 默认 `compact` 的未复权量价，限上述示例测试。文档将 `full` 列为付费选项 | 全历史、停复牌状态、延迟、逐版时间与存储授权 |
| 退市股 | 未抽验退市标的，退市数据使用权未核实 | 末日交易、清算对价、转板和代码复用 |
| 公司行动 | 本接口没有拆股和分红事件。文档另列的调整日线为付费接口，未调用 | 公告、生效、修订链和事件留存权，不能用当前复权值倒推 |
| 财报更正 | [SEC EDGAR 申报接口](https://www.sec.gov/search-filings/edgar-application-programming-interfaces)公开可查。先前首次请求返回 HTTP 403，取得 0 条，本脚本未再请求 | 申报原版、修订版、实际传播时刻、附件权利与归档条件。接收时间不能代替公开时间 |
| 历史股票池 | 单个示例没有历期成员或相关授权证据 | 含退市的逐期上市状态、证券标识映射、纳入剔除及当时可交易性 |

[SEC 公平访问要求](https://www.sec.gov/search-filings/edgar-search-assistance/accessing-edgar-data)要求声明 User-Agent，示例包含机构和管理联系邮箱，当前上限为每秒 10 次。缺少获准对外使用的联系信息，因此保留缺口，不提交私人联系方式。上述缺失项不填补，授权与时点证据未齐前不得用于历史回测。

### 候选来源

| 数据域 | 来源与标称历史、精度 | 权限与费用待核 | 核心缺口 |
|---|---|---|---|
| 历史池与退市 | [Norgate 美股套餐](https://norgatedata.com/stockmarketpackages.php)部分退市类型按档从 1990 或 1950 年至今，日级；[EODHD 退市目录](https://eodhd.com/financial-apis/delisted-stock-companies-data-2)按代码查，起点不统一 | 订阅；核档位、终止后留存、单机导入及批处理权。[Norgate 使用范围](https://norgatedata.com/faq.php)限个人，不能默认团队共享或向模型传数据 | 历史代码复用、转板、并购现金对价、终止交易和退市分开；按月复建而非倒推现存列表 |
| 日线与停复牌 | [EODHD 方法](https://eodhd.com/help/methodology)按标的首末可得交易日日线；[Nasdaq 暂停查询](https://nasdaqtrader.com/Trader.aspx?id=TradingHaltSearch)滚动一年，盘中时间 | 日线订阅，暂停网页受限；核历史停复牌包、请求额度及延迟 | 退市日线可提前终止，日线缺行不能当停牌；需完整状态带与退市结算 |
| 公司行动与复权 | [EODHD 退市覆盖](https://eodhd.com/financial-apis/delisted-stock-companies-data-2)对 2018 年后退市提供分红拆股，之前仅标称日线，边界年逐股核；事件日级 | 订阅；核事件明细、历史更正及非调整量价权限 | 核原始量价、拆并股、特殊分派和分拆；拒绝用最新复权因子反推过去 |
| 财报 PIT | [SEC 索引](https://www.sec.gov/search-filings/edgar-search-assistance/accessing-edgar-data)自 1994Q3 至今；[EDGAR API](https://www.sec.gov/search-filings/edgar-application-programming-interfaces)的 XBRL 自 2009 年起分批要求。按 accession 取接收时间（秒）、披露版和修订版 | 公开免费；遵守公平访问限制，核批量归档、附件版权及解析存储成本 | 接收与公开传播间有时差；保存原文哈希、表单及 /A 修订，核盘后顺延、事后删改、单位、合并范围和扩展标签 |
| 行业历史 | [SEC SIC](https://www.sec.gov/search-filings/standard-industrial-classification-sic-code-list)配合历次申报头，1994Q3 至今的索引内按可得申报事件更新 | 公开；核历史文件可用性和映射维护成本，商业分类另询许可 | SIC 粗粒度且申报间有空窗；不能把当前分类回填 |
| 日历与规则 | [NYSE 日历](https://www.nyse.com/trade/hours-calendars)按年滚动、时段到分钟，历史区间待补；[SEC 交收规则](https://www.sec.gov/exams/educationhelpguidesfaqs/t1-faq)多数适用交易自 2024-05-28 起 T+1 | 公开查阅；核历史交易所费、监管费、佣金和规则归档费 | 区分交收与可卖日；按生效日处理早收、夏令时、整股/零股、熔断及价格带 |

## CN-A

| 数据域 | 来源与标称历史、精度 | 权限与费用待核 | 核心缺口 |
|---|---|---|---|
| 历史池与退市 | [Tushare 证券列表](https://tushare.pro/document/2?doc_id=25)按状态查上市、退市日期，日级，最早完整退市批次待核至最新 | 订阅；核积分门槛、历史列表与商用许可 | 核退市整理、重新上市、代码迁移、历史风险警示状态 |
| 日线与停复牌 | [日线](https://tushare.pro/document/2?doc_id=27)标称全历史至今，交易日盘后更新；[停复牌](https://tushare.pro/document/2?doc_id=214)自 2000-01-03 至今，日内暂停另有时段 | 订阅；核[积分、频次与历史补数](https://tushare.pro/document/1?doc_id=108) | 无成交日和盘中复牌需区分，核涨跌停封单及历史限制价 |
| 公司行动与复权 | [复权因子](https://tushare.pro/document/2?doc_id=28)与[分红送股](https://tushare.pro/document/1?doc_id=108)标称个股全历史至今，日级 | 订阅；核增量、全量和派生使用费 | 区分预案、实施、登记、除权、到账及更正，配股和税后口径单核 |
| 财报 PIT | [利润表](https://tushare.pro/document/2?doc_id=33)等标称全历史，实际公告日期到日；[巨潮资讯](https://www.cninfo.com.cn/)逐份核公告与更正，最早可回溯时刻待核 | API 订阅，网页受限；核公告归档权、批量频次和专业授权 | 预计披露日不可替代实发；日级信息至少推迟至下一当地交易日，缺原版与更正链则排除 |
| 行业历史 | [申万行业成分](https://tushare.pro/document/2?doc_id=335)按纳入、剔除日期，分类版本首日至最近变更待核 | 订阅；核分类商授权和历史版本费 | 需要旧版映射、公告时间和生效日，避免只查最新成员 |
| 日历与规则 | [交易日历](https://tushare.pro/document/2?doc_id=26)日级起止待核；[上交所交易规则](https://www.sse.com.cn/lawandrules/sselawsrules2025/stocks/exchange/c/c_20260424_10816482.shtml)按修订生效日分段 | 规则公开，日历 API 订阅；核交易费、印花税、最低佣金和历史日历包 | 补齐深、北交易所及不同板块的申报单位、T+1 可卖、上市初期与风险警示涨跌幅例外 |

## HK

| 数据域 | 来源与标称历史、精度 | 权限与费用待核 | 核心缺口 |
|---|---|---|---|
| 历史池与退市 | [HKEX 证券属性日档](https://data.hkex.com.hk/catalog/dataset/b3ce155a763811ef953342323a43f021)面向下一交易日；起点待核至最新日档 | 订阅；询历史回补、终止上市及本地存储权 | 需历史退市名单、长期停牌和代码复用映射，单日列表不够 |
| 日线与停复牌 | [主板及 GEM 收市统计](https://data.hkex.com.hk/catalog/dataset/b58e943ed6b6471baa1f12a9b94afa27)逐日收市，首日至末日按产品核；配披露易停复牌时间 | 日档订阅、公告网页受限；询历史批次、开盘价与状态档费 | 收市摘要不能保证下一期开盘可成交，核半日市、无成交、复牌时刻 |
| 公司行动与复权 | [披露易标题检索](https://www.hkexnews.hk/search/titlesearch.xhtml)自 1999-04-01 起，公告发布时刻、除净日；[历史产品](https://www.hkex.com.hk/global/exchange/faq/market-data/getting-market-data/historical-data?sc_lang=en)逐档核 | 受限或订阅；询结构化事件与修订归档费 | 供股、合股、币种选择、每手变化及到账时间需单建事件 |
| 财报 PIT | [披露易](https://www.hkexnews.hk/search/titlesearch.xhtml)同上至今，发布栏到分钟，2002-02-15 前部分电子披露不齐；[主板规则](https://en-rules.hkex.com.hk/rulebook/1349)核年度和中期业绩 | 查阅免费，批量与复用受限；核文件授权、解析与人工复核成本 | 不假定有统一 XBRL；半年频率、双语重复、业绩公告与正式报告及更正分开 |
| 行业历史 | [恒生行业分类](https://www.hsi.com.hk/content/dam/wpb/hsil/index_review/en_hk/B_HSICS.pdf)核方法；证券级历史变更首末日待询，按生效日版本化 | 方法公开，成分历史受限；核历史订阅、派生与展示费 | 需要纳入、剔除、重分类公告及旧版本成员，现状表不能回填 |
| 日历与规则 | [交易安排](https://www.hkex.com.hk/Global/Exchange/FAQ/Securities-Market/Trading/Securities-Market-Operations?sc_lang=en)与[费用表](https://www.hkex.com.hk/Services/Rules-and-Forms-and-Fees/Fees/Securities-%28Hong-Kong%29/Trading/Transaction?sc_lang=en)，现行时段及生效日，旧版区间待核 | 公开查阅；询历史手数、价位表与特殊日历费，分期核印花税、征费和佣金 | 动态每手、碎股、临时柜台、波动调节及恶劣天气安排需逐日匹配 |

## 启动条件

US 有免费官方结构化财报和可追溯的申报事件，首选补一套负担可控、含退市与公司行动的日频源，再核历史状态、行业与交易规则。**尚未确认任何一家单源足够**。先按年份、上市及退市批次分层，比对数量、末日价格与清算、拆股、停牌和改报；记录各字段首末日、缺失率、时区、授权用途、成本与证据。无公开传播时间时取可证明的较晚可用时刻，无法界定则不入池。

若已有获授权的 CN-A 数据，且能回放退市和风险警示、板块规则、停复牌、公告原版与修订、历史行业和复权事件，可改先试 CN-A。HK 先补发布时点解析、半年报样本密度和历史手数。任何市场缺授权、退市闭环或 PIT 证据均暂停实证，保留合成验证。
