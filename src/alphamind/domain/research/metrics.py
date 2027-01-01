"""纯计算。只接受已校验的冻结视图，证据编号指向该视图内的原始记录。"""

from datetime import date
from decimal import Decimal, localcontext
from itertools import pairwise
from statistics import median, stdev

from alphamind.domain.history.store import Row
from alphamind.domain.synthetic import digest
from alphamind.sources.contracts import canonical_decimal

VERSION = "research-v1"
NAMES = {
    "revenue": "营收",
    "net_income": "净利润",
    "operating_cash_flow": "经营现金流",
    "assets": "资产",
    "liabilities": "负债",
}


def number(value: Decimal | int) -> str:
    return format(value, "f")


def rounded(value: Decimal) -> str:
    result = format(value, ".6f").rstrip("0").rstrip(".")
    return "0" if result == "-0" else result


class Evidence:
    def __init__(self) -> None:
        self.records: dict[str, Row] = {}

    def metric(
        self,
        code: str,
        label: str,
        value: str | int | None,
        unit: str,
        formula: str,
        rows: list[Row],
        gap: str = "",
    ) -> Row:
        keys = []
        for row in rows:
            key = str(row["id"])
            self.records[key] = row
            keys.append(row["id"])
        return {
            "code": code,
            "label": label,
            "value": str(value) if value is not None else None,
            "unit": unit,
            "formula": formula,
            "record_ids": list(dict.fromkeys(keys)),
            "gap": gap if value is None else "",
        }


def report(item: Row) -> dict[str, Row]:
    """最近期末。同一截止日若有单季与累计，固定选择最长可见流量期。"""
    facts = item["facts"]
    end = max((f["period_end"] for f in facts), default=None)
    latest = [f for f in facts if f["period_end"] == end]
    start = min((f["period_start"] for f in latest if f["period_start"]), default=None)
    return {f["metric_code"]: f for f in latest if f["period_start"] in (None, start)}


def period(row: Row) -> str:
    start = row["period_start"]
    return (start + " 至 " if start else "") + str(row["period_end"])


def growth_breadth(
    ev: Evidence, basis: list[Row], issuers: dict[str, Row], current: list[Row], subject_issuer: str
) -> Row:
    """匹配上年完全相同的月日边界，不猜测闰日映射或会计期变化。"""
    pairs = growing = 0
    included = False
    prior = []
    for row in current:
        for fact in issuers[row["issuer_id"]]["facts"]:
            if fact["metric_code"] != "revenue" or fact["currency"] != row["currency"]:
                continue
            if all(
                fact[k][4:] == row[k][4:] and int(fact[k][:4]) + 1 == int(row[k][:4])
                for k in ("period_start", "period_end")
            ):
                prior.append(fact)
                if Decimal(fact["value"]) > 0:
                    pairs += 1
                    if row["issuer_id"] == subject_issuer:
                        included = True
                    growing += Decimal(row["value"]) > Decimal(fact["value"])
                break
    membership = "含本公司" if included else "本公司未入样"
    return ev.metric(
        "growth_breadth",
        "经营景气度",
        rounded(Decimal(100 * growing) / pairs) if pairs >= 2 else None,
        "%",
        f"营收同比增长 {growing} 家 / 上年同期基数为正的可比发行人 {pairs} 家 × 100，{membership}",
        basis + current + prior,
        "至少需要两家同期间、同币种且上年同期营收为正的发行人",
    )


