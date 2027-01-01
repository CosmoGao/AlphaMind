"use strict";
const names = {
  price_only: "纯价格",
  price_plus_fundamental: "价格 + 基本面",
  price_plus_industry: "价格 + 行业",
  combined: "三者合并",
};
const groups = Object.keys(names);
const reasons = {
  missing_liquidation: "缺退市清算",
  halted: "开盘停牌",
  suspended: "停牌",
  limit_up: "涨停",
  limit_down: "跌停",
  unverified_open: "开盘条件未核实",
  unknown_listing: "上市状态未知",
  delisted: "退市",
  adv_limit: "成交量上限",
  sellable: "可卖限制",
  lot_size: "手数限制",
  cash: "资金不足",
  risk_limit: "风控限额",
  nonpositive_excess: "年化超额非正",
  insufficient_positive_years: "正超额不足两年",
  nonpositive_sharpe_delta: "夏普增量非正",
  drawdown_increase: "回撤扩大超 3 个百分点",
  nonpositive_stress_excess: "双倍成本超额非正",
  stress_decay: "超额衰减超过一半",
  scored: "已评分",
  mature: "已到期",
  untradable: "无法成交",
  early_liquidation: "提前清算",
  missing_price: "缺价格",
  immature: "未到期",
  liquidity: "成交额不足",
  missing_peer: "缺同行",
  missing_sector: "缺行业",
  missing_fundamental: "缺财报",
  listing_age: "上市时间不足",
  low_activity: "活跃度不足",
  not_primary_common: "非主上市普通股",
};
const explain = (code) => reasons[code] || code;
const root = "/api/v1/backtest";
let auth = "",
  report,
  series,
  pending = null;
const cost = () => Number($("#cost").value);
function selectedArm() {
  const group = $("#group").value;
  const multiplier = cost();
  return {
    multiplier,
    label: names[group] + " · " + multiplier + "x",
    query: "?group=" + group + "&cost_multiplier=" + multiplier,
  };
}
const day = () => $("#day").value;
const days = () => series.price_only;
for (const g of groups) $("#group").add(new Option(names[g], g));

for (const code of [
  "adv_limit",
  "sellable",
  "lot_size",
  "cash",
  "risk_limit",
  "halted",
  "suspended",
  "limit_up",
  "limit_down",
  "unverified_open",
  "unknown_listing",
  "delisted",
]) {
  $("#reason").add(new Option(explain(code), code));
}

