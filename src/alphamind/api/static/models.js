"use strict";
const $ = (selector) => document.querySelector(selector);
const content = $("#content"),
  notice = $("#notice"),
  editor = $("#editor");
const form = $("#edit"),
  fields = form.elements,
  login = $("#login");
const types = { mock_local: "本地模拟", openai_http: "OpenAI 兼容 HTTP", cli_runner: "隔离 CLI" };
const tasks = {
  filing_extraction: "财报提取",
  industry_analysis: "行业分析",
  stock_analysis: "个股分析",
  post_mortem_review: "复盘",
};
const states = {
  healthy: "连接正常",
  succeeded: "成功",
  rate_limited: "已限额",
  timeout: "超时",
  unavailable: "不可用",
  error: "失败",
  cancelled: "已取消",
};
let adminValue = "",
  services = [],
  routes = {},
  historyRows = [],
  editing,
  revision = 0;

function node(tag, text = "", style = "") {
  const item = document.createElement(tag);
  item.className = style;
  item.textContent = text;
  return item;
}
function button(text, act, style) {
  const item = node("button", text, style);
  item.onclick = () => act(item);
  return item;
}
function tell(text, style = "") {
  notice.textContent = text;
  notice.className = style;
}
function themeLabel() {
  $("#theme").textContent = theme.dataset.theme === "dark" ? "浅色模式" : "深色模式";
}
themeLabel();
$("#theme").onclick = () => {
  theme.dataset.theme = theme.dataset.theme === "dark" ? "light" : "dark";
  localStorage.setItem("theme", theme.dataset.theme);
  themeLabel();
};
$("#exit").onclick = () => location.reload();

async function api(path, method = "GET", body, requestId) {
  const headers = { Authorization: "Bearer " + adminValue };
  if (body) headers["Content-Type"] = "application/json";
  if (requestId) headers["X-Request-ID"] = requestId;
  let response;
  try {
    response = await fetch("/api/v1/models/" + path, {
      method,
      headers,
      body: JSON.stringify(body),
      redirect: "error",
      cache: "no-store",
    });
  } catch {
    throw new Error("无法连接应用，请检查网络后重试。");
  }
  if (response.status === 403) {
    if (login.hidden) location.reload();
    throw new Error("没有管理权限，请核对令牌及管理入口配置。");
  }
  if (response.status === 422) throw new Error("请检查名称、标识、地址和模型 ID 的格式。");
  if (response.status === 409)
    throw new Error("请求冲突，请检查重复提交、配置版本、默认服务及密钥设置。");
  if (!response.ok) throw new Error("服务暂不可用，请稍后重试。");
  return response.json();
}

