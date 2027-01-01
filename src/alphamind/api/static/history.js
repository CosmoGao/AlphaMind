"use strict";
const login = $("#login"),
  pool = $("#pool"),
  fields = pool.elements,
  snapshots = $("#snapshots");
const results = $("#results"),
  notice = $("#notice"),
  demo = $("#demo");
const zones = { US: "America/New_York", HK: "Asia/Hong_Kong", CN_A: "Asia/Shanghai" };
const markets = { US: "美股", HK: "港股", CN_A: "A 股" };
const states = { active: "上市", suspended: "停牌", delisted: "退市" };
const sessions = { regular: "常规市", half: "半日市", closed: "休市" };
const metrics = {
  revenue: "营收",
  net_income: "净利润",
  operating_cash_flow: "经营现金流",
  liabilities: "负债",
  assets: "资产",
};
const reasons = {
  missing_session: "当日交易日历不可用",
  missing_calendar: "无可见日历批次",
  market_closed: "当日休市",
  missing_listing: "无可见上市记录",
  empty_universe: "当日股票池为空",
  missing_industry: "行业缺失",
  missing_action: "未见公司行动记录",
  missing_daily: "当日日线不可用",
  suspended: "停牌，无当日日线",
  missing_fact: "无可见财报",
  unverified_daily: "部分日线缺少同期日历或上市依据，已排除",
};
const pageSize = 25;
let auth = "",
  current = null,
  page = 0,
  busy = false;
function tell(message, bad = false) {
  notice.textContent = message;
  notice.className = bad ? "bad" : "";
}
async function api(path, body) {
  let response;
  try {
    response = await fetch("/api/v1/history/" + path, {
      method: body ? "POST" : "GET",
      cache: "no-store",
      redirect: "error",
      headers: {
        Authorization: "Bearer " + auth,
        ...(body ? { "Content-Type": "application/json" } : {}),
      },
      body: body ? JSON.stringify(body) : undefined,
    });
  } catch {
    throw new Error("无法连接应用，请检查网络后重试。");
  }
  if (response.status === 403) {
    if (login.hidden) location.reload();
    throw new Error("没有访问权限，请核对管理员令牌。");
  }
  if (response.status === 409) {
    const conflict = await response.json();
    throw Object.assign(new Error(conflict.detail), { code: conflict.code });
  }
  if (response.status === 422) throw new Error("请核对市场、日期或快照编号。");
  if (!response.ok) throw new Error("读取失败，请稍后重试。");
  return response.json();
}
function invalidate() {
  current = null;
  results.hidden = true;
  $("#scope").hidden = true;
  tell("");
}
function mode() {
  const frozen = location.hash === "#snapshots";
  return login.hidden && frozen;
}
function showForm() {
  invalidate();
  const read = mode();
  pool.hidden = read;
  snapshots.hidden = !read;
  for (const a of document.querySelectorAll("nav a")) {
    if (a.hash === (read ? "#snapshots" : "#pool")) a.setAttribute("aria-current", "page");
    else a.removeAttribute("aria-current");
  }
  $("#zone").textContent =
    zones[fields.market.value] +
    " · 仅显示截止时已公开且可用的版本。" +
    (fields.data_class.value === "synthetic" ? "" : "仅接口试通和待授权的资料不入库。");
  demo.hidden = !login.hidden || read || fields.data_class.value !== "synthetic";
}
window.onhashchange = () => {
  showForm();
  if (login.hidden) (mode() ? snapshots.elements.snapshot_id : fields.data_class).focus();
};
pool.oninput = showForm;
snapshots.oninput = invalidate;

