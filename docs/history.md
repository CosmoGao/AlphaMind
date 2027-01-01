# 历史数据中心

数据中心按市场、交易日和当地截止时间重放已知信息。默认离线，只使用内置合成样例。**当前获准用于历史研究的三地实源批次均为 0**。接口试通、待授权、合成演示与授权实源的边界见[来源覆盖表](data-coverage.md)。不自动联网、调用模型或启动定时采集。

冻结后可在同页进入[研究卡工作台](research.md)，按证券生成、回读与对照三张研究卡。

## 从空库演示

1. 按 [README](../README.md) 在隔离目录设置数据库口令。启动前再为应用设置独立的随机环境变量 `ALPHAMIND_ADMIN_TOKEN`，至少 32 字符。保持回环绑定。执行 `docker compose up -d --build --wait`，应用自动升级至单一迁移头。无需启用模型或 CLI Runner。
2. 进入[数据中心](http://127.0.0.1:8000/admin/history.html)，也可从模型管理页顶部进入。令牌仅在当前页内存中使用。默认查询港股合成区，初次为空。在「合成样例与更正」选择「导入三地样例」。首导 81 行，再导新增 0 行。选「授权实源」可独立检查本地覆盖。没有授权批次时会显示缺口。
3. 保留交易日 `2024-03-15` 和当地截止时间 `2024-04-02T05:30`。在「制造」行业搜索 `SYN`，点击代码查阅日线、财报、行业、上市状态及公司行动。展开各行可查看来源、时间、版号、前版记录 ID、证据和摘要。切换港股、A 股、美股，核对同一发行人的不同证券、币种与时区。
4. 点击「冻结全市场快照」并记下编号。展开演示区，选择「补入合成更正」。三地新增共 6 行。相同查询下，合成主证券收盘价从 2.5 变成 2.7，营收从 123.50 变成 120。再次冻结会得到新编号。在「冻结快照」输入原编号回读，原版不变。
5. 更正于 `2024-04-01T21:00:00Z` 公开，30 分钟后可用。港股及 A 股用当地 `2024-04-02T05:29` 和 `05:30`，美股用当地 `2024-04-01T17:29` 和 `17:30` 对照。交易日改为 3 月 13 日可见旧代码及原行业，3 月 15 日可见停牌证券 `OLD`，3 月 16 日休市，3 月 18 日该证券已退市，其他证券缺当日日线。演示日历只覆盖这些日期和 3 月 14 日。

也可在应用容器执行以下两步。在两步之间查询、冻结便于比较。第二步含完整链，可以从空库直接导入。

```bash
docker compose exec app alphamind history-demo
docker compose exec app alphamind history-demo --phase later
```

## 授权本地文件

仅由能操作本地数据库的管理员执行。将独立核验过的台账与对应输入置于仓库、镜像上下文之外。台账仅允许受信任的管理员编写和维护。先核对授权原件、使用主体、有效期、来源标识、历史回放与展示范围。程序验证台账中的授权位，无法代替授权真实性审查。仅接入能持续保留和本地展示的材料，授权变更时先停用相关库并复核存量使用范围。禁止把探针、合成样例或受限数据改名导入。

```bash
uv run --locked alphamind history-import --ledger "$LEDGER"
```

使用 Compose 时，可将仅含复核材料的目录只读挂入一次性应用容器，沿用该隔离项目的数据库。先确保服务已迁移，文件对容器内应用用户可读。

```bash
docker compose run --rm --no-deps -v "$APPROVED_INPUT:/input:ro" app \
  alphamind history-import --ledger /input/ledger.json
```

台账是含 `files` 数组的 UTF-8 JSON 对象，每项绑定一个文件与独立授权。相对路径以台账目录为准。下面仅展示**会被拒绝**的未授权初始状态。数据文件本身不能含授权字段。

```json
{
  "files": [{
    "file": "sessions.json",
    "grant": {
      "market": "HK", "kind": "calendar", "source_key": "local-example",
      "evidence_id": "review-required", "data_class": "pending_authorization",
      "can_validate": false, "can_retain": false, "can_derive": false, "can_display": false
    }
  }]
}
```

- 逐项检查 `verified_real`、`local-` 来源以及校验、留存、派生、展示四项权限。缺任一项时在读取输入前拒绝整组。自动访问和再分发权独立，默认关闭。本入口不提供网络获取和外部分发。实源和合成记录按分级、市场分区查询，探针结果没有导入入口。
- 每次 1 至 100 份文件，每份 1 至 10,000 行、最多 8 MiB。单一事务、咨询锁 `1003`。日历先行，其余文件在同一事务内交叉核对，先前已导入的主数据可复用。成功按文件返回市场、类型、新增及重复行数。仅含重复项的重试不新增批次。错误退出码 1，仅输出分类。排除错误后可整组重试。
- 所有文件沿用[标准信封、标识、收市约束和时间格式](source-contract.md)。行情 `daily`、财报 `fact` 直接经 `read_for_storage`，支持标准布局和六种选列。其余四类使用 `layout=standard`。这四类每行必填 `effective_date`、`published_at`、`available_at`、`collected_at`、`evidence_id`、`revision_no`、`source_version`、`supersedes`。除日历外还需 `security_id` 和 `issuer_id`。合成字段示例见 `src/alphamind/domain/history/demo.py` 的 `references` 和 `tests/test_history.py` 的 `local_files`。

| 类型 | 补充字段与解释 |
| --- | --- |
| 日历 `calendar` | 市场每日一条，`session` 为 `regular`、`half` 或 `closed`。半日市只接受美股和港股。无可见开市依据时不给当日成分 |
| 证券 `listing` | 首行标记上市生效，后续状态变更均提供完整 `ticker`、`exchange`、`currency`、`lot_size`（股）、`state`（`active/suspended/delisted`）。停牌保留成分，复牌追加 active，退市日起排除。退市必填 `last_trade_date`，可附 `settlement_date` 和 `successor_id`。一个市场内按历史代码核对日线，可在原证券退出后复用代码 |
| 行业 `industry` | `taxonomy` 为含版本的分类标识，`industry` 为行业名称或明确移出时的 null。新事件接替旧归属，`valid_until` 可指定不含当天的失效日。缺失不回填 |
| 公司行动 `action` | `action_id`、`action_type`、`ex_date`、`record_date`、`payment_date`。分红 `dividend` 提供每股 `amount` 与 `currency`，拆股 `split` 提供每股换得股数 `ratio`。金额、比例用正十进制字符串。按生效日纳入，保留各日期，不自动复权 |

证券状态和行业以市场当地日为粒度。交易日按当地日期比较，不以 UTC 日期截断。每个文件包含本次涉及记录的完整修订链。日线键为证券与交易日，财报键为发行人、指标、期初和期末。日历按日期，证券状态和行业按证券及生效日，公司行动按证券及行动编号。一个市场及分级内同键只接受一条权威来源链。同版不同内容或来源报 `version_conflict`，断链报 `invalid_revision`，身份冲突报 `identity_conflict`、`ticker_conflict` 或 `listing_conflict`。同发行人跨市场仍逐市场验证来源与权限。

跨文件校验在同一保存点内完成。任一冲突都会撤销本次台账新增的所有批次和记录。

- 财报按来源、来源标识、指标、期初和期末核对唯一发行人，所有布局共用这条规则。美股历史版本中出现符合 SEC 格式的十位 CIK 和申报编号组合时，该来源下的 CIK 跨期也只能对应同一发行人。即使先导入标准格式，之后的 SEC 文件整批重复，仍可核对归属。
- 上市事件与日线按全部版本的可用时刻逐点核对。同一时刻先选出每个逻辑键已公开且可用的最高版。若当时已有该证券的上市事件，日线交易日须为正常交易状态且代码一致。同日代码冲突报 `ticker_conflict`。
- 退市按每段上市期分别检查。最后交易日当天可有成交，晚于它的日线报 `listing_conflict`。例如 3 月 15 日的日线和声明最后交易日为 14 日的退市公告曾同时可见，即便后来公告更正或证券重新上市，仍拒收造成冲突的整组文件。若日线直到更正生效且可用时才可见，两版公告与日线可以共存。查询、冻结只采用当时已生效、已公开且可用的记录。
- 半日市更正为常规市后，已接纳的日线按逻辑键、版次和记录摘要判重。重送原版不新增记录，改写原版报 `version_conflict`。新日线和新修订都按最新可信日历检查，收市前公布报 `before_close`。按更正后日历查询时过早公布的旧版留下缺口，原冻结快照仍按编号回读。

## 查询与研究接口

`/api/v1/history` 下的接口均需管理员 Bearer 认证。请求和响应禁止缓存，使用回环地址。根概览中的 `synthetic_only` 保留原合成演示约定。历史数据中心的分级以各次查询返回的 `data_class` 为准。

| 入口 | 参数及返回 |
| --- | --- |
| `POST /demo` | 查询参数 `phase=initial` 或 `later`，只写内置合成区 |
| `GET /as-of` | `market=HK`、`trade_date=2024-03-15`、`cutoff=2024-04-02T05:30`、`data_class=synthetic` 或 `verified_real`。不带偏移的截止点按市场时区解析，夏令时歧义或跳时拒绝。也可给含秒及偏移的 ISO 时间 |
| `GET /coverage` | 同上四项必填。管理用当前库存诊断，分未导入、日期不匹配、截止时不可见和已有可见记录。仅返回类别，不能用于历史推断 |
| `POST /freeze` | JSON 提供上述四项，可带 `expected_digest` 核对查询结果。空池或摘要已变化拒绝。返回编号 `id` 与冻结内容，相同证据重试返回同一编号 |
| `GET /snapshots/{id}` | 回读该编号对应的冻结记录。原合成接口与基线不接受数据中心编号 |

查询、覆盖诊断和冻结都按市场时区核对截止时间。若换算后的当地日期早于交易日，返回 HTTP 409 和 `invalid_cutoff`。

查询先限制生效日、交易日或期末不晚于交易日，再筛 `published_at <= cutoff` 且 `available_at <= cutoff`，最后按逻辑键取最高版。采集时间仅用于审计。日线按当日有效代码、开市依据和停牌状态复核。错配或缺失保留缺口，不填零或沿用前收。日线覆盖分母为当日非停牌上市证券数，其余为当日上市证券数。分子按具备至少一条相应记录的证券计。无公司行动记录不能证明当日没有事件。

```python
from alphamind.domain.history.query import read_snapshot

snapshot = read_snapshot(db, snapshot_id)
for security in snapshot["items"]:
    print(security["security_id"], security["gaps"])
```

读取接口接收 SQLAlchemy 会话及 `decision_snapshots.id`。`history-v1` 提供 `sessions`、`coverage`、`batches`、`delisted`、`gaps` 与完整 `items`。每项含 `listing_history`、`listing`、`industry`、当日 `bar`、历史 `bars`、`facts` 和 `actions`。十进制值以字符串保真，日线未复权，报告金额以报告币种主单位计。记录含批次、来源、证据、版号、前版 ID、三个时间和记录摘要。行业及代码筛选只改变列表。冻结在同一事务内保存所选记录 ID，回读校验编号清单、成分数和摘要。摘要按契约版本、分级、市场、交易日、UTC 截止点及逻辑键排序的版本摘要计算，独立于自增编号和拆批方式。

## 迁移与验证

升级前停止写入并备份。在独立副本执行 `alembic upgrade head` 和 `alembic check`。`0003` 在 `0002` 后新增三张只追加表。尚无历史批次和历史快照时可执行 `alembic downgrade 0002` 再升级。有数据时拒绝有损降级，回退使用独立卷恢复升级前备份，保留新卷。

```bash
uv run --locked pytest -q tests/test_history.py
bash scripts/verify_compose_e2e.sh
```

[浏览器验收命令](model-runtime-design.md)同时验证数据中心和模型管理。测试使用隔离数据库和合成输入，覆盖两次导入、更正、关模型读取、重建与旧版回读。当前按市场聚合本地历史并在页面分页，未做全市场长历史容量测试。合成覆盖不证明实源完整或可回测。