def industry(view: Row, item: Row, facts: dict[str, Row], ev: Evidence) -> Row:
    sector = item["industry"]
    name = sector and sector["industry"]
    members = [
        i
        for i in view["items"]
        if name
        and i["industry"]
        and i["industry"]["industry"] == name
        and i["industry"]["taxonomy"] == sector["taxonomy"]
    ]
    basis = [r for i in members for r in (i["listing"], i["industry"])]
    if not members:
        basis = [item["listing"]] + ([sector] if sector else [])
    bars = [i["bar"] for i in members if i["bar"]]
    included = any(bar["security_id"] == item["security_id"] for bar in bars)
    membership = "含本证券" if included else "本证券未入样"
    up = sum(Decimal(b["close"]) > Decimal(b["open"]) for b in bars)
    missing = "缺少有效行业分类"
    revenue = facts.get("revenue")
    issuers = {i["issuer_id"]: i for i in members}
    comparable: list[Row] = []
    if revenue:
        for issuer, other in issuers.items():
            if issuer != item["issuer_id"]:
                comparable.extend(
                    f
                    for f in other["facts"]
                    if f["metric_code"] == "revenue"
                    and period(f) == period(revenue)
                    and f["currency"] == revenue["currency"]
                )
    peer = median([Decimal(f["value"]) for f in comparable]) if comparable else None
    currency = revenue["currency"] if revenue else ""
    revenues = ([revenue] if revenue and name else []) + comparable
    peer_rows = basis + revenues
    peer_gap = "缺少本公司营收" if not revenue else "没有同期间、同币种的其他发行人营收"
    if not name:
        peer_gap = missing
    difference = Decimal(revenue["value"]) - peer if revenue and peer is not None else None
    breadth = rounded(Decimal(up * 100) / len(bars)) if len(bars) >= 2 else None
    items = [
        ev.metric(
            "sector",
            "行业",
            f"{name} · {sector['taxonomy']}" if name else None,
            "",
            "交易日有效的分类及分类体系",
            basis,
            missing,
        ),
        ev.metric(
            "members",
            "行业样本",
            len(members) or None,
            "只",
            "本市场同体系、同行业上市证券，含停牌",
            basis,
            missing,
        ),
        ev.metric(
            "coverage",
            "日线覆盖率",
            rounded(Decimal(len(bars) * 100) / len(members)) if members else None,
            "%",
            f"有当日日线 {len(bars)} / 行业样本 {len(members)} × 100",
            basis + bars,
            missing,
        ),
        ev.metric(
            "breadth",
            "价格景气度",
            breadth,
            "%",
            f"收盘高于开盘 {up} / 有当日日线 {len(bars)} × 100，{membership}",
            basis + bars,
            "至少需要两只证券的当日日线",
        ),
        growth_breadth(ev, basis, issuers, revenues, item["issuer_id"]),
        ev.metric(
            "peers",
            "可比同行",
            len(comparable) if revenue and name else None,
            "家",
            "排除本发行人，同期同币种营收按发行人去重",
            peer_rows,
            missing if not name else peer_gap,
        ),
        ev.metric(
            "peer_median",
            "同行营收中位数",
            number(peer) if peer is not None else None,
            currency,
            "可比同行营收中位数" + (" · " + period(revenue) if revenue else ""),
            peer_rows,
            peer_gap,
        ),
        ev.metric(
            "peer_difference",
            "营收差额",
            number(difference) if difference is not None else None,
            currency,
            "本公司营收 − 同行营收中位数",
            peer_rows,
            peer_gap,
        ),
    ]
    return {
        "metrics": items,
        "inference": (
            f"有日线的 {len(bars)} 只证券中，{up} 只收盘高于开盘。仅反映当日价格广度。"
            if breadth
            else "行业日线不足，无法判断价格广度。"
        ),
        "counter": "停牌和缺报会改变样本。价格普涨也可能伴随盈利下降，单日广度不能证明经营改善。",
        "invalid_if": "分类、日线或可比财报更正后须重新取样。不同分类体系不合并。",
    }


def actions_since(item: Row, day: str) -> list[Row]:
    last_exit = max(
        (r["effective_date"] for r in item["listing_history"] if r["state"] == "delisted"),
        default="",
    )
    return sorted(
        (a for a in item["actions"] if last_exit < a["ex_date"] <= day),
        key=lambda a: (a["ex_date"], a["action_id"]),
    )


def adjusted(value: str, day: str, actions: list[Row]) -> Decimal:
    price = Decimal(value)
    for a in actions:
        if a["action_type"] == "split" and a["ex_date"] > day:
            price /= Decimal(a["ratio"])
    return price


