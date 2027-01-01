// 限隔离 Compose 空回测库和合成数据，截图只采集登录后的结果。
const { chromium } = require("playwright-core");
const assert = require("node:assert/strict");
const path = require("node:path");
const host = process.argv[2];
assert.match(host, /^127\.0\.0\.1:\d+$/);
const root = "http://" + host;
const output = process.env.ALPHAMIND_SCREENSHOTS;

async function checkOrderRetry(page, key, ready, select) {
  const snapshot = () => page.locator("#holdings, #arm, #orderPage, #fills").allInnerTexts();
  const firstFill = () =>
    page
      .locator("#fills tbody tr")
      .first()
      .evaluate(({ cells }) => [0, 1, 6, 9, 10, 11, 12].map((i) => cells[i].textContent));
  const initial = await snapshot();
  assert.match(await page.innerText("#arm"), /纯价格 · 1x/);
  assert.deepEqual(await firstFill(), [
    "S09",
    "2024-12-30",
    "1065",
    "42.8641",
    "11.5148",
    "5.2249",
    "26.1245",
  ]);

  // 让真实的 2x 委托完成下载和解析，再暂停交付。此时取消网络请求也无法撤回结果。
  await page.evaluate(() => {
    const parse = Response.prototype.json;
    const resume = Promise.withResolvers();
    window.resumeOrders = resume.resolve;
    Response.prototype.json = async function () {
      const data = await parse.call(this);
      if (
        this.url.includes("/orders?") &&
        new URL(this.url).searchParams.get("cost_multiplier") === "2"
      ) {
        Response.prototype.json = parse;
        window.ordersPaused = true;
        await resume.promise;
      }
      return data;
    };
  });
  await page.route(
    "**/holdings?*cost_multiplier=2*",
    async (route) => {
      await page.waitForFunction(() => window.ordersPaused);
      await route.abort();
    },
    { times: 1 },
  );
  await page.selectOption("#cost", "2");
  await page.locator("#retry").waitFor();
  await key("#retry");
  await ready();
  assert.match(await page.innerText("#arm"), /纯价格 · 2x/);
  assert.deepEqual(await firstFill(), [
    "S09",
    "2024-12-30",
    "1034",
    "83.2329",
    "22.3592",
    "10.1456",
    "50.7280",
  ]);
  await select("#cost", "1");
  assert.deepEqual(await snapshot(), initial);
  await key("#orderPage button:last-child");
  await ready();
  assert.match(await page.innerText("#orderPage"), /2 \/ /);
  const second = await snapshot();
  await page.evaluate(() => {
    window.resumeOrders();
    delete window.resumeOrders;
    delete window.ordersPaused;
  });
  assert.deepEqual(await snapshot(), second, "迟到的 2x 委托不能改写 1x 当前页和费用");
  await key("#orderPage button:first-child");
  await ready();
  assert.deepEqual(await snapshot(), initial);
  console.log("持仓中断、重试、切回 1x 并翻页后，迟到的 2x 委托已丢弃");
}

