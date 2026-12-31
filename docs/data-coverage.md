# 三地数据覆盖与试点选择

**优先验证美股，A 股有合规全历史源时可替补，港股排第三。** 这是核验顺序，正式试点市场未定。三地候选表来自公开目录和规则，表内区间是供应方标称范围或检索边界。美股免费示例的实测范围单列如下。凡写“待核”，均不得按已覆盖填入实验。“迄今”指来源持续更新，冻结时另记实际末日和数据延迟。计划先审计 2019–2024 年的交集，不能拿网页最早日期替代单个字段的首个可用日。

按用途区分三类权限。**公开**指免费查阅或按官方规则访问，仍须核实批量使用、保留、派生和再分发权。**订阅**指个人研究产品或商业 API 候选，当前均未获项目授权。**受限**指只有网站展示、权限不明或条款限制，不能作为生产基线。没有报价即保留待核项，不按免费估算。任何原始数据都不进仓。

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

仅下列命令手动联网，每次运行只请求固定示例一次。不要循环执行或加入 CI、定时任务。

```bash
uv run --locked python scripts/probe_daily.py --live
```

网络操作超时 10 秒，响应上限 128 KiB，不跟随重定向，不重试。声明长度超限时直接返回 `response_too_large`。按 [RFC 9112 §6.3](https://www.rfc-editor.org/rfc/rfc9112.html#section-6.3) 核对定长响应的字节数，实收不足时即使 JSON 已闭合也返回 `transport_error`，不输出行数或采集时刻。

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
