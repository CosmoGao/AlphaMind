# 三地来源接入与数据中心契约 v1

[覆盖与权限表](data-coverage.md)区分接口试通、未请求和待授权。仅显式使用 `audit --snapshot` 才只读连接历史库。不创建任务或交易信号。交易日、会计期、来源证据与版本由输入给出。**缺少合法输入时只跑合成样例。**

## 离线复现

从仓库根目录运行。第一条模块命令输出六行 JSON 摘要，每市场的日线和财报各两行输入，含一次更正。下面的文件只含脚本生成的合成数据。实际授权材料应放在仓库和镜像构建上下文以外。

```bash
uv sync --locked --python 3.12
uv run --locked python -m alphamind.sources
mkdir -p data
uv run --locked python -m alphamind.sources --market HK --kind fact --sample > data/example.json
uv run --locked python -m alphamind.sources --market HK --kind fact --file data/example.json --as-of 2024-04-02T05:15:00+08:00
uv run --locked python -m alphamind.sources --market HK --kind fact --file data/example.json --as-of 2024-04-02T05:30:00+08:00
uv run --locked pytest -q tests/test_probe_daily.py tests/test_sources.py tests/test_sources_probe.py
```

将市场换为 `US`、`HK`、`CN_A`，类型换为 `daily`、`fact` 可重复同样的演示。两次截止点的 `visible` 都为 1，`visible_revisions` 从 0 变为 1。更正在首次查询时已公开，尚未可用。早于原版可用时间时两项均为 0。省略截止点只统计输入及更正行数。只有 `--sample` 输出明细，始终来自内置合成样例。

已具备本地校验权时，用复核过的来源标识及路径替换下面的环境变量。必须明确给出市场、类型和来源。命令行没有留存开关。

```bash
uv run --locked python -m alphamind.sources --market CN_A --kind daily --file "$INPUT_FILE" --authorized-source "$SOURCE_KEY"
```

仅 `--live fdic` 或 `--live alpha-daily` 两组完整参数会联网，核对[使用条件](data-coverage.md)后才可手动执行。后者与原日线脚本共用固定示例。结果为 `mode=probe`、`data_class=probe_only` 且 `retain=false`，没有导出原始响应或转为文件批次的入口。

## 文件与时点

UTF-8 JSON 对象，至多 8 MiB、1 至 10,000 行。用 `--sample` 查看完整字段。每批一个来源、市场、类型和布局。数量校验只能发现与声明不符的截断，无法证明交易日连续或证券全集完整。

| 层次 | 必填字段与约束 |
|---|---|
| 文件 | `schema_version="v1"`、`source_key`、`market`、`kind`、`timezone`、`layout`、`row_count`、`records`。合成为 `synthetic`。外部已授权文件使用独立登记的 `local-` 前缀来源，禁止给探针或合成数据改名 |
| 市场 | `US` 对应 `America/New_York`、USD，`HK` 对应 `Asia/Hong_Kong`、HKD，`CN_A` 对应 `Asia/Shanghai`、CNY。此处币种只限定日线。报告币种独立给出，支持 USD、HKD、CNY，不折算 |
| 每行身份 | `issuer_id` 是稳定发行人编号，`source_symbol` 保留原来源标识。日线额外要求 `security_id`。代码变更、复用及双重上市由证券主数据按有效期映射，不能用当前代码替代历史证券 |
| 每行证据 | `evidence_id` 指向本地可复核位置，`source_version` 是该版来源编号。标识只用不含隐私的字母数字、点、连字符、下划线或冒号，首位为字母数字，最长 96 字符 |
| 每行时间 | `published_at` 是该版本首次公开，`available_at` 是考虑授权和发布延迟后可用，`collected_at` 是实际采集。后两者均不得早于公开，可先采集后解禁或事后补采。三者都要已有证据且不晚于校验时刻。使用带秒及 `Z` 或明确偏移的 ISO 时间，转 UTC 比较。拒绝无偏移、未知偏移及缺失时点 |
| 每行版本 | `revision_no` 从 1 连续递增。原版 `supersedes=null`，更正指向同键上一版 `source_version`。单文件交付完整链，允许乱序。按版次核对公开及可用时间不倒退，不跨币种、标识或量价口径更正 |
| `standard` 日线 | `trade_date` 用当地 YYYY-MM-DD，`adjustment="raw"`。四价 `open/high/low/close` 为正，`volume` 为非负整数股。`range_session="full"` 要求开收在高低之间。港股可显式用 `continuous` 表示高低只计连续交易，仍要求最高不低于最低 |
| `standard` 财报 | 合并口径，`metric_code` 为 `revenue/net_income/operating_cash_flow` 时给出实际 `period_start` 与 `period_end`。时点项 `assets/liabilities` 明示 `period_start=null`。日期均为 YYYY-MM-DD。金额 `value` 按 `currency` 主单位，`unit="currency"`，不将累计数当单季数 |