def dividend_yield(view: Row, item: Row, ev: Evidence) -> Row:
    day = date.fromisoformat(view["trade_date"])
    actions = actions_since(item, view["trade_date"])
    window = [a for a in actions if (day - date.fromisoformat(a["ex_date"])).days < 365]
    divs = [a for a in window if a["action_type"] == "dividend"]
    splits = {a["ex_date"] for a in window if a["action_type"] == "split"}
    bar = item["bar"]
    result = None
    gap = ""
    if not bar or not divs:
        gap = "缺当日收盘价或近 365 日可见分红，不能推定为零"
    elif any(a["currency"] != bar["currency"] for a in divs):
        gap = "股息与报价币种不同，未换汇"
    elif any(a["ex_date"] in splits for a in divs):
        gap = "同日拆股与分红的先后口径不明"
    else:
        amount = sum(adjusted(a["amount"], a["ex_date"], window) for a in divs)
        result = rounded(amount * 100 / Decimal(bar["close"]))
    return ev.metric(
        "dividend_yield",
        "已见股息率",
        result,
        "%",
        "近 365 日已除息的每股分红按后续拆股折算求和 / 当日收盘价 × 100。仅限可见记录，覆盖可能不全",
        window + ([bar] if bar else []) + item["listing_history"],
        gap,
    )


def fundamentals(view: Row, item: Row, facts: dict[str, Row], ev: Evidence) -> Row:
    items = []
    for code, label in NAMES.items():
        row = facts.get(code)
        items.append(
            ev.metric(
                code,
                label,
                row["value"] if row else None,
                row["currency"] if row else "",
                "合并报表原值" + (" · " + period(row) if row else ""),
                [row] if row else item["facts"],
                "所选报告期无此项，不跨期补值",
            )
        )
    for code, title, top, base in (
        ("margin", "净利率", "net_income", "revenue"),
        ("cash_margin", "经营现金流率", "operating_cash_flow", "revenue"),
        ("debt_ratio", "资产负债率", "liabilities", "assets"),
    ):
        num, den = facts.get(top), facts.get(base)
        value = None
        gap = ""
        if not num or not den:
            gap = "缺同期间分子或分母"
        elif num["currency"] != den["currency"]:
            gap = "报告币种不一致，未换汇"
        elif Decimal(den["value"]) <= 0:
            gap = NAMES[base] + "非正，不可比"
        elif top == "liabilities" and Decimal(num["value"]) < 0:
            gap = "负债为负，需核实口径"
        else:
            value = rounded(Decimal(num["value"]) * 100 / Decimal(den["value"]))
        items.append(
            ev.metric(
                code,
                title,
                value,
                "%",
                f"{NAMES[top]} / {NAMES[base]} × 100",
                [r for r in (num, den) if r],
                gap,
            )
        )
    items.append(dividend_yield(view, item, ev))
    items.append(
        ev.metric(
            "pe",
            "市盈率",
            None,
            "倍",
            "收盘价 / 同币种每股收益",
            [item["bar"]] if item["bar"] else [],
            "缺少可核实的每股收益及股本口径",
        )
    )
    profit, cash = facts.get("net_income"), facts.get("operating_cash_flow")
    inference = "净利润与经营现金流缺项或币种不同，无法比较。"
    if profit and cash and profit["currency"] == cash["currency"]:
        relation = "低于" if Decimal(cash["value"]) < Decimal(profit["value"]) else "不低于"
        inference = "本期经营现金流" + relation + "净利润。需结合应收款和存货变化复核。"
    return {
        "metrics": items,
        "inference": inference,
        "counter": "回款时点可造成利润和经营现金流暂时背离。股息记录不全会低估已见股息率。",
        "invalid_if": "报告范围、期间、币种或股本口径变化时不可直接比较。更正后须重新生成。",
    }


