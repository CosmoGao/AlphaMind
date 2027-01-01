# M2 · 复现 experiment-v1

**仅合成验证，非真实历史业绩。** [冻结实验](experiment-m0.md)规定假设和否证条件。本入口没有接入任何获准的真实批次，无从判断投资假设是否成立。历史名册和退市结算、逐日开盘条件、公司行动、行业、逐版合并年报、日历与费表仍需逐市场通过[数据覆盖审计](data-coverage.md)。引擎不读取模型设置，不发起网络访问，不写入历史库。

## 在仓库根目录复现

```bash
uv sync --locked --python 3.12
mkdir -p build
uv run --locked python -m alphamind.domain.backtest > build/experiment.json
uv run --locked python -m alphamind.domain.backtest > build/replay.json
cmp build/experiment.json build/replay.json
uv run --locked pytest -q tests/test_backtest*.py
```

命令输出一个 JSON 对象。默认生成 32 个虚构证券、2019 年初至 2025 年 2 月 25 日的 1,606 个工作日，含虚构早收、开盘拒单、停复牌、改行业、拆股、分红、清算和更正。生成器有意使用简化工作日历，仅用于确定性对账。2019 年预热，2020–2021 年检查流程，2022–2024 年样本外，之后 40 日只供结算标签。默认产生 261 次周决策、每本账 1,305 条日记录。未满窗口的短样本仅用于边界验证。

合成证券 `S00` 的更正年报同时提供净利润和期末总资产。总资产数值沿用首版，更正版有独立的版本标识和可用时刻。重算时按新 `experiment_id` 另存报告，保留历史报告供追溯。旧版生成器只更正净利润，相关报告不可用作研究判断。

```python
import json
from pathlib import Path
from alphamind.domain.backtest.engine import digest

report = json.loads(Path("build/experiment.json").read_text(encoding="utf-8"))
assert report.pop("result_digest") == digest(report)
assert report["data_class"] == "synthetic" and not report["eligible_for_real_experiment"]
assert not report["config"]["model_enabled"]
assert len(report["runs"]) == 8
assert len({r["input_digest"] for r in report["runs"]}) == 1
print(report["sample"], report["label_counts"], report["verdict"]["invalid_reasons"])
```

- `experiment_id` 绑定来源批次、快照引用、不可变输入摘要、日历/行业/费表版本与摘要、配置哈希、提交、代码包摘要和依赖锁摘要。请在同一干净提交比较结果，脱离 Git 或无锁文件时相应元数据为 null。数据修订或换代码产生新 ID，保存方需单独保留旧报告。
- `result_digest` 为去掉该字段后的有序紧凑 UTF-8 JSON 的 SHA-256。日期用 ISO 格式，精确分数用整数字符串或分子/分母，金额及统计量用十进制字符串。排名按数组顺序读取。账本在独立的 50 位十进制上下文中计算，不做逐笔分币取整。
- `decisions` 记录共同池、原始因子、排除原因、排名与到期结果。`runs` 按成本及组别列出 `daily`、`weekly`、`orders`、`oos`、同档年化超额、平均目标换手、未成交率和累计归因。`verdict` 对比三组与纯价格组，任一无效条件令所有 `supported` 为 null。合成结果的有效性只适用于计算过程。

## 输入与可见性

`src/alphamind/domain/backtest/contracts.py` 定义单一市场的冻结记录及元组输入 `Inputs`。市场决定时区和本币，不折算或合并其他市场。可用 `synthetic(missing_liquidation=True)` 构造缺清算边界。实源接缝只接收上游已核验的 [history-v1](history.md) 回读序列和独立审计结果。

```python
from alphamind.domain.backtest import from_history, run
from alphamind.domain.history.query import read_snapshot


def replay(db, snapshot_ids, fee_rows, coverage_audit, saved_plans):
    views = ({"id": i, **read_snapshot(db, i)} for i in snapshot_ids)
    data = from_history(views, fee_rows, audit=coverage_audit, calendar_plans=saved_plans)
    return run(data)
```

