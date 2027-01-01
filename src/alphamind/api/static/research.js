"use strict";
// 研究卡沿用当前页的管理员会话和证据详情组件。切换快照即丢弃在途响应。
const setupResearch = (() => {
  const panel = $("#research"),
    security = $("#security"),
    version = $("#version"),
    compare = $("#compare"),
    generate = $("#generate"),
    status = $("#card-notice"),
    report = $("#report"),
    analysis = $("#analysis");
  const categories = { industry: "行业", fundamentals: "基本面", stock: "个股" };
  const failures = {
    unconfigured: "未配置可用路由",
    rate_limited: "服务限额",
    timeout: "调用超时",
    cancelled: "调用已取消",
    unavailable: "服务停用或不可用",
    error: "调用失败或返回为空",
    unsupported_output: "输出不符合证据范围，已丢弃",
  };
  let request = 0,
    active = "industry",
    selected = null,
    reference = null;

  function announce(message, bad = false) {
    status.textContent = message;
    status.className = bad ? "bad" : "";
  }

  function lock(disabled) {
    for (const control of panel.querySelectorAll("fieldset, button")) control.disabled = disabled;
  }

  async function load(message, action) {
    const id = ++request,
      snapshot = current;
    const previousFocus = document.activeElement;
    lock(true);
    announce(message);
    try {
      const result = await action();
      if (request !== id || snapshot !== current) return;
      result();
    } catch (error) {
      if (request !== id || snapshot !== current) return;
      announce(error.message + " 请重新选择证券以刷新版本。", true);
      status.focus();
    } finally {
      if (request === id) {
        lock(false);
        generate.disabled = !security.value;
        if (
          snapshot === current &&
          document.activeElement === document.body &&
          panel.contains(previousFocus)
        )
          previousFocus.focus({ preventScroll: true });
      }
    }
  }

  function context(card, caption) {
    const block = node("div", "", "card-context"),
      audit = node("details");
    block.append(
      node("strong", caption + " · " + card.ticker + " · 第 " + card.version + " 版"),
      node("p", markets[card.market] + " · " + card.trade_date + " · 快照 #" + card.snapshot_id),
      node("p", "当地截止 " + card.local_cutoff + " · " + card.timezone),
    );
    audit.append(
      node("summary", "版本与数据缺口"),
      node("p", "证券 " + card.security_id + " · 发行人 " + card.issuer_id),
      node(
        "p",
        "研究卡 #" +
          card.id +
          " · " +
          card.research_version +
          " · 上一版 " +
          (card.supersedes_id ? "#" + card.supersedes_id : "无"),
      ),
      node("p", "生成 " + card.created_at),
      node("p", "快照摘要 " + card.snapshot_digest),
      node("p", "数值摘要 " + card.result_digest),
    );
    for (const [title, gaps] of [
      ["证券", card.gaps],
      ["市场", card.snapshot_gaps],
    ])
      audit.append(
        node("p", title + "缺口 · " + (gaps.map((k) => reasons[k] || k).join("、") || "未标记")),
      );
    block.append(audit);
    return block;
  }

  function detail(card, metric, caption) {
    const box = node("div", "", "measurement");
    if (caption) box.append(node("small", caption + " · 第 " + card.version + " 版"));
    if (!metric) {
      box.append(node("p", "此版本没有该指标"));
      return box;
    }
    box.append(node("b", metric.value === null ? "—" : (metric.value + " " + metric.unit).trim()));
    if (metric.gap) box.append(node("p", metric.gap));
    const proof = node("details");
    proof.append(
      node("summary", "口径与证据 · " + metric.record_ids.length),
      node("p", metric.formula),
    );
    // 避免同时为整个行业的所有指标构造重复的证据节点。
    proof.ontoggle = () => {
      if (!proof.open || proof.dataset.ready) return;
      proof.dataset.ready = "1";
      for (const id of metric.record_ids) {
        const row = card.evidence[id];
        const record = evidence(row);
        const subject = row.security_id || row.issuer_id;
        if (subject) record.querySelector("summary").prepend(subject + " · ");
        proof.append(record);
      }
    };
    box.append(proof);
    return box;
  }

  function notes(card, isReference) {
    const section = card.sections[active],
      box = node("div", "", "interpretation"),
      history = card.explanations.filter((n) => n.section === active),
      last = history.at(-1);
    if (reference)
      box.append(node("strong", (isReference ? "对照" : "回读") + " · 第 " + card.version + " 版"));
    for (const [label, key] of [
      ["复权依据", "basis"],
      ["推断", "inference"],
      ["反证", "counter"],
      ["失效条件", "invalid_if"],
    ]) {
      if (section[key]) box.append(node("h4", label), node("p", section[key]));
    }
    box.append(node("h4", "模型选读"));
    if (card.data_class !== "synthetic") {
      box.append(node("p", "授权实源限本地研究，不外发。"));
      return box;
    }
    if (!last) box.append(node("p", "未调用。数值由程序独立计算。"));
    for (const note of history) {
      const audit = node("details");
      const route = note.route;
      const outcome = note.explanation || "解释缺失 · " + failures[note.status];
      box.append(node("p", outcome));
      audit.append(
        node(
          "summary",
          "第 " + note.attempt + " 次 · " + (route ? "调用 #" + note.invocation_id : "未发出调用"),
        ),
        node("p", note.generated_at),
      );
      if (route) {
        audit.append(
          node("p", route.task + " · " + route.runtime + " / " + route.model),
          node(
            "p",
            "服务版本 " +
              route.runtime_version +
              " · 路由版本 " +
              route.route_version +
              (route.retry_of ? " · 重试自 #" + route.retry_of : ""),
          ),
          node("p", "输入摘要 " + route.input_digest),
        );
      }
      if (note.metric_code) {
        const metric = section.metrics.find((m) => m.code === note.metric_code);
        audit.append(
          node("p", "依据 · " + metric.label + " · 记录 #" + metric.record_ids.join("、#")),
        );
      }
      box.append(audit);
    }
    if (!isReference && (!last || last.retryable)) {
      const button = node("button", last ? "重试解释" : "生成解释");
      button.id = "explain";
      button.onclick = () => {
        load("正在请求模型选读，数值已保存…", async () => {
          const data = await api("research/" + card.id + "/explain/" + active, {
            previous_attempt: last?.attempt || 0,
          });
          return () => {
            selected = data;
            renderSection();
            const note = data.explanations.filter((n) => n.section === active).at(-1);
            announce(note.explanation ? "已追加模型选读。" : "解释缺失，数值和证据已保留。");
            $("#analysis .interpretation h4:last-of-type").focus();
          };
        });
      };
      box.append(node("p", "将合成指标发给当前任务的模型，仅允许从证据中选读。"), button);
    }
    box.querySelector("h4:last-of-type").tabIndex = -1;
    return box;
  }

  function renderSection() {
    for (const button of $("#sections").children)
      button.setAttribute("aria-pressed", String(button.dataset.section === active));
    analysis.replaceChildren(node("h3", categories[active] + " · 事实与计算"));
    const comparisons = reference?.sections[active].metrics;
    for (const metric of selected.sections[active].metrics) {
      const row = node("div", "", "metric");
      const other = comparisons?.find((m) => m.code === metric.code);
      const label = node("strong", metric.label);
      if (
        other &&
        (metric.value !== other.value ||
          metric.unit !== other.unit ||
          metric.gap !== other.gap ||
          metric.formula !== other.formula ||
          metric.record_ids.join() !== other.record_ids.join())
      ) {
        label.append(node("span", "有变化", "badge default"));
      }
      row.append(label, detail(selected, metric, reference ? "回读" : ""));
      if (reference) row.append(detail(reference, other, "对照"));
      analysis.append(row);
    }
    const reasoning = node("div", "", "reasoning");
    reasoning.append(notes(selected, false));
    if (reference) reasoning.append(notes(reference, true));
    analysis.append(reasoning);
  }

  function show(card, other = null) {
    selected = card;
    reference = other;
    report.hidden = !card;
    if (!card) return;
    $("#contexts").replaceChildren(context(card, "回读"));
    if (other) $("#contexts").append(context(other, "对照"));
    for (const option of compare.options) option.disabled = option.value === version.value;
    renderSection();
  }

  for (const button of $("#sections").children) {
    button.onclick = () => {
      active = button.dataset.section;
      renderSection();
    };
  }
  function option(card) {
    return new Option(
      "第 " + card.version + " 版 · " + card.trade_date + " · 快照 #" + card.snapshot_id,
      card.id,
    );
  }

  function populate(rows, card) {
    $("#versions").hidden = !rows.length;
    version.replaceChildren(new Option("选择版本", ""), ...rows.map(option));
    compare.replaceChildren(new Option("不对照", ""), ...rows.map(option));
    version.value = card?.id || "";
    compare.disabled = !card;
    show(card);
  }
  security.onchange = () => {
    populate([], null);
    generate.disabled = !security.value;
    if (!security.value) return announce("选择证券，查看历史版本或生成新卡。");
    const subject = { snapshot_id: current.id, security_id: security.value };
    load("正在读取研究版本…", async () => {
      const rows = await api("research?" + new URLSearchParams(subject));
      const match = rows.find((r) => r.snapshot_id === subject.snapshot_id);
      const card = match && (await api("research/" + match.id));
      return () => {
        populate(rows, card);
        announce(
          card
            ? "已回读本快照最新版本。"
            : rows.length
              ? "本快照还没有研究卡。可回读同一证券的其他快照版本。"
              : "暂无研究卡。生成后可展开指标核对来源。",
        );
      };
    });
  };
  generate.onclick = () => {
    const subject = { snapshot_id: current.id, security_id: security.value };
    load("正在生成行业、基本面与个股研究卡…", async () => {
      const card = await api("research", subject);
      return () => {
        version.add(option(card), 1);
        compare.add(option(card), 1);
        $("#versions").hidden = compare.disabled = false;
        version.value = String(card.id);
        compare.value = "";
        show(card);
        announce("已保存第 " + card.version + " 版。重做会追加新版本。");
        status.focus();
      };
    });
  };
  version.onchange = compare.onchange = () => {
    const id = version.value;
    if (!id || compare.value === id) compare.value = "";
    compare.disabled = !id;
    show(null);
    if (!id) return announce("请选择回读版本。");
    load("正在回读研究卡…", async () => {
      const [card, other] = await Promise.all([
        api("research/" + id),
        compare.value && api("research/" + compare.value),
      ]);
      return () => {
        show(card, other || null);
        announce(other ? "已并列展示两版。数值、口径或证据不同时会标记变化。" : "已回读所选版本。");
      };
    });
  };

  return (data) => {
    ++request;
    panel.hidden = !data.id;
    $("#card-hint").hidden = !!data.id || !data.items.length;
    if (!data.id) return;
    lock(false);
    $("#card-source").textContent =
      "快照 #" + data.id + " · " + (data.data_class === "synthetic" ? "合成演示" : "授权实源");
    security.replaceChildren(
      new Option("选择证券", ""),
      ...data.items.map(
        (i) => new Option(i.ticker + " · " + (i.industry?.industry || "行业缺失"), i.security_id),
      ),
    );
    active = "industry";
    security.onchange();
  };
})();