async function run(message, action) {
  if (busy) return;
  busy = true;
  const read = mode();
  const controls = document.querySelectorAll(
    "#workspace fieldset, #login button, #freeze, #demo button",
  );
  for (const control of controls) control.disabled = true;
  for (const field of document.querySelectorAll("[aria-invalid]"))
    field.removeAttribute("aria-invalid");
  tell(message);
  try {
    const [data, feedback] = await action();
    if (!login.hidden) {
      $("#workspace").hidden = $("#exit").hidden = $("nav").hidden = false;
      login.hidden = true;
      login.reset();
      showForm();
      $("h1").focus();
    }
    if (read !== mode()) return;
    render(data);
    tell(feedback);
  } catch (error) {
    if (read !== mode()) return;
    if (!login.hidden) auth = "";
    tell(error.message + (current ? " 当前保留上次查询结果。" : ""), true);
    const field = !login.hidden
      ? login.elements.auth
      : read
        ? snapshots.elements.snapshot_id
        : fields.cutoff;
    if (
      !login.hidden ||
      error.code === "invalid_time" ||
      error.code === "invalid_cutoff" ||
      error.code === "unknown_snapshot"
    ) {
      field.setAttribute("aria-invalid", "true");
      field.setAttribute("aria-describedby", "notice");
      queueMicrotask(() => field.focus());
    }
  } finally {
    for (const control of controls) control.disabled = false;
    busy = false;
  }
}
function search() {
  const params = new URLSearchParams(new FormData(pool));
  return run("正在查询股票池…", async () => {
    const data = await api("as-of?" + params);
    return [
      data,
      data.items.length ? "查询完成。" : "暂无可见证券，请核对交易日、截止时间与导入批次。",
    ];
  });
}
login.onsubmit = (e) => {
  e.preventDefault();
  if (busy) return;
  auth = login.elements.auth.value;
  login.reset();
  search();
};
pool.onsubmit = (e) => {
  e.preventDefault();
  search();
};
snapshots.onsubmit = (e) => {
  e.preventDefault();
  const id = snapshots.elements.snapshot_id.valueAsNumber;
  run("正在回读冻结快照…", async () => [await api("snapshots/" + id), "已按冻结记录回读。"]);
};
for (const phase of ["initial", "later"]) {
  $("#" + phase).onclick = () => {
    const params = new URLSearchParams(new FormData(pool));
    run("正在导入合成批次…", async () => {
      const counts = await api("demo?phase=" + phase, {});
      return [
        await api("as-of?" + params),
        "合成演示新增 " + counts.inserted + " 条，跳过重复 " + counts.duplicates + " 条。",
      ];
    });
  };
}
$("#freeze").onclick = () => {
  const body = Object.fromEntries(new FormData(pool));
  body.expected_digest = current.snapshot_digest;
  run("正在冻结全市场快照…", async () => {
    const data = await api("freeze", body);
    snapshots.elements.snapshot_id.value = data.id;
    return [data, "已冻结全市场快照 #" + data.id + "。可在「冻结快照」按编号回读。"];
  });
};
function describe(row) {
  switch (row.kind) {
    case "listing":
      return [
        row.effective_date,
        row.ticker,
        states[row.state],
        row.exchange,
        "每手 " + row.lot_size + " 股",
        row.currency,
      ].join(" · ");
    case "industry":
      return [row.effective_date, row.industry ?? "已移出", row.taxonomy].join(" · ");
    case "calendar":
      return row.effective_date + " · " + sessions[row.session];
    case "daily":
      return (
        row.trade_date +
        " · 收盘 " +
        row.close +
        " " +
        row.currency +
        " · " +
        row.volume_text +
        " 股"
      );
    case "fact":
      return [
        metrics[row.metric_code],
        (row.period_start ? row.period_start + " 至 " : "") + row.period_end,
        row.value + " " + row.currency,
      ].join(" · ");
    case "action":
      return (
        row.effective_date +
        " · " +
        (row.action_type === "split"
          ? "拆股 · 每股换 " + row.ratio + " 股"
          : "分红 · 每股 " + row.amount + " " + row.currency)
      );
  }
}
function evidence(row) {
  const box = node("details");
  box.append(node("summary", describe(row) + " · 第 " + row.revision_no + " 版"));
  if (row.kind === "listing" && row.state === "delisted")
    box.append(
      node(
        "p",
        "最后交易 " +
          row.last_trade_date +
          " · 结算 " +
          (row.settlement_date ?? "—") +
          " · 后续证券 " +
          (row.successor_id ?? "—"),
      ),
    );
  if (row.kind === "industry" && row.valid_until)
    box.append(node("p", "失效日 " + row.valid_until));
  if (row.kind === "daily")
    box.append(
      node(
        "p",
        "开 " +
          row.open +
          " · 高 " +
          row.high +
          " · 低 " +
          row.low +
          " · 未复权 · " +
          (row.range_session === "full" ? "全时段" : "连续交易高低价"),
      ),
    );
  if (row.kind === "action")
    box.append(
      node(
        "p",
        "除权除息 " + row.ex_date + " · 登记 " + row.record_date + " · 到账 " + row.payment_date,
      ),
    );
  box.append(
    node(
      "p",
      "来源 " +
        row.source_key +
        " · " +
        row.layout +
        " · 原版号 " +
        row.source_version +
        " · 批次 #" +
        row.batch_id +
        " · 授权 " +
        row.grant_id,
    ),
    node(
      "p",
      "记录 #" +
        row.id +
        " · 证据 " +
        row.evidence_id +
        (row.supersedes_id ? " · 前版 #" + row.supersedes_id : "") +
        (row.source_symbol ? " · 来源标识 " + row.source_symbol : ""),
    ),
    node(
      "p",
      "公开 " + row.published_at + " · 可用 " + row.available_at + " · 采集 " + row.collected_at,
    ),
    node("p", "记录摘要 " + row.record_hash),
  );
  return box;
}
const dialog = $("dialog");
$("#close").onclick = () => dialog.close();
function openDetail(item) {
  $("#detail-title").textContent = item.ticker + " · " + $("#scope").textContent;
  const panel = $("#evidence");
  panel.replaceChildren(
    node(
      "p",
      "证券 " + item.security_id + " · 发行人 " + item.issuer_id + " · " + current.trade_date,
    ),
  );
  if (item.gaps.length) panel.append(node("p", item.gaps.map((k) => reasons[k]).join(" · ")));
  const absent = Object.entries(metrics)
    .filter(([code]) => !item.facts.some((f) => f.metric_code === code))
    .map(([, label]) => label);
  if (item.facts.length && absent.length)
    panel.append(node("p", "未见财报指标 · " + absent.join("、")));
  for (const [label, rows] of [
    ["上市状态与代码", item.listing_history],
    ["当期行业", item.industry ? [item.industry] : []],
    ["未复权日线", item.bars.toReversed()],
    ["财报", item.facts.toReversed()],
    ["公司行动", item.actions],
  ]) {
    panel.append(node("h3", label));
    if (!rows.length) panel.append(node("p", "—"));
    for (const row of rows) panel.append(evidence(row));
  }
  dialog.showModal();
  panel.scrollTop = 0;
}
function list() {
  const sector = $("#sector").value,
    term = $("#ticker").value.trim().toUpperCase();
  const filtered = current.items.filter(
    (i) => (!sector || i.industry?.industry === sector) && i.ticker.toUpperCase().includes(term),
  );
  const tbody = $("tbody");
  tbody.replaceChildren();
  $(".history").hidden = !filtered.length;
  $("#matches").textContent = filtered.length ? "" : "没有匹配的证券，请调整行业或股票代码。";
  const total = Math.ceil(filtered.length / pageSize);
  $("#pages").hidden = total <= 1;
  $("#prev").disabled = !page;
  $("#next").disabled = page + 1 >= total;
  $("#pages span").textContent = page + 1 + " / " + total;
  for (const i of filtered.slice(page * pageSize, (page + 1) * pageSize)) {
    const tr = node("tr"),
      cell = node("td"),
      detail = node("button", i.ticker);
    detail.onclick = () => openDetail(i);
    cell.append(detail);
    tr.append(
      cell,
      node("td", i.industry?.industry ?? "—"),
      node("td", states[i.listing.state]),
      node("td", i.bar?.close ?? "—"),
      node("td", i.bar?.volume_text ?? "—"),
      node("td", new Set(i.facts.map((f) => f.metric_code)).size || "—"),
      node("td", i.actions.length || "—"),
    );
    tbody.append(tr);
  }
}
$("#sector").onchange = $("#ticker").oninput = () => {
  page = 0;
  list();
};
$("#next").onclick = () => {
  page++;
  list();
};
$("#prev").onclick = () => {
  page--;
  list();
};
const labels = {
  daily: "日线",
  fact: "财报",
  calendar: "日历",
  listing: "证券状态",
  industry: "行业",
  action: "公司行动",
};