def stock(view: Row, item: Row, ev: Evidence) -> Row:
    day = view["trade_date"]
    current = item["bar"]
    currency = view["currency"]
    bars = {r["trade_date"]: r for r in item["bars"]}
    last_exit = max(
        (r["effective_date"] for r in item["listing_history"] if r["state"] == "delisted"),
        default="",
    )
    # 从目标日逆推，遇到未知日历、缺报、停牌或上一段上市期即停止。
    window: list[Row] = []
    calendar = []
    expected = date.fromisoformat(day).toordinal()
    for session in reversed(view["sessions"]):
        d = session["effective_date"]
        if d <= last_exit or date.fromisoformat(d).toordinal() != expected:
            break
        expected -= 1
        calendar.append(session)
        if session["session"] != "closed":
            if d not in bars:
                break
            window.append(bars[d])
            if len(window) == 20:
                break
    window.reverse()
    start = window[0]["trade_date"] if window else day
    actions = [a for a in actions_since(item, day) if a["ex_date"] > start]
    prices = [adjusted(b["close"], b["trade_date"], actions) for b in window]
    changes = [(b / a - 1) * 100 for a, b in pairwise(prices)]
    trend = rounded((prices[-1] / prices[0] - 1) * 100) if changes else None
    volatility = rounded(stdev(changes)) if len(changes) > 1 else None
    today = ([current] if current else []) + [view["calendar"], item["listing"]]
    basis = window + actions + calendar + item["listing_history"]
    gap = "停牌，无当日日线" if item["listing"]["state"] == "suspended" else "无当日日线"
    splits = sum(a["action_type"] == "split" for a in actions)
    items = [
        ev.metric(
            "close",
            "收盘价",
            current["close"] if current else None,
            currency,
            "交易日未复权收盘",
            today,
            gap,
        ),
        ev.metric(
            "volume",
            "成交量",
            current["volume_text"] if current else None,
            "股",
            "交易日原始成交股数",
            today,
            gap,
        ),
        ev.metric(
            "observations",
            "连续日线",
            len(window),
            "条",
            "截至交易日最近 20 个开市日，遇日历断档、停牌、缺报或退市截断",
            basis,
        ),
        ev.metric(
            "trend",
            "区间价格变化",
            trend,
            "%",
            "（末日收盘 / 首日折算收盘 − 1）× 100",
            basis,
            "至少需要两条连续日线",
        ),
        ev.metric(
            "volatility",
            "日波动",
            volatility,
            "%",
            "相邻折算收盘价变动百分比的样本标准差（分母 n−1），不年化",
            basis,
            "至少需要三条连续日线",
        ),
    ]
    return {
        "metrics": items,
        "inference": (
            f"{start} 至 {day} 的价格变化为 {trend}%，仅描述已观察区间。"
            if trend
            else "缺连续日线，无法判断趋势。"
        ),
        "counter": "分红除息、低成交或短窗口可扭曲价格变化，不能据此推断未来表现。",
        "invalid_if": "日线、日历、上市状态或公司行动修订后须重算。",
        "basis": (
            f"已见 {splits} 次区间拆股。每个历史收盘价除以后续除权日的拆股比例连乘，"
            "按末日股数口径折算。无已见拆股时沿用原价，不计现金分红。公司行动可能不全。"
        ),
    }


def _digest_metric(metric: Row) -> Row:
    """仅规范化摘要副本，保留卡片和证据中的原始精度。"""
    result = {k: v for k, v in metric.items() if k != "record_ids"}
    if result["code"] != "sector" and result["value"] is not None:
        result["value"] = canonical_decimal(Decimal(result["value"]))
    return result


def calculate(view: Row, item: Row) -> Row:
    ev = Evidence()
    facts = report(item)
    with localcontext() as ctx:
        ctx.prec = 80
        sections = {
            "industry": industry(view, item, facts, ev),
            "fundamentals": fundamentals(view, item, facts, ev),
            "stock": stock(view, item, ev),
        }
    # 摘要不依赖数据库自增编号、批次划分、解释、生成时间或重做次数。
    fingerprint = digest(
        [
            VERSION,
            view["snapshot_digest"],
            item["security_id"],
            {key: [_digest_metric(m) for m in card["metrics"]] for key, card in sections.items()},
        ]
    )
    return {"sections": sections, "evidence": ev.records, "result_digest": fingerprint}