async function refresh(message = "", style = "good") {
  const current = ++revision;
  tell(login.hidden ? "正在刷新配置和调用记录…" : "正在读取模型服务…");
  try {
    const data = await Promise.all(["runtimes", "routes", "logs"].map((path) => api(path)));
    if (revision !== current) return;
    [services, routes, historyRows] = data;
    const first = !login.hidden;
    const previous = document.activeElement;
    const index = [...document.querySelectorAll("main button")].indexOf(previous);
    login.hidden = true;
    $("nav").hidden = $("#exit").hidden = false;
    draw();
    tell(message, style);
    if (first) $("h1").focus();
    else if (index >= 0)
      (document.querySelectorAll("main button")[index] || $("h1")).focus({ preventScroll: true });
  } catch (error) {
    if (!login.hidden) adminValue = "";
    tell(message + " " + error.message + (login.hidden ? " 当前仍显示上次读取的内容。" : ""), "bad");
  }
}
login.onsubmit = async (event) => {
  event.preventDefault();
  adminValue = login.elements.auth.value;
  login.reset();
  $("#login button").disabled = true;
  await refresh();
  $("#login button").disabled = false;
};
function badge(value) {
  return node(
    "span",
    states[value] || "未测试",
    "badge " + (!value ? "" : ["healthy", "succeeded"].includes(value) ? "good" : "bad"),
  );
}
function panel(title, labels, info, actions) {
  const item = node("article", "", "panel");
  const line = node("div", "", "line"),
    heading = node("div", "", "buttons"),
    buttons = node("div", "", "buttons");
  heading.append(node("h2", title), ...labels);
  buttons.append(...actions);
  line.append(heading, buttons);
  const detail = node("div", "", "service");
  for (const [k, v] of info) {
    const p = node("p", k);
    p.append(node("b", v || "—"));
    detail.append(p);
  }
  item.append(line, detail);
  content.append(item);
  return item;
}
function serviceCards() {
  $("#actions").append(button("新增服务", () => edit(null), "primary"));
  if (!services.length) {
    content.append(
      node("p", "尚未配置服务。新增本地模拟服务并设为默认，即可离线验证任务路由。", "panel"),
    );
    return;
  }
  for (const s of services) {
    const labels = [s.is_enabled ? badge(s.last_health_status) : node("span", "已停用", "badge")];
    if (s.is_global_default) labels.unshift(node("span", "全局默认", "badge default"));
    const probe = button("测试连接", (btn) => testService(s, btn));
    probe.disabled = !s.is_enabled;
    const card = panel(
      s.display_name,
      labels,
      [
        ["接入方式", types[s.runtime_type] + (s.cli_engine ? " · " + s.cli_engine : "")],
        ["轻量模型", s.light_model_id],
        ["推理模型", s.reasoning_model_id],
        ["服务标识", s.runtime_key + " · v" + s.config_version],
        ["模型目录", s.catalog.length ? s.catalog.length + " 个模型" : "可手填 ID"],
        ["上次测试", s.last_health_checked_at && new Date(s.last_health_checked_at).toLocaleString()],
      ],
      [probe, button("编辑", () => edit(s))],
    );
    if (s.runtime_type === "openai_http" && !s.http_allowed)
      card.append(node("p", "地址未获出站许可，HTTP 请求已关闭。", "bad"));
  }
}
function job(s, id, label) {
  const progress = node("div", label + " · " + (s?.display_name || "未配置"), "line");
  const stop = button("取消调用", async () => {
    try {
      const reply = await api("cancel/" + id, "POST");
      tell(reply.cancelled ? "已请求取消调用。" : "未找到执行中的调用。");
    } catch (error) {
      tell(error.message, "bad");
    }
  });
  if (s?.runtime_type === "cli_runner") {
    progress.append(stop);
    $("#jobs").append(progress);
  }
  return progress;
}
async function testService(s, btn) {
  const id = crypto.randomUUID();
  const progress = job(s, id, "正在测试连接");
  btn.disabled = true;
  btn.textContent = "正在测试…";
  try {
    const result = await api("runtimes/" + s.runtime_key + "/probe", "POST", undefined, id);
    await refresh(
      s.display_name +
        (result.connected
          ? " 连接正常，目录有 " + result.models.length + " 个模型，可在编辑时选择或手填。"
          : " 测试连接失败 · " + states[result.error_code]),
      result.connected ? "good" : "bad",
    );
  } catch (error) {
    tell(error.message, "bad");
  } finally {
    btn.disabled = false;
    btn.textContent = "测试连接";
    progress.remove();
  }
}
function service(key) {
  return services.find((s) => (key ? s.runtime_key === key : s.is_global_default));
}
function taskCards() {
  content.append(node("p", "指定模型优先于档位。验证调用会向选定服务发送合成文本，并留下调用记录。"));
  for (const [task, title] of Object.entries(tasks)) {
    const route = routes[task] || {
      model_tier: task === "filing_extraction" ? "light" : "reasoning",
      config_version: 0,
    };
    const s = service(route.runtime_key);
    const light = route.model_tier === "light";
    const run = button("验证调用", (btn) => invoke(task, btn, s));
    run.disabled = !s;
    const labels = [node("span", route.runtime_key ? "独立配置" : "继承默认", "badge")];
    if (!s?.is_enabled) labels.push(node("span", s ? "已停用" : "未配置", "badge bad"));
    panel(
      title,
      labels,
      [
        ["模型服务", s?.display_name],
        ["模型 ID", route.model_id_override || (light ? s?.light_model_id : s?.reasoning_model_id)],
        [
          "选择方式",
          (route.model_id_override ? "指定模型" : light ? "轻量" : "推理") +
            " · v" +
            route.config_version,
        ],
      ],
      [run, button("配置", () => edit(route, task))],
    );
  }
}
async function invoke(task, btn, s, retry) {
  const id = crypto.randomUUID();
  const original = btn.textContent;
  btn.disabled = true;
  btn.textContent = "正在调用…";
  const progress = job(s, id, tasks[task]);
  try {
    const path = retry ? "retry/" + task + "/" + retry : "invoke/" + task;
    const r = await api(path, "POST", {}, id);
    const ok = r.status === "succeeded";
    await refresh(
      tasks[task] +
        " · " +
        r.runtime_key +
        " / " +
        r.model_id +
        " · " +
        states[r.status] +
        (ok ? "，已记录 #" + r.invocation_id : "，未生成信号。"),
      ok ? "good" : "bad",
    );
  } catch (error) {
    tell(error.message, "bad");
  } finally {
    btn.disabled = false;
    btn.textContent = original;
    progress.remove();
  }
}
function logTable() {
  if (!historyRows.length) {
    content.append(node("p", "暂无调用记录。可在任务路由中验证调用。", "panel"));
    return;
  }
  content.append(node("p", "最近 100 次调用。重试采用当前配置，保留原任务与快照。"));
  const wrapper = node("div", "", "panel history"),
    table = node("table"),
    head = table.createTHead().insertRow();
  wrapper.tabIndex = 0;
  wrapper.setAttribute("role", "region");
  wrapper.setAttribute("aria-label", "调用记录，可横向滚动");
  for (const title of [
    "编号 / 时间",
    "任务",
    "服务 / 版本",
    "模型 / 路由版本",
    "结果",
    "重试来源",
    "耗时",
    "操作",
  ])
    head.append(node("th", title));
  const rows = table.createTBody();
  for (const r of historyRows) {
    const row = rows.insertRow();
    for (const value of [
      "#" + r.id + " · " + new Date(r.created_at).toLocaleString(),
      tasks[r.task_type],
      r.runtime_key_snapshot + " · v" + r.runtime_config_version,
      r.resolved_model_id + " · v" + r.route_config_version,
    ])
      row.insertCell().textContent = value;
    row.insertCell().append(badge(r.error_code || r.status));
    row.insertCell().textContent = r.retry_of_invocation_id ? "#" + r.retry_of_invocation_id : "—";
    row.insertCell().textContent = r.latency_ms + " ms";
    const action = row.insertCell();
    if (
      ["rate_limited", "timeout", "unavailable"].includes(r.status) &&
      r.request_id &&
      !r.requires_evidence &&
      !historyRows.some((x) => x.retry_of_invocation_id === r.id)
    ) {
      action.append(
        button("重试", (btn) =>
          invoke(r.task_type, btn, service(routes[r.task_type]?.runtime_key), r.id),
        ),
      );
    } else action.textContent = "—";
  }
  wrapper.append(table);
  content.append(wrapper);
}