交易日或期末不得晚于公开时刻在该市场对应的日期。价格、财务金额均为十进制字符串，整数部分至多 24 位，小数至多 10 位。只接受明确的零，不将空值、停牌或缺行解释为零。未知字段、缺列、错类型、重复 JSON 键、断链、同键同版重复均拒绝整批。

### 日线形成时间

日线的 `published_at` 不得早于当地收市边界，收市前发布返回 `before_close`。拒绝这批输入，不修改原时间。即使收市也必须到达该版的实际 `available_at`，采集时刻不参与选版。

| 市场 | 常规日线最早公开时间（当地） | 可信日历确认的半日市 |
|---|---|---|
| [US 常规交易](https://www.nyse.com/trade/hours-calendars) | 16:00，按纽约时区计算夏冬令时 | 13:00 |
| [HK 收市竞价](https://www.hkex.com.hk/services/trading-hours-and-severe-weather-arrangements/trading-hours/securities-market?sc_lang=en) | 16:10 | 12:10 |
| [CN_A 收盘集合竞价](https://www.szse.cn/www/investor/knowledge/stock/deal/t20191204_572383.html) | 15:00 | 不提前 |

港股取随机收市窗口末端，可能保守拒绝已在窗口内收市的记录。数据中心可向 `check_file` 和 `read_for_storage` 传入关键字参数 `half_days=frozenset({day})`，其中 `day` 为本市场日历核实过的当地 `datetime.date`。默认和命令行都按常规时段检查，文件不得自行指定半日市。此检查不能证明当天开市或证券可交易。其他特殊时段需另核。

### 来源标识和版本摘要

同一来源、市场和类型内，日线的来源代码与交易日只能映射到一个证券。财报的来源标识、指标、期初与期末只能映射到一个发行人。[SEC CIK](https://www.sec.gov/search-filings/edgar-search-assistance/accessing-edgar-data) 在同批不同报告期也须对应同一申报人。换内部编号不能重复接收同一来源事实。允许同一发行人的不同上市证券、同一证券不同交易日、同一报表的不同指标。读入器检查批内冲突，数据中心仍须用历史主数据复核跨批映射。

标准记录及其序列化结果包含 `record_hash`，只由程序计算。算法为 SHA-256，输出 64 位小写十六进制。按如下约定重算。

1. 取标准化记录的全部字段（空扩展列例外，见下文），包括从批头注入的 `source_key`、`market`、`kind`、身份、证据编号、量价或财务值、版本及公开与可用时刻。排除 `record_hash` 自身和 `collected_at`，重采同版保留采集审计且摘要不变。文件路径、布局和授权位不属于记录内容。
2. 日期用 ISO 日期字符串，时刻转 UTC 后用 Python `isoformat()`（偏移 `+00:00`）。金额、价格为不带指数的字符串，去小数尾零和多余小数点，负零归为 `"0"`。整数和空值保留 JSON 类型。
3. 以 `{"v1": 标准字段对象}` 为结构，键名排序，紧凑 JSON、UTF-8 编码后取摘要。金额、来源、内部归属或版本证据变化均会改变摘要。摘要用于比对内容，不能证明授权或来源真实性。

## 本地选列适配

下列六种 M1 布局将来源选列放进每行的 `fields` 对象，替换对应的标准字段。**其他身份、版本、时点和证据仍须随行提供**。不得在外层重写映射结果。每种布局的合成输入见 `tests/test_sources.py` 的 `projected`。只适配下列明示口径，未验证真实导出或获得供应商使用权。

| 市场和布局 | `fields` 精确选列 | 归一化与须另附的依据 |
|---|---|---|
| US `alpha_daily` | `1. open`、`2. high`、`3. low`、`4. close`、`5. volume` | 未调整美元、整股、全时段。把原日期键放在外层 `trade_date`。仅接受独立授权文件，官方 demo 不可使用 |
| US `sec_revenues` | `cik,taxonomy,tag,unit,start,end,val,accn,form` | [Company Concept](https://www.sec.gov/search-filings/edgar-application-programming-interfaces) 的 `us-gaap/Revenues`、USD，限 10-K、10-Q 及其 /A。CIK 补齐十位作来源标识，accession 作版号。缺原版时拒绝以 /A 起链。需单独核实本期、比较期及更正关系，申报日不充当公开时刻 |
| CN_A `daily` | `ts_code,trade_date,open,high,low,close,vol` | 未复权人民币，日期 YYYYMMDD，常规交易量按手乘 100 精确转股，不含盘后成交量。限已确认一手计量为 100 股的输入 |
| HK `hk_daily` | 同上 | 未复权港元，股数原值，日期 YYYYMMDD。按[接口说明](https://tushare.pro/document/2?doc_id=192)标为连续交易高低价，不裁剪竞价价格 |
| CN_A `income` | `ts_code,end_date,report_type,revenue` | 仅 `report_type="1"` 合并营业收入，人民币元，期末 YYYYMMDD。须附真实期初和每版时点，单次最新表不能还原历史 |
| HK `hk_income` | `ts_code,end_date,ind_name,ind_value` | 仅「营业额」且已核实为人民币元的选列，期末 YYYYMMDD。须附期初和合并口径依据，其他币种改用标准布局 |

选列中的数值用十进制字符串，股数换算不取整。沪深北标识为六位代码加 `.SH/.SZ/.BJ` 之一，港股为五位代码加 `.HK`。后缀只校验格式，不证明历史上市状态。

## M1.5 本地布局

[三地来源增量核验](data-coverage.md#m15-增量核验与准入)记录 SEC、Massive、EODHD、Norgate 及两地替补来源的窗口、成本和五项权利。现有 `sec_revenues` 仍可导入，但营收不能独立满足年度指标。外部名册、行情和事件先按下文标准字段交付。Massive 名册的 `date/active` 与日线历史分开核，EODHD 拆股调整量不得冒充原始股数，Norgate 更新器需 Windows 且个人订阅不可共享。三地均无已核准实源批次。

### SEC 季度包选列

仅解析管理员在仓库外依据[官方表定义](https://www.sec.gov/files/financial-statement-data-sets.pdf)选出的 UTF-8 JSON。保留季度包版本、原件和传播证据供本地复核。程序不下载或解压原包。先按申报选取年度主表与本期列，剔除比较期、分部及不相关标签。交付时多余、矛盾或遗漏的选列会拒收整批。

- 批头沿用 `v1`，`market=US`、`kind=fact`、`layout=sec_fsds`、`timezone=America/New_York`。`records` 为 SUB，`row_count` 数申报，另附 `num` 与 `num_count` 数 NUM。两表各为 1 至 10,000 行，整份文件上限 8 MiB，按完整链拆批。校验摘要中的 `rows` 为展开后的指标行数。
- SUB 逐行提供 `adsh`（十位、两位、六位数字以连字符相连）、`cik`（1–10 位数字字符串）、`sic`（1–4 位数字字符串或 null）、`form`、`fp`、`fy`（四位整数）、`period`、`filed`（两者 YYYYMMDD）、`accepted`（经核对时区后带偏移的接收时刻）。另附 `issuer_id`、原件实际 `period_start/period_end`（YYYY-MM-DD）、`evidence_id`、`revision_no`、`supersedes` 和独立的 `published_at/available_at/collected_at`。申报日不推算传播时刻，接收时间必须早于公开时刻，拒绝直接套用申报日零时。若只知道披露日期，须另证保守可用边界，无法核实则不导入。程序无法辨别人为编造的延迟。
- `adsh` 成为 `source_version`，CIK 左补零至十位作为 `source_symbol`。`fp=FY`，首版 `10-K`，更正 `10-K/A` 指向前一申报，允许乱序，不允许缺原版。保留 `fiscal_year`、`fiscal_period`、`form_type`、`consolidation_scope=consolidated`、仅供审计的 `accepted_at`。
- 按 [SUB 主键定义](https://www.sec.gov/files/financial-statement-data-sets.pdf#page=2)，一个申报编号只对应一条 SUB。财报和行业投影均在 `sec_sub` 保留十位 `cik` 和四位 `sic`（财报可显式为 null）。一个发行人可有多只证券。同一申报跨证券、指标、来源及历版的发行人、CIK 和 SIC 须一致，CIK 不得改绑发行人。新申报可变更 SIC。
- 两种投影共同保留[表单、财年、财期、申报日与接收时刻](https://www.sec.gov/files/financial-statement-data-sets.pdf#page=6)，分别映射到 `form_type`、`fiscal_year`、`fiscal_period`、`filed_date`、`accepted_at`。本布局只收 `period` 与实际期末一致的原件，统一保存为 `period_end`。行业和流量项还保留 `period_start`，时点项期初为 null。上述字段参与记录摘要。前导零、等价时区规范化后重放不新增记录。
- 按 `adsh` 核对上述原件字段及修订链，跨文件、跨批次复用同一申报号描述不同报告期、申报日或接收时刻均拒收。独立来源各自核验 `published_at/available_at`。例如行业证据先到、财报数据稍后才可用，可分别选版。不能用接收时刻推算任何一方的可用时间。
- 本布局以原件实际起止日（含两端）交叉核查年度，接受含相应二月的完整年度（365 或 366 天）和 52 或 53 周年度（364 或 371 天）。仅给 `qtrs=4` 不足以证明期间完整。过渡短期和其他特殊跨度不能用此布局通过。标准布局的美股年度准入也核对相同的净利润期间、首版 `10-K` 和更正 `10-K/A`，把 `10-Q` 标作 FY 无效。
- NUM 每行提供 `adsh,tag,version,ddate,qtrs,uom,segments,coreg,value`。`adsh` 必须关联到唯一 SUB。`version` 如 `us-gaap/2023`，可带月日。`ddate` 用 YYYYMMDD，须与 SUB 的 `period` 及原件期末同日。FSDS 月末取整与实际日期不符的特殊财年需回查原件后另用标准布局，不能推算期初。`segments`、`coreg` 都须显式为空串或 null，`uom` 须为同一受支持的报告币种，`value` 以货币主单位的十进制字符串交付。`qtrs` 为整数。同一申报同指标只收一行，不在不同修订间补数。
- 历史行业单独授权。`kind=industry`、`layout=sec_sic` 的 `records` 沿用 SUB 选列，每行再给当时对应的 `security_id` 和 `effective_date`，不携带 NUM。按当期 SIC 左补至四位，前两位作 `sector_code`，分类标识 `SEC-SIC`。拒绝空值、全零及原版早于申报公开当地日生效。原始事件随新申报另起生效日，更正同一事件须保持原键和链。没有映射则报告缺口，禁止拿最新行业填旧日期。

| NUM 标签 | 指标 | qtrs | 要求 |
|---|---|---:|---|
| `NetIncomeLoss` | `net_income` | 4 | 必需，可为负 |
| `Assets` | `assets` | 0 | 必需，严格大于零 |
| `Revenues` | `revenue` | 4 | 可选 |
| `NetCashProvidedByUsedInOperatingActivities` | `operating_cash_flow` | 4 | 可选 |
| `Liabilities` | `liabilities` | 0 | 可选 |

### 标准扩展与哈希兼容

- `listing` 新增 `security_type`（`common_stock/etf/fund/preferred/adr/other`）、布尔 `is_primary_listing`、当地 `listing_date`。仅退市事件可有非负每股 `settlement_amount`、`settlement_currency` 和原因标识 `delisting_reason`。真实准入要求金额、同本币及不早于退出的 `settlement_date`。有证据的零金额与未知严格区分，末价不能代替清算款。
- `daily` 增加布尔 `open_tradable`、`halted_at_open`、`limit_up_open`、`limit_down_open`。开盘停牌与可成交不可同真，不能同时涨停和跌停。全天停牌用上市状态表达，恢复交易追加新状态。没有开盘证据不得从日线成交量推定可交易。
- `action` 原有分红和拆股字段不变。更正不可改变行动类型、币种或生效键。`calendar` 增加非负整数 `settlement_days`。例如[美股标准交收](https://www.sec.gov/exams/educationhelpguidesfaqs/t1-faq)自 2024-05-28 由 T+2 改为 T+1，按适用规则送入历史日历和同期费表，不从当前规则倒推。
- `industry` 支持 `industry_code/sector_code`。`fact` 支持上述五个年报元数据字段，其他市场也可按标准布局提供。年度两项应共用报告版本。上述扩展均可省略。仅扩展字段为 null 时从载荷与 `record_hash` 省略。旧版中的 null（如 `supersedes` 或时点项的 `period_start`）、显式 false 和零仍参与摘要。补入信息须追加修订。

### 独立费表 fee-v1

`--fees` 指向单独受信台账，结构沿用[历史文件授权台账](history.md#授权本地文件)，每项 `grant.kind=fee`。文件对象只有 `source_key`、`row_count`、`records`，每行以下字段全部必需。一个文件只含一个市场，币种须为本币，授权按费表来源单独核。不得把费表放入六类历史批次。

| 字段 | 约定 |
|---|---|
| `schema_version,market,currency,side` | `fee-v1`、市场、本币、`buy/sell` |
| `effective_date,valid_until` | 生效日含当天，失效日不含当天，末段可为 null。按市场、方向、生效日唯一，跨文件也不得重叠 |
| `commission_rate,commission_per_share,min_commission,fixed_fee` | 比率、每股、最低佣金、每笔固定费。非负十进制字符串，比例按小数 |
| `stamp_duty_rate,exchange_regulatory_rate,slippage_bps` | 印花税率、交易及监管费率、单边滑点基点。非负十进制字符串 |
| `settlement_days,sellable_after_days` | 交收周期、可卖等待天数，均为非负整数的十进制字符串，分别核对 |
| `evidence_id,source_version,published_at,available_at` | 规则依据与版本、带时区秒级公开及可用时刻。开盘未可用视为无效 |

`alphamind.sources.fees.Fee` 及 `freeze_fees` 返回不可变行及按市场、方向、生效日排序的元组。费率十进制定点序列化。`fee_digest` 对该有序行数组的紧凑、键排序 JSON 取 SHA-256，授权凭据独立列示。保留对应受信文件和摘要，变更须重新冻结。复现同时核对历史快照摘要和费表摘要。完整双布局、费表与控制数的合成构造见 `tests/test_m15_sources.py` 中的 `fixture`。

## 交给数据中心

- `alphamind.sources.files.synthetic_batch(market, kind)` 返回内置合成批次。仅在隔离合成空间演示。真实路径通过可信台账创建 `alphamind.sources.contracts.Grant`，按来源、市场、类型和授权证据编号绑定。所有用途默认关闭，文件不能声明分级或权限。`data_class` 默认 `pending_authorization`（待授权），另有 `synthetic`（合成）、`probe_only`（仅试通）和 `verified_real`（已核实实源）。本地命令即使有单次校验权也保持待授权，不自动提升分级。`can_auto_access` 单独表示自动访问权，默认关闭，既不由本地校验或手动试通推得，也不会触发任务。前缀和手动参数只标明操作范围，授权原件、有效期和用途须由接入方复核。
- `check_file(path, grant, cutoff=None)` 需要 `can_validate`，只返回摘要。`read_for_storage(path, grant)` 额外要求来源分级为 `verified_real` 且具有 `can_retain`，返回不可变 `Batch`，不写库。后续派生、展示及再分发要分别检查 `batch.grant` 的 `can_derive`、`can_display`、`can_redistribute`。严禁直接把文件字段传给权限构造器。
- 保存 `batch.records` 的全量版本和授权引用。来源、市场、类型内，日线以证券和交易日为键，财报以发行人、指标、期初、期末为键。跨批同键同版同内容幂等，不同内容冲突回滚。更正只追加，关联前版。调用 `batch.as_of(cutoff)` 先按公开且可用筛选，再按键取最高版。冻结后保存选中记录 ID，旧快照按原 ID 回读。
- 主数据另供证券、发行人、交易所、历史代码、币种、上市区间、每手股数和交易日历。行业归属要有分类版本、有效区间、纳入剔除及公布和可用时点。退市另供最后交易、终止上市、结算与转板。停复牌要有起止时段和来源。分红拆股要有公告、登记、除权、生效、到账、金额与币种或比例，以及各自修订链。缺任何配套批次须报告缺口，不能用当前成分或复权值回填。
- 本批次没有成交额、复权因子和可交易状态的保证。现有合成表的非空字段、精度及全时段价格约束未必适用，集成时先核口径，禁止填常数、截断、改价或直接灌入合成表。按历史证券池和日历核对应有行数后才能报告缺失率。
- 命令退出码 0 表示当前检查通过，1 表示数据、权限或传输失败，2 表示参数错误。审计子命令返回结构化阻断报告，其余命令失败只输出 `SourceError` 分类，如 `retention_denied`、`scope_mismatch`、`count_mismatch`、`duplicate_record`、`invalid_revision`、`invalid_time`。不记录输入、路径、响应或异常上下文。
