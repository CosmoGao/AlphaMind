# 研究卡工作台

在[数据中心](http://127.0.0.1:8000/admin/history.html)选择冻结快照和证券，一次保存行业、基本面、个股三张卡。每组共用同一市场、交易日、当地截止点和证据清单。程序计算数值，模型选读默认关闭。这里没有选股排名、收益预测、交易或自动模型升级。

## 从空库到两版研究卡

使用独立的演示目录与全新项目名。从仓库根目录在同一 Bash 会话下运行。管理员令牌、数据库口令仅放在本机私有环境，分别随机生成，勿放入命令历史或截图。已有数据卷不可套用新口令。先确认回环端口空闲，演示只需应用和 PostgreSQL。

```bash
export COMPOSE_PROJECT_NAME="research-demo-$(python3 -c 'import secrets; print(secrets.token_hex(8))')"
export ALPHAMIND_DB_PASSWORD="$(python3 -c 'import secrets; print(secrets.token_hex(32))')"
export ALPHAMIND_ADMIN_TOKEN="$(python3 -c 'import secrets; print(secrets.token_hex(32))')"
export ALPHAMIND_BIND_HOST=127.0.0.1 ALPHAMIND_PORT=8000
export ALPHAMIND_HTTP_TARGETS="" ALPHAMIND_CLI_ENGINE=""
unset COMPOSE_PROFILES
docker compose --env-file /dev/null up --build -d --wait
docker compose --env-file /dev/null exec app alembic current
```

1. 确认迁移到 `0004`。在本机安全读取上一步的管理员令牌进入数据中心。在「合成样例与更正」选择「导入三地样例」，首导共 81 行。保留交易日 `2024-03-15`、当地截止 `2024-04-02T05:30`，逐市场查询并「冻结全市场快照」。记下三个编号。
2. 在每份快照下依次选择本市场的主证券，点击「生成三张研究卡」。切换行业、基本面、个股，展开「口径与证据」再展开记录，可查证据号、批次、来源、修订、前版、公开及可用时间。停牌证券 `OLD` 缺当日日线。主证券改查 3 月 13 日会显示旧代码 `FORMER`、材料行业与短窗口缺口。
3. 点击「生成三张研究卡」重做，选择旧版对照。相同快照和研究口径应得到相同数值摘要。选择「补入合成更正」后新增 6 条，再查询、冻结并生成。在「对照版本」选择原版，营收应从 123.50 变为 120，收盘从 2.5 变为 2.7。展开更正记录核对前版指针。切换到「冻结快照」输入旧编号，旧卡仍显示原值。
4. 更正于 `2024-04-01T21:30:00Z` 可用。将截止时间分别切到港股及 A 股当地 4 月 2 日 05:29、美股当地 4 月 1 日 17:29，重新冻结仍读到原版。比较不同日期前要核对两边的交易日、截止时间、报告期与币种。界面会标记数值、单位、缺口、公式或来源记录不同的指标。
5. 可选验证只使用[本地模拟服务](model-runtime-design.md)。先在没有默认服务时选「生成解释」，应提示缺失且数值不变。设模拟服务 A 为默认后重试。再只把行业分析指定到模拟服务 B，重做并分别查看行业和个股的调用详情。行业应切换到 B，个股保留 A。停用全部服务后重做，数据摘要应保持一致。
6. 记录研究卡编号与两种摘要。以下命令保留卷重建，再从原快照回读并比对。最后一条只停止演示项目，保留卷和数据。若要继续使用，请在结束会话前将凭据和项目名另存至本机安全位置。

```bash
docker compose --env-file /dev/null exec app alphamind status
docker compose --env-file /dev/null down
docker compose --env-file /dev/null up -d --wait
docker compose --env-file /dev/null exec app alphamind status
# 在浏览器完成回读后
docker compose --env-file /dev/null down
```

| 市场 | 合成主证券 | 报告 / 报价币种 | 真实接入边界 |
|---|---|---|---|
| 港股 | `SYN-HK` | CNY / HKD | 日线与财报待授权，未请求 |
| 美股 | `SYN-US` | USD / USD | 日线 100 行示例、银行监管季报 1 行仅试通接口。上市公司财报仍有缺口 |
| A 股 | `SYN-CN_A` | CNY / CNY | 日线与财报自动访问条件待核，未请求 |

[来源覆盖表](data-coverage.md)记录各市场的试接日期、来源和限制。以上流程不访问数据供应方，三地可用于历史研究的实源批次均为 0。授权本地输入走[历史数据中心](history.md)的独立台账校验。授权实源与合成演示分区，实源仅限本机计算和展示，解释接口拒绝外发。

## 研究口径 research-v1

- **时点与身份**。按 `snapshot_id` 校验并回读冻结的历史记录 ID。交易日限定生效日期，截止点限定公开和可用版本。采集时间只供审计。财报按发行人，日线、行业和公司行动按上市证券。分类、同行和历史价格都取自同一市场的这份快照。
- **行业**。同分类体系、同行业的上市证券含停牌。覆盖率为有当日日线数除以样本数。价格景气度取收盘高于开盘的证券占有日线证券的比例，至少两只。经营景气度按发行人去重，在与本公司同报告期和币种的样本中，统计营收同比增长占比。要求上年同期起止月日完全一致、同币种、基数为正，至少两家。内置样例只有一期，明确显示缺口。同行营收中位数和差额排除本发行人。日内价格广度不能单独证实经营改善。
- **基本面**。选最近可见期末，流量取该期末最长的已见期间，资产与负债取同一期末。不拼接单季与累计数，不跨期补值，不换汇。净利润、经营现金流分别除以营收，负债除以资产。分母非正、负债为负、币种不同或缺项时保留原值，相关比率留空。
- **估值参考**。已见股息率取截至交易日近 365 个自然日已除息的每股现金分红，按后续拆股折算后求和，再除以未复权收盘价。只有已生效且已可见的记录才能参与。缺分红、缺当日价格、币种不一致或分红与拆股同日时留空。公司行动覆盖不全可能低估该比率。当前契约缺股本和每股收益，市盈率显示缺口。
- **个股**。收盘价和成交股数保留原值。交易日向前最多取 20 个开市日，跳过已知休市日，遇日历断档、停牌、缺报或退市截断。只把区间内已除权的拆股折入历史价格，不含分红。至少两条日线计算首末折算价变化，至少三条计算相邻变动率的样本标准差，不年化。百分数按十进制计算，保留至多六位小数。缺项为 `null`，不补零。

## 接口与版本

前缀为 `/api/v1/history/research`，沿用管理员 Bearer 认证和禁止缓存策略。示例中的快照号取自冻结响应，证券标识取自同一份快照的 `items`。触发写入前核对当前快照。版本目录按生成顺序列出，允许跨日期对照，不进入计算过程。

| 方法及相对路径 | 输入及结果 |
|---|---|
| `POST` 根路径 | `{"snapshot_id":1,"security_id":"SYN-LISTING-HK"}`。每次成功提交追加一版，返回整组。网络中断后先查目录确认是否已生成 |
| `GET` 根路径 | 同名查询参数，返回同分级、市场、证券及发行人的版本目录，含前版指针和摘要 |
| `GET /{id}` | 按研究卡编号读入原文、证据、推断、反证、失效条件及独立追加的解释历史。指标 `record_ids` 可逐一查询响应内的 `evidence` |
| `POST /{id}/explain/{section}` | 首次传 `{}`。未配置、限额、超时或不可用时，按上次返回的尝试序号传 `{"previous_attempt":1}` 重试。每次新调用使用新的 `X-Request-ID` UUID。重复请求或旧序号返回 409 |

行业 `industry` 对应 `industry_analysis`，基本面 `fundamentals` 对应 `filing_extraction`，个股 `stock` 对应 `stock_analysis`。数值先提交，后续请求才发送合成指标选项和证据编号。模型仅选择已有指标，程序按选项呈现可核对的解读，拒绝自由文本。解释含生成时间、指标标识、实际调用编号、模型和配置版本。无默认配置时没有调用编号。模型调用成功但输出越界时，研究卡显示解释缺失。切换服务后重试沿用原证据和调用链。所有路径保持 `signal=null` 与 `signal_emitted=false`。

## 迁移与自动复验

升级前停写并备份。先在独立副本执行 `alembic upgrade head`、`alembic check`。迁移 `0004` 在 `0003` 后新增两张只追加的表。无卡时可 `alembic downgrade 0003` 再升级。有卡时拒绝有损降级，保留新卷，用独立卷恢复升级前的备份。

```bash
uv sync --locked --python 3.12
uv run pytest -q tests/test_research.py
npm install --ignore-scripts --prefix build/browser --no-save playwright-core@1.66.1
NODE_PATH="$PWD/build/browser/node_modules" CHROME_BIN="$(command -v chromium)" \
  ALPHAMIND_BROWSER_TEST=1 ALPHAMIND_SCREENSHOTS=build/screens \
  bash scripts/verify_compose_e2e.sh
```

脚本创建并清理隔离卷，校验已有快照升级、三地各两版三张卡和模拟解释保卷重建、停用模型复算、拒绝有损回退。浏览器使用本机 Chromium，覆盖宽窄屏、浅深色、键盘、加载、空态、失败、证据下钻及更正对照。