按交易日依次传入同市场、同分级、每个交易日当地收盘后两小时冻结的快照。逐日核对 `calendar` 和 `sessions` 中的当日记录，再按市场、日期和常规或早收日历复核 UTC 截止点。两者冲突、提前或延后冻结均报 `snapshot_cutoff_mismatch`。

合并快照时，首次出现的版本只能在上一快照截止点之后使用，即使源端标注了更早的可用时间。这也适用于日历。周一补录的周五早收修订保留在版本链中，周五仍按原开盘时可见的计划回放，保留原截止点和当时可见的日线。周四提前决策需要当时可见的周五休市依据。缺少计划或事后补录休市都不能倒推周四调仓。

M1 的 `sessions` 只包含截至当日已生效的日历。为判断提前结束的交易周，调用方在冻结快照的同一事务中，另存当时已经公布、可用且已采集的本周后续计划，按 `snapshot_digest` 关联。下面用合成库演示留取一日的计划。

```python
from datetime import timedelta
from alphamind.domain.history import query, store


def capture(db, day, cutoff):
    key = query.freeze(db, "synthetic", "US", day, cutoff)
    view = query.read_snapshot(db, key)
    friday = day + timedelta(days=4 - day.weekday())
    calendar = store.records(db, "synthetic", "US", kind="calendar", cutoff=cutoff)
    rows = [r for r in calendar if day.isoformat() < r["effective_date"] <= friday.isoformat()]
    return key, {view["snapshot_digest"]: rows}
```

回放时将各日留存的映射合并传给 `calendar_plans`。也可按冻结时保存的记录 ID 清单回读，核对原摘要。禁止用后来的库存按旧截止点重新查询，源端时间无法证明当时已入库。缺少留存材料时省略该参数，无法确认提前休市的周不倒推决策。没有获准的实源材料时仍只做合成验证。

计划仅供周末判断，不增加交易日、交收日或评分天数。每个版本从首次留取的截止点开始可用，同一天取已冻结的最高可见修订。计划与快照不匹配、记录摘要不符、同版冲突，或发布、可用、采集任一时刻晚于冻结点，均拒绝回放。报告的 `calendar_plans` 保留快照与批次引用、记录 ID 和摘要、版次及各个时刻。`calendar_plans_digest` 和输入摘要共同绑定复现依据。独立合成生成器直接提供带版次和双时间的日历，无需额外留取计划。

行业缺口从确认它的快照截止点起生效，四组共同排除该证券。此后每次开盘和收盘分别检查当时最近的缺口，只有新证据生效且可见后才能恢复行业，代码可以与原来相同。开盘后才可见的分类不影响当日开盘限额和归因。

调用方负责将已审计的费表和同批审计绑定，不能用其他市场或批次的结论替代。实源要求来源授权、逐日冻结、`eligible_for_real_experiment=true` 和空的 `blocking_reasons`。没有权限的文件、线上探针、未经校验的快照均不属于此接口。旧数据缺字段时保留缺口，不推算历史行业、年报口径、上市类型、开盘条件或交收天数。