function draw() {
  if (!login.hidden) return;
  const nav = [...document.querySelectorAll("nav a")];
  const active = nav.find((item) => item.hash === location.hash) || nav[0];
  for (const a of nav) a.removeAttribute("aria-current");
  active.setAttribute("aria-current", "page");
  $("h1").textContent = active.textContent;
  $("#actions").replaceChildren(button("刷新", () => refresh()));
  content.replaceChildren();
  ({ "#routes": taskCards, "#history": logTable, "#services": serviceCards })[active.hash]();
}
window.onhashchange = () => {
  draw();
  tell("");
  $("main").scrollTop = 0;
  $("h1").focus();
};
function show(id, visible) {
  $(id).hidden = $(id).disabled = !visible;
}
function transport() {
  show("#http", fields.runtime_type.value === "openai_http");
  show("#cli", fields.runtime_type.value === "cli_runner");
}
function directory(s) {
  const names = s?.catalog || [];
  $("#catalog").replaceChildren(...names.map((name) => new Option(name, name)));
  $("#models").textContent = names.length
    ? "可选模型 · " + names.join("、")
    : "暂无模型目录，可手填 ID。保存服务后测试连接可更新目录。";
}
fields.service.onchange = () => directory(service(fields.service.value));
fields.runtime_type.onchange = transport;
fields.clear_key.onchange = () => {
  fields.api_key.disabled = fields.clear_key.checked;
};
function edit(value, task) {
  editing = { value, task };
  form.reset();
  $("#problem").textContent = "";
  form.querySelectorAll("[aria-invalid]").forEach((el) => el.removeAttribute("aria-invalid"));
  show("#runtime", !task);
  show("#task", !!task);
  $("#dialog-title").textContent = task ? "配置" + tasks[task] : value ? "编辑服务" : "新增服务";
  if (task) {
    fields.service.replaceChildren(
      new Option("使用全局默认", ""),
      ...services.map((s) => new Option(s.display_name + " · " + s.runtime_key, s.runtime_key)),
    );
    fields.service.value = value.runtime_key || "";
    fields.model_tier.value = value.model_tier;
    fields.model_id_override.value = value.model_id_override || "";
    directory(service(value.runtime_key));
  } else {
    for (const key of [
      "runtime_key",
      "display_name",
      "base_url",
      "light_model_id",
      "reasoning_model_id",
    ])
      fields[key].value = value?.[key] || "";
    fields.runtime_key.readOnly = !!value;
    fields.runtime_type.value = value?.runtime_type || "mock_local";
    fields.runtime_type.disabled = !!value;
    fields.cli_engine.value = value?.cli_engine || "fixture";
    fields.is_enabled.checked = value?.is_enabled ?? true;
    fields.is_global_default.checked = value?.is_global_default ?? !services.length;
    fields.api_key.disabled = false;
    $("#key-state").textContent = value?.credential_configured
      ? "已设置，留空保持不变。"
      : "未设置，密钥加密保存且不回显。";
    transport();
    directory(value);
  }
  editor.showModal();
  $(".fields").scrollTop = 0;
}
$("#dismiss").onclick = () => editor.close();
editor.onclose = () => {
  form.reset();
};
editor.oncancel = (event) => {
  if ($("#dismiss").disabled) event.preventDefault();
};
for (const input of [fields.light_model_id, fields.reasoning_model_id, fields.model_id_override]) {
  input.pattern = "[a-zA-Z0-9][a-zA-Z0-9_:\\/.\\-]*";
}
form.oninput = (e) => {
  if (e.target.hasAttribute("aria-invalid")) {
    e.target.removeAttribute("aria-invalid");
    $("#problem").textContent = "";
  }
};
form.onsubmit = async (event) => {
  event.preventDefault();
  if (!form.checkValidity()) {
    const first = form.querySelector("input:invalid, select:invalid");
    const label = first.labels[0].firstChild.textContent.trim();
    $("#problem").textContent = first.validity.valueMissing
      ? "请填写" + label
      : "请检查" + label + "的格式";
    first.setAttribute("aria-invalid", "true");
    first.setAttribute("aria-errormessage", "problem");
    first.focus();
    first.scrollIntoView({ block: "nearest" });
    return;
  }
  const { task, value } = editing;
  const data = new FormData(form);
  const body = task
    ? {
        runtime_key: data.get("service") || null,
        model_tier: data.get("model_tier"),
        model_id_override: data.get("model_id_override") || null,
      }
    : {
        runtime_key: data.get("runtime_key"),
        display_name: data.get("display_name"),
        runtime_type: fields.runtime_type.value,
        is_enabled: data.has("is_enabled"),
        is_global_default: data.has("is_global_default"),
        light_model_id: data.get("light_model_id"),
        reasoning_model_id: data.get("reasoning_model_id"),
        base_url: data.get("base_url"),
        api_key: data.get("api_key") || null,
        clear_key: data.has("clear_key"),
        cli_engine: data.get("cli_engine"),
      };
  body.expected_version = value?.config_version || 0;
  const save = $("#edit .primary");
  save.disabled = true;
  $("#dismiss").disabled = true;
  save.textContent = "正在保存…";
  try {
    await api(task ? "routes/" + task : "runtimes", "PUT", body);
    editor.close();
    await refresh("已保存" + (task ? tasks[task] + "路由" : body.display_name) + "，下次调用生效。");
  } catch (error) {
    $("#problem").textContent = error.message;
  } finally {
    $("#dismiss").disabled = false;
    save.disabled = false;
    save.textContent = "保存";
  }
};
