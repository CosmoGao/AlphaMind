# 单机架构与时点约束

一个非 root 应用容器提供 REST、探针和同一份 Python CLI。PostgreSQL 16 只加入内部网络，命名卷保存数据。应用等待数据库健康，先执行 Alembic 再启动 Uvicorn。只在本机回环验证，不提供公网认证、定时调度或实盘能力。构建会拉取依赖，研究路径只调用本地合成逻辑。

调用方提交时区明确的截止时间，服务以 UTC 存储，日期型交易日保留市场日历语义。每个写请求或命令是一个事务。合成导入和冻结共享事务级咨询锁。请求失败回滚，模型可分类的失败作为研究结果提交留痕。进程存活与数据库就绪分别检查；就绪需设置合法、数据库可连接且仅有一个与代码相等的迁移头。

## 核心数据流

实线为数据库外键，虚线为 JSON 中的引用。图中省略重复的来源外键和自引用，完整列定义见 `alembic/versions/0001_m0_core_schema.py`。

```mermaid
erDiagram
    issuers ||--o{ securities : lists
    data_sources ||--o{ ingestion_runs : supplies
    ingestion_runs ||--o{ market_bars : imports
    ingestion_runs ||--o{ corporate_actions : imports
    ingestion_runs ||--o{ fundamental_facts : imports
    securities ||--o{ market_bars : trades
    securities ||--o{ corporate_actions : adjusts
    issuers ||--o{ fundamental_facts : reports
    decision_snapshots ||--o{ decision_snapshot_items : freezes
    securities ||--o{ decision_snapshot_items : includes
    issuers ||--o{ decision_snapshot_items : identifies
    market_bars o|--o{ decision_snapshot_items : closes
    fundamental_facts }o..o{ decision_snapshot_items : selects
    decision_snapshots ||--o{ baseline_runs : scores
    decision_snapshots o|--o{ model_invocation_logs : grounds
    model_runtimes o|--o{ model_task_routes : overrides
    model_runtimes ||--o{ model_invocation_logs : serves
```

| 表 | 身份、版本与查询方式 |
|---|---|
| `issuers`、`securities` | 发行人代码唯一，报告币种属于发行人；证券由市场、交易所、代码和上市时刻唯一确定，独立交易币种、状态和手数 |
| `data_sources`、`ingestion_runs` | 来源键关联市场、类型及授权；批次键唯一，记录载荷哈希、起止时间、状态、插入及累计跳过数。重复请求返回本次计数，同键异载荷拒绝 |
| `market_bars`、`corporate_actions`、`fundamental_facts` | 来源内业务键分别为证券和交易日、证券和行动类型及除权日、发行人和指标及财期。与修订号联合唯一，按主体与可用时间索引。记录内容哈希唯一，后续修订引用上一版 |
| `decision_snapshots`、`decision_snapshot_items` | 市场、截止点、股票池定义版本构成唯一冻结键。每证券一行，保留发行人、可空行情 ID、有序财务 ID 数组、项和整份摘要；表头冻结项数，防止事后插入新证券 |
| `baseline_runs` | 唯一运行键，引用冻结快照和策略组，保存代码版本、配置哈希、模型开关、分量及结果摘要。相同结果允许重复留痕 |
| `model_runtimes`、`model_task_routes`、`model_invocation_logs` | 运行时键唯一，至多一个全局默认；任务唯一、可继承；调用记录固化实际路由、版本、研究引用和重试链。见[接入设计](model-runtime-design.md) |

三类事实均要求可用时间不早于公开时间。先筛 `available_at <= cutoff`，再对同来源业务键取最高可见修订；行情还需交易日不晚于截止日。每个合成证券只有一个行情源。冻结时按证券稳定排序，使用业务内容与记录哈希计算 SHA-256，排除生成时间和数据库序号。回读按保存的 ID 取行，重新校验摘要；按时点查询独立筛选。数据库拒绝更新、删除和清空事实、冻结记录、基线及调用日志。

## 如何复核

在空的隔离库用 `/docs` 调用以下接口，公共前缀为 `/api/v1/snapshots`。

1. 两次 `POST /seed` 分别插入 8 和 0 条事实。HK 与 CN_A 合成证券共享财报，币种和每手股数独立。另有 US 证券。
2. `POST /freeze` 请求体为 `{"market":"HK","cutoff":"2025-04-04T22:00:00Z"}`，保留返回的 ID。该日恰好可见第一版年度指标。
3. `POST /seed?phase=later` 追加下期公告和年度更正。用 `GET /{id}` 和 `GET /as-of?market=HK&as_of=2025-04-04T22:00:00Z` 比对完整内容。将冻结截止点改为 `2025-05-02T22:00:00Z`，验证年度值由 100 变为 125，更正指向旧 ID。
4. 重复 `POST /{id}/baseline`，按十进制定点价格计算收盘相对开盘变化，另取最新财期合成指标，两个分量分别保留。运行键不同、结果摘要相同。可用 `POST /verify` 一次核验整个流程。

### 缺批次与旧快照冲突

M0 只提供两批固定数据。冻结前先检查该市场对应的成功导入记录。首批包含上市信息和初始事实。HK 和 CN_A 共享同一发行人，从季度公告可用的 `2025-05-02T10:00:00Z` 起均需要第二批；年度更正到当天 22 时才可见。US 不依赖第二批。不同偏移量表示的同一时刻使用同一冻结键。

- 缺批次时，`POST /freeze` 返回 HTTP 409 和 `missing_batch`，不写入快照。按提示调用 `POST /seed?phase=initial` 或 `POST /seed?phase=later` 后再试。`GET /as-of` 可随时预览已入库事实，不保证批次完整。
- 若旧版本曾提前冻结，补导后同键摘要可能与重查不符。`POST /freeze`、涉及该快照的 `POST /verify` 和新基线请求会返回 HTTP 409 和 `snapshot_conflict`。`alphamind verify-pit` 遇到该冲突会打印诊断并退出 1。用 `GET /{id}` 回读旧快照，按同一市场与截止点调用 `GET /as-of` 比对；保留原库，在独立空库按顺序冻结，或运行 `bash scripts/verify_compose_e2e.sh` 完成隔离验证。

治理发行人和上市信息的接口未开放。公司行动仅入库留痕，不参与本例的日内价格分量。真实历史回放还需版本化交易日历、行业、停复牌、手数、公司行动和多源优先级，不能把今天的状态用于旧时点。

## 后续关联（尚未建表）

| 阶段 | 关联与复核 |
|---|---|
| M1 | `research_cards` 引用快照、发行人或证券及调用 ID。证据逐条保存来源、事实版本、定位和失效条件；重做生成新卡 |
| M2 | 实验清单固定数据、策略、风险、费率与代码版本。组合目标关联实验、快照与研究卡，保留约束前后差异 |
| M3 | 模拟订单由目标生成，逐笔关联成交、部分成交或放弃原因；预测按市场日历绑定第 40 个交易日，届时关联结果和行业、选股、成本归因 |
| M4 | 注册所有候选与父版本，关联滚动样本外窗口、压力测试和并行模拟，保留人工批准及可回退的旧版本 |