async function check(browser, width, height, colorScheme) {
  const page = await browser.newPage({ viewport: { width, height }, colorScheme, locale: "zh-CN" });
  const errors = [];
  page.on("pageerror", (err) => errors.push(err.message));
  page.on("console", (m) => {
    if (m.type() === "error" && !m.text().includes("Failed to load resource"))
      errors.push(m.text());
  });
  page.setDefaultTimeout(10000);
  const el = (s) => page.locator(s);
  const key = async (s) => {
    await el(s).focus();
    assert(await el(s).evaluate((e) => e === document.activeElement), s);
    await page.keyboard.press("Enter");
  };
  const ready = async () =>
    page.waitForFunction(
      () => !document.querySelector("#cost").disabled && !document.querySelector("#report").hidden,
      null,
      { timeout: 150000 },
    );
  const select = async (s, v) => {
    await el(s).selectOption(v);
    await ready();
  };
  async function screen(name, s) {
    await el(s).evaluate((e) => e.scrollIntoView({ block: "start" }));
    const overflow = await page.evaluate(() =>
      [
        document.body,
        document.documentElement,
        ...document.querySelectorAll("main,.wrap,.panel,#report"),
      ]
        .filter((e) => e.scrollWidth > e.clientWidth + 1)
        .map((e) => e.id || e.tagName),
    );
    assert.deepEqual(overflow, [], name + " 页面横向溢出 " + overflow.join());
    assert.doesNotMatch(await el("main").innerText(), /NaN|Infinity|undefined/);
    if (output)
      await page.screenshot({
        path: path.join(
          output,
          "backtest-" + name + "-" + page.viewportSize().width + "-" + colorScheme + ".png",
        ),
      });
  }
  await page.goto(root + "/admin/");
  await key('a[href="./backtest.html"]');
  await el("#login").waitFor();
  await key('header a[href="./history.html"]');
  await el("#pool").waitFor({ state: "attached" });
  await key('a[href="./backtest.html"]');
  await el("#login").waitFor();
  assert.equal(await el("html").getAttribute("data-theme"), colorScheme);
  await el("[name=auth]").fill("invalid");
  await key("#login button");
  await page.getByText("管理员令牌无效", { exact: false }).waitFor();
  await el("[name=auth]").fill(process.env.ALPHAMIND_ADMIN_TOKEN);
  await key("#login button");
  await el("#workspace").waitFor();
  if (width === 1366) {
    await page.getByText("暂无合成实验", { exact: false }).waitFor();
    await page.route("**/backtest/demo?*", (route) => route.abort(), { times: 1 });
    await key("#demo");
    await page.getByText("无法连接应用", { exact: false }).waitFor();
    await key("#demo");
    await page.getByText("正在运行全窗", { exact: false }).waitFor();
    assert(await el("#demo").isDisabled());
  } else {
    await ready();
    await select("#experiment", "1");
  }
  await ready();
  assert.match(await el("#scope").innerText(), /仅合成验证，非真实历史业绩/);
  assert.equal(await el("#metrics tbody tr").count(), 8);
  assert.equal(await el("#plots svg").count(), 2);
  assert.equal(await el("#plots polyline").count(), 8);
  assert.equal(await el("#daily tbody tr").count(), 4);
  assert.equal(await el("#warning").isHidden(), true);
  assert(
    await page.evaluate(() =>
      [...document.querySelectorAll("nav a")].every((a) => a.scrollWidth <= a.clientWidth + 1),
    ),
    "导航文字不能重叠",
  );
  await screen("overview", "#directory");
  await screen("metrics", "#compare");
  if (width === 1366) await checkOrderRetry(page, key, ready, select);
  const previous = await el("#plots polyline").first().getAttribute("points");
  await select("#cost", "2");
  assert.notEqual(previous, await el("#plots polyline").first().getAttribute("points"));
  assert.equal(await el("#totals tbody tr").count(), 8);
  assert.equal(await el("#atDay tbody tr").count(), 4);
  await select("#group", "combined");
  const before = await el("#day").inputValue();
  await key("#prev");
  await ready();
  assert.notEqual(before, await el("#day").inputValue());
  assert.match(await el("#holdings").innerText(), /三者合并 · 2x/);
  await screen("holdings", "#book");
  await key("#orderPage button:last-child");
  await ready();
  assert.match(await el("#orderPage").innerText(), /2 \/ /);
  await select("#status", "rejected");
  assert.match(await el("#fills").innerText(), /拒单/);
  await select("#reason", "risk_limit");
  assert.match(await el("#fills").innerText(), /风控限额/);
  await key("#weekPage button:last-child");
  await ready();
  assert.match(await el("#weekPage").innerText(), /2 \/ /);
  await select("#week", { index: 1 });
  await key("#detail details:first-of-type summary");
  await el("#detail pre").first().waitFor();
  assert.match(await el("#detail").innerText(), /synthetic:generator-v1/);
  assert.match(await el("#detail").innerText(), /Spearman/);
  await screen("decisions", "#decisions");
  await key("#manifest summary");
  await el("#manifest pre").waitFor();
  assert.match(await el("#manifest").innerText(), /mean_turnover/);
  await key("#theme");
  assert.notEqual(await el("html").getAttribute("data-theme"), colorScheme);
  for (const [w, h] of [
    [320, 180],
    [360, 225],
  ]) {
    await page.setViewportSize({ width: w, height: h });
    await screen("zoom", "#compare");
    await page.keyboard.press("Tab");
    await el("#cost").focus();
    await page.keyboard.press("ArrowUp");
    await page.keyboard.press("Enter");
    await ready();
    assert(
      await el("#cost").evaluate((e) => {
        const rect = e.getBoundingClientRect();
        return e.contains(document.elementFromPoint(rect.x + 10, rect.y + 10));
      }),
    );
  }
  await page.setViewportSize({ width, height });
  await el("#dataset").selectOption("verified_real");
  await page.getByText("通过准入的实源实验为 0", { exact: false }).waitFor();
  assert((await el("#report").isHidden()) && (await el("#demo").isHidden()));
  await screen("blocked", "#directory");
  await select("#dataset", "synthetic");
  if (width === 1366) {
    await key("#invalid");
    await ready();
  }
  await el("#warning").waitFor();
  assert.match(await el("#warning").innerText(), /缺退市清算/);
  await screen("invalid", "#directory");
  await key("#exit");
  await el("#login").waitFor();
  assert.equal(await el("[name=auth]").inputValue(), "");
  assert(await el("#workspace").isHidden());
  assert.deepEqual(errors, []);
  await page.close();
  console.log(
    width,
    colorScheme,
    "回测导航、键盘、图表、双成本、持仓、拒单、归因、证据、阻断与 400% 缩放通过",
  );
}
(async () => {
  const browser = await chromium.launch({ executablePath: process.env.CHROME_BIN, headless: true });
  try {
    await check(browser, 1366, 900, "light");
    await check(browser, 390, 844, "dark");
  } finally {
    await browser.close();
  }
})().catch((err) => {
  console.error(err);
  process.exitCode = 1;
});