async function api(path, method = "GET") {
  const { signal } = pending;
  const response = await fetch(root + path, {
    method,
    signal,
    cache: "no-store",
    headers: { Authorization: "Bearer " + auth },
  });
  signal.throwIfAborted();
  if (response.status === 403) {
    auth = "";
    $("#login").hidden = false;
    $("#workspace").hidden = $("#exit").hidden = true;
    throw new Error("管理员令牌无效或已过期。");
  }
  if (!response.ok)
    throw new Error(
      response.status === 409
        ? "实验冲突或未通过准入，请检查数据证据。"
        : "请求失败，请核对日期和实验编号。",
    );
  const data = await response.json();
  signal.throwIfAborted();
  return data;
}
function request(label, action) {
  return async () => {
    if (pending) return;
    pending = new AbortController();
    const focused = document.activeElement;
    $("#notice").className = "";
    $("#notice").textContent = label + "…";
    $("#retry").hidden = true;
    const controls = [...document.querySelectorAll("main :is(button,select,input):enabled")];
    controls.forEach((e) => (e.disabled = true));
    try {
      await action();
      $("#notice").textContent = "";
    } catch (error) {
      // 并行请求中任一失败，先让同一次操作的其余响应失效，再允许重试。
      pending.abort();
      $("#notice").textContent =
        error instanceof TypeError ? "无法连接应用，请稍后重试。" : error.message;
      $("#notice").className = "bad";
      $("#report").hidden = $("nav").hidden = true;
      $("#retry").hidden = !auth;
      $("#notice").scrollIntoView({ block: "center" });
    } finally {
      pending = null;
      controls.forEach((e) => (e.disabled = false));
      if (series) updateDates();
      if (focused?.isConnected && focused !== document.body) focused.focus({ preventScroll: true });
    }
  };
}
function number(x) {
  if (x == null || x === "") return null;
  const [a, b] = String(x).split("/");
  if (!b) return Number.isFinite(+a) ? +a : null;
  // 只用有效数字和位数差绘图，完整有理数留在精确值中。
  const n = a.replace(/^-/, "");
  const digits = (s) => Number(s[0] + "." + s.slice(1, 16));
  const value =
    (((a.startsWith("-") ? -1 : 1) * digits(n)) / digits(b)) * 10 ** (n.length - b.length);
  return Number.isFinite(value) ? value : null;
}
function fmt(x, places = 2, percent = false) {
  const n = number(x);
  if (n === null) return "—";
  return n.toLocaleString("zh-CN", {
    style: percent ? "percent" : "decimal",
    minimumFractionDigits: places,
    maximumFractionDigits: places,
  });
}
const pct = (x) => fmt(x, 2, true);
function table(title, headers, rows) {
  const box = node("div", "", "history");
  box.tabIndex = 0;
  box.setAttribute("role", "region");
  box.setAttribute("aria-label", title);
  const t = node("table");
  t.setAttribute("aria-label", title);
  const tr = t.createTHead().insertRow();
  for (const label of headers) {
    const th = node("th", label);
    th.scope = "col";
    tr.append(th);
  }
  const body = t.createTBody();
  for (const values of rows) {
    const row = body.insertRow();
    values.forEach((v, i) => {
      const cell = node(i ? "td" : "th");
      if (!i) cell.scope = "row";
      cell.append(v instanceof Node ? v : String(v ?? "—"));
      row.append(cell);
    });
  }
  box.append(t);
  return box;
}
function stats(entries) {
  const box = node("div", "", "stats");
  for (const [key, value] of entries) {
    const card = node("div");
    card.append(node("small", key), node("strong", value));
    box.append(card);
  }
  return box;
}
function raw(label, value) {
  const details = node("details");
  details.append(node("summary", label));
  details.ontoggle = () => {
    if (details.open && details.childElementCount === 1) {
      const pre = node("pre", JSON.stringify(value, null, 2));
      pre.tabIndex = 0;
      details.append(pre);
    }
  };
  return details;
}
function paging(selector, { page, page_size, total }, action) {
  const el = $(selector);
  el.replaceChildren();
  if (!total || (total <= page_size && selector === "#catalogPage")) return;
  const prev = node("button", "上一页"),
    next = node("button", "下一页");
  prev.disabled = page === 1;
  next.disabled = page * page_size >= total;
  prev.onclick = request("正在翻页", () => action(page - 1));
  next.onclick = request("正在翻页", () => action(page + 1));
  el.append(
    prev,
    node("span", page + " / " + Math.ceil(total / page_size) + " · 共 " + total + " 条"),
    next,
  );
}
function svg(tag, attrs) {
  const el = document.createElementNS("http://www.w3.org/2000/svg", tag);
  for (const [key, value] of Object.entries(attrs)) el.setAttribute(key, value);
  return el;
}
function chart(field, title, height) {
  const width = Math.max(230, $("#plots").clientWidth);
  const values = groups.flatMap((g) => series[g].map((r) => number(r[field])));
  const min = field === "nav" ? Math.min(...values) : 0,
    max = Math.max(...values);
  const x = (i) => 62 + (i * (width - 72)) / Math.max(days().length - 1, 1);
  const y = (v) => 10 + ((height - 40) * (field === "nav" ? max - v : v - min)) / (max - min || 1);
  const plot = svg("svg", {
    viewBox: [0, 0, width, height].join(" "),
    role: "img",
    "aria-label": title + "，下方可逐日查表",
  });
  function tick(left, top, value, anchor = "end") {
    const t = svg("text", { x: left, y: top, "text-anchor": anchor });
    t.textContent = value;
    plot.append(t);
  }
  for (const fraction of [0, 0.5, 1]) {
    const value = min + (max - min) * fraction;
    if (fraction && max === min) break;
    plot.append(
      svg("line", { x1: x(0), x2: width - 10, y1: y(value), y2: y(value), class: "grid" }),
    );
    tick(54, y(value) + 4, field === "nav" ? fmt(value / 10000, 1) + "万" : pct(value));
  }
  tick(x(0), height - 8, days()[0].day, "start");
  tick(width - 10, height - 8, days().at(-1).day);
  groups.forEach((g, i) => {
    const points = series[g]
      .map((r, j) => x(j).toFixed(2) + "," + y(number(r[field])).toFixed(2))
      .join(" ");
    plot.append(svg("polyline", { points, class: "arm" + i }));
  });
  return plot;
}
function charts() {
  if (!series || $("#report").hidden) return;
  $("#plots").replaceChildren(
    node("h3", "组合净值 · " + report.config.currency),
    chart("nav", "四组净值", 210),
    node("h3", "相对历史高点回撤"),
    chart("drawdown", "四组回撤", 124),
  );
}
new ResizeObserver(charts).observe($("#plots"));
groups.forEach((g, i) => {
  const sample = svg("svg", { "aria-hidden": "true" });
  sample.append(svg("line", { x1: 0, x2: 30, y1: 6, y2: 6, class: "arm" + i }));
  const item = node("span");
  item.append(sample, names[g]);
  $("#legend").append(item);
});
function attribution(label, rows) {
  return table(
    label,
    ["组别", "行业配置", "选股", "费用差", "费后超额", "残差"],
    rows.map(([name, a]) => [
      name,
      ...["allocation", "selection", "fee_difference", "net_excess"].map((k) => fmt(a[k], 5, true)),
      Number(a.residual).toExponential(2),
    ]),
  );
}
function overview() {
  const { sample, verdict, runs } = report;
  $("#sample").textContent =
    sample.start +
    " 至 " +
    sample.end +
    " · 含预热和标签期 · " +
    sample.securities.length +
    " 只证券 · " +
    sample.weeks +
    " 周决策 · " +
    runs[0].days +
    " 日账";
  $("#warning").hidden = verdict.valid;
  $("#warning").textContent =
    "实验无效，暂停结论。" + verdict.invalid_reasons.map(explain).join("、");
  const title = (r) => names[r.group] + " · " + r.cost_multiplier + "x";
  $("#metrics").replaceChildren(
    table(
      "四组双成本样本外指标",
      [
        "策略组 · 成本",
        "否证结论",
        "费后年化",
        "年化超额",
        "夏普",
        "夏普增量",
        "最大回撤",
        "回撤差",
        "正超额年数",
        "平均换手",
        "未成交率",
      ],
      runs.map((r) => {
        const o = r.oos,
          v = verdict.comparisons[r.group];
        const badge = !verdict.valid
          ? node("span", "无效", "badge bad")
          : !v
            ? node("span", "基准", "badge")
            : v.supported
              ? node("span", "未否证", "badge good")
              : node("span", "不支持", "badge caution");
        return [
          title(r),
          badge,
          pct(o.annualized),
          pct(r.annual_excess),
          fmt(o.sharpe),
          fmt(r.sharpe_delta),
          pct(o.drawdown),
          pct(r.drawdown_delta),
          v ? r.positive_years + " / 3" : "—",
          pct(r.turnover_decimal),
          pct(r.unfilled_rate),
        ];
      }),
    ),
  );
  $("#verdict").replaceChildren(
    ...Object.entries(verdict.comparisons).map(([g, v]) =>
      node(
        "p",
        names[g] +
          " · " +
          (!verdict.valid ? "实验无效" : v.failures.map(explain).join("、") || "未触发否证条件"),
      ),
    ),
  );
  $("#totals").replaceChildren(
    node("h3", "累计归因"),
    attribution(
      "累计归因",
      runs.map((r) => [title(r), r.cumulative_attribution]),
    ),
  );
  $("#counts").replaceChildren(
    ...stats(Object.entries(report.label_counts).map(([k, v]) => [explain(k), v])).children,
  );
  const dl = node("dl");
  for (const [k, v] of Object.entries({
    实验编号: report.experiment_id,
    输入摘要: report.input_digest,
    结果摘要: report.result_digest,
    来源批次: report.batches.join("、"),
    日历计划: report.calendar_plans_digest,
    费表摘要: report.fee_digest,
    代码提交: report.commit,
    依赖锁: report.lock_digest,
  })) {
    dl.append(node("dt", k), node("dd", v || "无可核实记录"));
  }
  $("#manifest").replaceChildren(dl, raw("冻结清单、版本与精确指标", report));
}
function updateDates() {
  $("#prev").disabled = day() <= days()[0].day;
  $("#next").disabled = day() >= days().at(-1).day;
}
async function ledger() {
  const date = day();
  const index = days().findIndex((r) => r.day === date);
  if (index < 0) {
    $("#daily").replaceChildren(node("p", "请选择本实验的交易日。"));
    $("#atDay").replaceChildren();
    $("#holdings").replaceChildren(node("p", "该日无账本。"));
    return;
  }
  const arm = selectedArm();
  const points = groups.map((g) => series[g][index]);
  $("#daily").replaceChildren(
    table(
      date + " 逐日数据",
      ["策略组", "净值", "回撤"],
      points.map((r, i) => [names[groups[i]], fmt(r.nav), pct(r.drawdown)]),
    ),
  );
  const label = date + " · " + arm.multiplier + "x 日度归因";
  $("#atDay").replaceChildren(
    node("h3", label),
    attribution(
      label,
      points.map((r, i) => [names[groups[i]], r.attribution]),
    ),
    raw("查看当日精确归因", points),
  );
  const h = await api("/" + report.id + "/holdings" + arm.query + "&day=" + date);
  const box = $("#holdings");
  box.replaceChildren(
    node("h3", date + " · " + arm.label + " · " + report.config.currency),
    stats([
      ["可用现金", fmt(h.cash)],
      ["未交收卖款", fmt(h.unsettled_sales)],
      ["持仓市值", fmt(h.market_value)],
      ["当日费用", fmt(h.fees)],
    ]),
  );
  const breaches = Object.entries(h.passive_breaches);
  box.append(
    node(
      "p",
      breaches.length
        ? "被动超限 · " + breaches.map(([key, value]) => key + " " + pct(value)).join("、")
        : "当日收盘无被动超限",
      breaches.length ? "bad" : "",
    ),
  );
  if (h.receivables.length)
    box.append(
      table(
        "应收款",
        ["证券", "类型", "到账日", "金额"],
        h.receivables.map(([due, type, s, v]) => [
          s,
          type === "liquidation" ? "清算" : "分红",
          due || "待核实",
          fmt(v),
        ]),
      ),
    );
  else box.append(node("p", "无分红或清算应收款"));
  box.append(
    table(
      "逐证券持仓",
      ["证券", "股数", "市值", "权重", "估值"],
      Object.entries(h.positions).map(([s, n]) => [
        s,
        n,
        fmt(h.position_values[s]),
        pct(h.weights[s]),
        h.stale.includes(s) ? "沿用上次收盘" : "当日收盘",
      ]),
    ),
    raw("精确账本与开盘超限", h),
  );
}
async function orders(page = 1) {
  const arm = selectedArm();
  let path = "/" + report.id + "/orders" + arm.query + "&page_size=12&page=" + page;
  if ($("#reason").value) path += "&reason=" + $("#reason").value;
  if ($("#status").value) path += "&status=" + $("#status").value;
  if ($("#orderDay").value) path += "&day=" + $("#orderDay").value;
  const data = await api(path);
  $("#arm").textContent = arm.label;
  paging("#orderPage", data, orders);
  const states = { filled: "全部成交", partial: "部分成交", rejected: "拒单" };
  const box = $("#fills");
  if (!data.total) {
    box.replaceChildren(node("p", "没有匹配的委托。"));
    return;
  }
  box.replaceChildren(
    table(
      "委托明细",
      [
        "证券",
        "日期",
        "方向",
        "状态",
        "原因",
        "委托",
        "成交",
        "未成交",
        "成交价",
        "总费用",
        "佣金",
        "税费",
        "滑点",
      ],
      data.items.map((r) => {
        const f = r.fill,
          c = f.costs;
        return [
          r.security_id,
          r.day,
          r.side === "buy" ? "买入" : "卖出",
          states[r.status],
          f.reasons.map(explain).join("、") || "—",
          f.requested,
          f.filled,
          f.unfilled,
          fmt(f.price),
          fmt(c.total_cost, 4),
          ...[c.commission, c.taxes_and_fees, c.slippage].map((v) =>
            fmt(number(v) * arm.multiplier, 4),
          ),
        ];
      }),
    ),
    raw("本页原始委托与基础费用", data.items),
  );
}
async function detail() {
  const d = await api("/" + report.id + "/decisions/" + $("#week").value);
  const labels = d.labels;
  const box = $("#detail");
  box.replaceChildren(
    node("h3", "决策截止（UTC） · " + d.cutoff),
    node(
      "p",
      "共同池 " +
        Object.keys(d.pool).length +
        " 只 · 排除 " +
        pct(d.excluded_fraction) +
        " · 到期 " +
        (labels.maturity || "尚未到期"),
    ),
    table(
      "四组到期评分",
      ["策略组", "分位差", "Spearman"],
      groups.map((g) => [
        names[g],
        pct(labels.groups[g]?.quintile_spread),
        fmt(labels.groups[g]?.spearman, 4),
      ]),
    ),
  );
  const ranks = groups.map(
    (g) => new Map(d.rankings[g].map(([s, v], i) => [s, i + 1 + " · " + v])),
  );
  box.append(
    node("h3", "共同池 · 精确百分位与排名（名次 · 得分）"),
    table(
      "共同池与排名",
      ["证券", "行业", "P", "F", "I", ...Object.values(names), "标签", "超额"],
      d.rankings.price_only.map(([s]) => {
        const f = d.factors[s];
        return [
          s,
          d.pool[s].sector,
          f.P,
          f.F,
          f.I,
          ...ranks.map((r) => r.get(s)),
          explain(labels.status[s]),
          pct(labels.excess[s]),
        ];
      }),
    ),
    table(
      "排除原因",
      ["排除证券", "原因"],
      Object.entries(d.exclusions).map(([s, k]) => [s, explain(k)]),
    ),
    node("h3", "本周证据"),
    node(
      "p",
      d.evidence.snapshot ? "冻结快照 " + d.evidence.snapshot : "独立合成生成器，无历史快照编号。",
    ),
    raw("批次、冻结快照与日历计划", d.evidence),
    raw("精确因子、排名与 40 日标签", d),
  );
}
async function weeks(page = 1) {
  const data = await api("/" + report.id + "/decisions?page_size=12&page=" + page);
  paging("#weekPage", data, weeks);
  $("#week").replaceChildren(...data.items.map((d) => new Option(d.day, d.day)));
  if (data.items.length) await detail();
  else $("#detail").textContent = "无周决策。";
}
async function changeCost() {
  series = (await api("/" + report.id + "/series?cost_multiplier=" + cost())).groups;
  const field = $("#day");
  field.min = days()[0].day;
  field.max = days().at(-1).day;
  if (!field.value) field.value = field.max;
  charts();
  await Promise.all([ledger(), orders()]);
}
async function selectExperiment() {
  series = null;
  $("#report").hidden = $("nav").hidden = true;
  report = await api("/" + $("#experiment").value);
  if (report.data_class !== $("#dataset").value) throw new Error("实验数据范围不符。");
  $("#day").value = $("#orderDay").value = $("#status").value = $("#reason").value = "";
  overview();
  await Promise.all([changeCost(), weeks()]);
  $("#report").hidden = $("nav").hidden = false;
  charts();
}
async function catalog(page = 1, chosen = null) {
  $("#report").hidden = $("nav").hidden = true;
  series = null;
  const value = $("#dataset").value;
  const demo = value === "synthetic";
  $("#scope").textContent = demo ? "仅合成验证，非真实历史业绩" : "授权实源 · 历史模拟";
  $("#generate").hidden = !demo;
  $("#experiment").replaceChildren();
  $("#empty").textContent = "";
  const data = await api("?data_class=" + value + "&page=" + page);
  $("#login").hidden = true;
  $("#exit").hidden = $("#workspace").hidden = false;
  paging("#catalogPage", data, catalog);
  if (!data.total) {
    $("#empty").textContent = demo
      ? "暂无合成实验。运行全窗合成可比较四组策略和两档成本。"
      : "通过准入的实源实验为 0。三地尚无可用于本轮实证的授权批次。缺少完整历史名册、退市结算、费用或逐日证据时禁止运行。";
    return;
  }
  for (const r of data.items)
    $("#experiment").add(
      new Option(
        "#" +
          r.id +
          " · " +
          r.market +
          " · " +
          (r.is_valid ? "有效" : "无效") +
          " · " +
          r.result_digest.slice(0, 8),
        r.id,
      ),
    );
  if (chosen) {
    if (!data.items.some((item) => item.id === chosen)) {
      $("#experiment").add(new Option("#" + chosen + " · 本次复算", chosen));
    }
    $("#experiment").value = chosen;
  }
  await selectExperiment();
}
async function generate(missing) {
  const r = await api("/demo?missing_liquidation=" + missing, "POST");
  await catalog(1, r.id);
}
$("#login").onsubmit = (e) => {
  e.preventDefault();
  auth = $("#login input").value.trim();
  $("#login").reset();
  request("正在验证管理员", async () => {
    await catalog();
    $("h1").focus();
  })();
};
$("#dataset").onchange = $("#retry").onclick = request("正在加载目录", () => catalog());
$("#experiment").onchange = request("正在读取实验", selectExperiment);
$("#demo").onclick = request("正在运行全窗合成回测", () => generate(false));
$("#invalid").onclick = request("正在模拟缺清算", () => generate(true));
$("#group").onchange = request("正在读取账本", () => Promise.all([ledger(), orders()]));
$("#reason").onchange =
  $("#status").onchange =
  $("#orderDay").onchange =
    request("正在筛选委托", () => orders());
$("#allDays").onclick = request("正在读取委托", () => {
  $("#orderDay").value = "";
  return orders();
});
$("#cost").onchange = request("正在切换成本", changeCost);
$("#day").onchange = request("正在读取交易日", ledger);
for (const [id, step] of [
  ["#prev", -1],
  ["#next", 1],
]) {
  $(id).onclick = request("正在切换交易日", () => {
    const rows = step === 1 ? days() : days().slice().reverse();
    const next = rows.find((r) => (step === 1 ? r.day > day() : r.day < day()));
    if (next) $("#day").value = next.day;
    return ledger();
  });
}
$("#week").onchange = request("正在读取决策证据", detail);
for (const link of document.querySelectorAll("nav a"))
  link.onclick = () => {
    for (const a of document.querySelectorAll("nav a")) a.removeAttribute("aria-current");
    link.setAttribute("aria-current", "location");
  };
window.addEventListener("pagehide", () => {
  pending?.abort();
  auth = "";
});
window.addEventListener("pageshow", (event) => {
  if (event.persisted) location.reload();
});