| 输入 | 逻辑键与边界 |
| --- | --- |
| 日历 | 当地日期，`regular/half/closed`，开盘前已知 `settlement_days`。按交易日索引计数，跳过休市。沿用 M1 时区和收市时间，含早收及夏令时 |
| 名册 | 证券号与生效日，按发行人关联年报，保留交易所、主上市标志、类型、上市日、状态、整手单位和退市每股清算额、币种、到账日 |
| 行业 | 证券号与生效日，使用当日有效分类版本和两位数字代码，可取历史行业代码前两位。过期、移除或缺失不回填 |
| 日线 | 证券号与交易日，未复权开收盘价、股数、可验证开盘、熔断和双向涨跌停标志。日线仅作为当日成交结果的证据，开盘撮合只读取开盘价与开盘状态，当日收盘与成交量不参与下单 |
| 财报 | 发行人、指标、期初和期末。净利润覆盖[完整财年](source-contract.md)（含首尾日的 365 或 366 天，或 52 / 53 周），总资产为期末时点值，期初为空。两项均须合并口径、同报告币种，资产为正 |
| 公司行动 | 证券号与行动编号，保留生效、除权和付款日。按每股现金或新旧股数比计，现金不再投资 |
| 费表 | `fee-v1` 按市场、方向和生效日选版，区间含起日不含 `valid_until`。含本币、七项十进制字符串、`settlement_days`、`sellable_after_days`、`evidence_id`、`source_version` 与双时间。交收与可卖天数接收 1 至 5 位 ASCII 数字字符串，兼容同范围的规范化整数，拒绝缺失、负数、小数、布尔值。无显式版号时为第一版 |

所有记录先过滤 `published_at <= cutoff` 且 `available_at <= cutoff`，再选同键最高 `revision_no`。生效日不得晚于计算日。仅日期的披露按下一个当地交易日收盘才可见。日历按开盘前公布的计划确认，每个交易日只用当日截止时可见的后续计划识别周末。临时休市不得倒推提前调仓。周四已知周五休市、周五临时复市时保留周四决策，周五开盘可执行，周五收盘不在同一周重复决策。每周最后交易日收盘后两小时为决策截止点，保存 UTC。后补的历史记录不得改变之前的冻结截面。开盘使用当时生效的名册、手数、行业和费表，行情更正不得回填历史委托。费表缺失、交收规则缺失或冲突、快照前视直接阻断。

## 同池、目标与成交

每次周决策都按上述截止点取各指标的最新可见修订，再锁定发行人截至决策日最近的 `FY` 期末。只有同一申报、同一版本的 `net_income` 与 `assets` 才能相除。两项的 `source_version`、`revision_no` 和已有申报字段（`source_key`、`fiscal_year`、`form_type`）必须逐项相同。年度末次覆盖审计不能替代这一步。

美股还须按最新可见修订核验[年报表单](source-contract.md)。首版（`revision_no = 1`）只接受 `10-K`，后续更正只接受 `10-K/A`。即使两项都标作 `FY` 且期间完整，表单缺失、两项同为季报或表单与修订号不符时，仍视为年报缺口。

最新年度缺项、版本不齐或申报不合格时，四组共同排除该发行人名下的相关证券，年报缺口记为 `missing_fundamental`。不退回旧版或更早年度。待两项合法且齐备后在后续决策重新检查入池条件，不回填旧快照或改写旧决策。

1. 当日尚未退市名册为排除比例分母。先筛主上市普通股（US 限 NYSE 和 Nasdaq）、含上市日在内满 126 个交易日、未停牌、近 20 个交易日有效量价不少于 15 日。以有效日收盘价乘股数的均值降序取前 80%，人数向上取整，同额按证券号升序。再查相隔 63 个交易日的有效端点、历史行业与年报，最后一次性排除行业单例。每只只记首个排除原因。转板、改名、并购不删旧持仓。
2. 从区间起始一股出发，按除权日顺序累计现金与拆分股数。起点当天除权不重复计，同日先按原股数计分派。P、F、I 及四组得分按[冻结公式](experiment-m0.md)用精确分数计算，同行均值排除自身，平均秩除以样本量，同分按证券号升序。
3. 每本账从 100 万本币空仓开始，现金零利率。按分数填满单股 5%、行业 25% 和总资金上限。用截止日收盘盯市权重作为调整前权重，应收计入现金权重。单边换手为证券与现金权重变动绝对值之和的一半，超过 20% 按上限除以换手同比缩小全部变动。首周同规。按收盘价换算股数差，遇次日拆股同比调整数量和参考价。
4. 仅下一交易日开盘先卖后买，同侧依分数顺序。无开盘证明、停牌、熔断、买入涨停或卖出跌停时拒绝。单笔上限为决策日及以前最近 20 个有效日平均成交股数的 1%，不足 20 日不得成交。受可卖股数、历史整手、可用现金与开盘风险余量限制，向下取整，余额当日撤销。开盘先按顺序试算整批，扣除全部买卖费用后，逐一核对当批有买入的证券及行业。任何一项超过 5% 或 25%，以本次总费用为下一次试算的最低预留，按原顺序从头重算整手数。预留只用于约束检查，最终仅记一次实际成交和费用。未加仓的被动漂移与收盘超限单列，只可减险。按决策价折算的未成金额除以全部委托金额，无委托记 null。
5. 设金额为开盘价乘成交股数，零股零费。以下各费项先计基础值，再按总成本倍数扣款。两档各自重算整手可负担量和此后全部账本。