$("#diagnose").onclick = async () => {
  const target = current,
    message = $("#availability");
  const status = {
    visible: "有可见记录",
    missing_batch: "未导入",
    missing_date: "无对应日期",
    not_available: "截止时尚不可用",
  };
  const params = new URLSearchParams({
    data_class: target.data_class,
    market: target.market,
    trade_date: target.trade_date,
    cutoff: target.cutoff,
  });
  $("#diagnose").disabled = true;
  message.textContent = "正在核对当前库批次…";
  try {
    const inventory = await api("coverage?" + params);
    if (target === current)
      message.textContent =
        "当前库诊断（不进入快照） · " +
        Object.entries(inventory)
          .map(([kind, code]) => labels[kind] + " " + status[code])
          .join(" · ");
  } catch (error) {
    if (target === current) message.textContent = error.message;
  } finally {
    $("#diagnose").disabled = false;
  }
};
function render(data) {
  current = data;
  setupResearch(data);
  results.hidden = $("#scope").hidden = false;
  $("#scope").textContent =
    data.data_class === "synthetic" ? "合成演示 · 非真实覆盖" : "授权实源 · 限本地研究";
  $("#title").textContent =
    (data.id ? "快照 #" + data.id + " · " : "") +
    markets[data.market] +
    " · " +
    data.trade_date +
    " · " +
    (sessions[data.calendar?.session] ?? "日历缺失");
  $("#caption").textContent =
    "当地截止 " +
    data.local_cutoff +
    " · " +
    data.timezone +
    " · 未复权 " +
    data.currency +
    " · " +
    data.coverage.listed +
    " 只上市证券";
  $("#freeze").hidden = !!data.id || !data.items.length;
  const stats = $("#stats"),
    c = data.coverage;
  stats.replaceChildren();
  for (const [label, count, base] of [
    ["日线 / 非停牌", c.daily, c.active],
    ["行业 / 上市", c.industry, c.listed],
    ["财报 / 上市", c.fact, c.listed],
    ["公司行动 / 上市", c.action, c.listed],
  ]) {
    const group = node("div");
    group.append(node("dt", label), node("dd", base ? count + " / " + base : "—"));
    stats.append(group);
  }
  $("#gaps").textContent = data.gaps.map((k) => reasons[k]).join(" · ");
  const audit = $("#audit div");
  audit.replaceChildren(node("p", "摘要 " + data.snapshot_digest));
  $("#availability").textContent = "";
  $("#diagnose").hidden = !!data.id;
  for (const b of data.batches) {
    audit.append(
      node(
        "p",
        [
          "批次 #" + b.batch_id,
          labels[b.kind],
          b.source_key,
          b.layout,
          "已选 " + b.selected + " 条",
          "最晚可用时间 " + b.latest_available_at,
          "授权 " + b.grant_id,
        ].join(" · "),
      ),
    );
  }
  if (data.calendar) audit.append(evidence(data.calendar));
  for (const row of data.delisted) audit.append(evidence(row));
  $("#audit").open = false;
  $("#universe").hidden = !data.items.length;
  $("#sector").replaceChildren(new Option("全部行业", ""));
  for (const name of new Set(data.items.map((i) => i.industry?.industry).filter(Boolean)))
    $("#sector").append(new Option(name, name));
  $("#ticker").value = "";
  page = 0;
  list();
  if (!demo.hidden) demo.open = !data.items.length;
}
