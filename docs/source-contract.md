# 三地来源接入与数据中心契约 v1

[覆盖与权限表](data-coverage.md)区分接口试通、未请求和待授权。模块不连接数据库、不创建任务、不产生交易信号。交易日、会计期、来源证据与版本由输入给出。**缺少合法输入时只跑合成样例。**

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

1. 取标准化记录的全部字段，包括从批头注入的 `source_key`、`market`、`kind`、身份、证据编号、量价或财务值、版本及公开与可用时刻。排除 `record_hash` 自身和 `collected_at`，重采同版保留采集审计且摘要不变。文件路径、布局和授权位不属于记录内容。
2. 日期用 ISO 日期字符串，时刻转 UTC 后用 Python `isoformat()`（偏移 `+00:00`）。金额、价格为不带指数的字符串，去小数尾零和多余小数点，负零归为 `"0"`。整数和空值保留 JSON 类型。
3. 以 `{"v1": 标准字段对象}` 为结构，键名排序，紧凑 JSON、UTF-8 编码后取摘要。金额、来源、内部归属或版本证据变化均会改变摘要。摘要用于比对内容，不能证明授权或来源真实性。

## 本地选列适配

除 `standard` 外，下列布局将来源选列放进每行的 `fields` 对象，替换对应的标准字段。**其他身份、版本、时点和证据仍须随行提供**。不得在外层重写映射结果。每种布局的合成输入见 `tests/test_sources.py` 的 `projected`。只适配下列明示口径，未验证真实导出或获得供应商使用权。

| 市场和布局 | `fields` 精确选列 | 归一化与须另附的依据 |
|---|---|---|
| US `alpha_daily` | `1. open`、`2. high`、`3. low`、`4. close`、`5. volume` | 未调整美元、整股、全时段。把原日期键放在外层 `trade_date`。仅接受独立授权文件，官方 demo 不可使用 |
| US `sec_revenues` | `cik,taxonomy,tag,unit,start,end,val,accn,form` | [Company Concept](https://www.sec.gov/search-filings/edgar-application-programming-interfaces) 的 `us-gaap/Revenues`、USD，限 10-K、10-Q 及其 /A。CIK 补齐十位作来源标识，accession 作版号。缺原版时拒绝以 /A 起链。需单独核实本期、比较期及更正关系，申报日不充当公开时刻 |
| CN_A `daily` | `ts_code,trade_date,open,high,low,close,vol` | 未复权人民币，日期 YYYYMMDD，常规交易量按手乘 100 精确转股，不含盘后成交量。限已确认一手计量为 100 股的输入 |
| HK `hk_daily` | 同上 | 未复权港元，股数原值，日期 YYYYMMDD。按[接口说明](https://tushare.pro/document/2?doc_id=192)标为连续交易高低价，不裁剪竞价价格 |
| CN_A `income` | `ts_code,end_date,report_type,revenue` | 仅 `report_type="1"` 合并营业收入，人民币元，期末 YYYYMMDD。须附真实期初和每版时点，单次最新表不能还原历史 |
| HK `hk_income` | `ts_code,end_date,ind_name,ind_value` | 仅「营业额」且已核实为人民币元的选列，期末 YYYYMMDD。须附期初和合并口径依据，其他币种改用标准布局 |

选列中的数值用十进制字符串，股数换算不取整。沪深北标识为六位代码加 `.SH/.SZ/.BJ` 之一，港股为五位代码加 `.HK`。后缀只校验格式，不证明历史上市状态。

## 交给数据中心

- `alphamind.sources.files.synthetic_batch(market, kind)` 返回内置合成批次。仅在隔离合成空间演示。真实路径通过可信台账创建 `alphamind.sources.contracts.Grant`，按来源、市场、类型和授权证据编号绑定。所有用途默认关闭，文件不能声明分级或权限。`data_class` 默认 `pending_authorization`（待授权），另有 `synthetic`（合成）、`probe_only`（仅试通）和 `verified_real`（已核实实源）。本地命令即使有单次校验权也保持待授权，不自动提升分级。`can_auto_access` 单独表示自动访问权，默认关闭，既不由本地校验或手动试通推得，也不会触发任务。前缀和手动参数只标明操作范围，授权原件、有效期和用途须由接入方复核。
- `check_file(path, grant, cutoff=None)` 需要 `can_validate`，只返回摘要。`read_for_storage(path, grant)` 额外要求来源分级为 `verified_real` 且具有 `can_retain`，返回不可变 `Batch`，不写库。后续派生、展示及再分发要分别检查 `batch.grant` 的 `can_derive`、`can_display`、`can_redistribute`。严禁直接把文件字段传给权限构造器。
- 保存 `batch.records` 的全量版本和授权引用。来源、市场、类型内，日线以证券和交易日为键，财报以发行人、指标、期初、期末为键。跨批同键同版同内容幂等，不同内容冲突回滚。更正只追加，关联前版。调用 `batch.as_of(cutoff)` 先按公开且可用筛选，再按键取最高版。冻结后保存选中记录 ID，旧快照按原 ID 回读。
- 主数据另供证券、发行人、交易所、历史代码、币种、上市区间、每手股数和交易日历。行业归属要有分类版本、有效区间、纳入剔除及公布和可用时点。退市另供最后交易、终止上市、结算与转板。停复牌要有起止时段和来源。分红拆股要有公告、登记、除权、生效、到账、金额与币种或比例，以及各自修订链。缺任何配套批次须报告缺口，不能用当前成分或复权值回填。
- 本批次没有成交额、复权因子和可交易状态的保证。现有合成表的非空字段、精度及全时段价格约束未必适用，集成时先核口径，禁止填常数、截断、改价或直接灌入合成表。按历史证券池和日历核对应有行数后才能报告缺失率。
- 命令退出码 0 表示当前检查通过，1 表示数据、权限或传输失败，2 表示参数错误。失败只输出 `SourceError` 分类，如 `retention_denied`、`scope_mismatch`、`count_mismatch`、`duplicate_record`、`invalid_revision`、`invalid_time`。不记录输入、路径、响应或异常上下文。