```text
commission = max(min_commission, notional * commission_rate + shares * commission_per_share) + fixed_fee
taxes_and_fees = notional * (stamp_duty_rate + exchange_regulatory_rate)
slippage = notional * slippage_bps / 10000
total_cost = (commission + taxes_and_fees + slippage) * multiplier
```

合成费表固定单边 5 基点滑点，其余参数见报告 `fees`。孤立边界测试单用固定佣金 1 和滑点 5 基点。卖出净款按当日交收周期计应收，买入按当日可卖限制锁定，待交收款不能提前动用。日账本中交收及解锁索引自日历首个交易日的 0 起算。

拆股在除权日调整持仓与锁定数量，分红同日计应收，付款日转可用，非交易日到账在下一个交易日体现。

退市按核实金额转清算应收，保留退出股数和退市事件键，到账前分别以开盘及截止时可见的修订重估应收并更新到账日。变动记入当日 `liquidation_adjustment`，不改旧账。到账后才出现的更正标记无效，不倒扣现金。缺金额或到账日时，未转应收的保留原持仓，已转应收的暂停支付，均置无效。证券号和行动编号相同的分红或拆股只按首次可执行的除权记一次。除权后改期等无法核销的更正标记 `late_action` 并暂停结论。停牌沿用最近有效收盘并标记，缺价不填零。

## 到期、对账与否证

- 截止后第一交易日开盘至第 40 日收盘，按同一分派规则计总回报。开盘不可买入或决策日 1% 成交量上限不足开盘日一手时记 `untradable`，同时剔出评分和等权基准。提前退市按到期截止可见的同一退市事件最新条款计算，退出日不变，清算后保留现金。缺清算或到期价单列，尾部未到期不评分。每期减去同池可评分样本等权回报。最高与最低各五分之一的平均超额之差为分位差，人数向上取整。Spearman 对得分和超额取平均秩再算相关，样本或方差不足记 null。重叠窗口不作独立样本。
- Brinson 以同档纯价格组为基准，现金项含应收，现金零息，清算应收更正计入该段现金项的估值变化。隔夜和开盘后各用段初行业权重。基准空仓行业取同期池内该行业等权毛回报，池也为空时以零为参照。配置为各行业权重差乘基准行业相对基准组合毛回报之和，选股含交互，为实验组权重乘组间行业毛回报差之和。隔夜贡献乘基准日内毛增长倍数，日内贡献乘实验组隔夜毛增长倍数，两者相加后扣实际费用占各自昨收净值比例之差。残差为费后超额减去解释值，累计项是每日算术和。任一日绝对残差超过 `1e-30` 置无效。
- 样本外按每日净值几何复合以 252 日折年，夏普取零无风险日收益均值除以样本标准差乘 √252，最大回撤取前高至低点跌幅绝对值。按同档净值逐年比较，1x 年化超额或夏普增量不正、三年正超额少于两年、回撤扩大超过 3 个百分点、2x 年化超额不正或低于 1x 正超额的一半，任一成立即不支持改善。输入不一致、关键清算缺口、样本外年度不全、夏普不可计算等使整轮结论无效。
