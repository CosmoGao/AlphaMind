// 仅限隔离验收项目。测试输入及截图均来自内置合成批次。
const { chromium } = require("playwright-core");
const assert = require("node:assert/strict");
const path = require("node:path");
const host = process.argv[2];
assert.match(host, /^127\.0\.0\.1:\d+$/);
const url = "http://" + host + "/admin/";
const output = process.env.ALPHAMIND_SCREENSHOTS;
const errors = [];
async function check(browser, width, height, colorScheme) {
  const page = await browser.newPage({
    viewport: { width, height },
    colorScheme,
    locale: "zh-CN",
    reducedMotion: "reduce",
  });
  page.on("pageerror", (e) => errors.push(e.message));
  page.setDefaultTimeout(5000);
  const el = (selector) => page.locator(selector);
  const visible = (message) => page.getByText(message, { exact: false }).first().waitFor();
  const key = async (selector) => {
    const target = el(selector);
    await target.waitFor({ state: "visible" });
    await target.focus();
    await page.keyboard.press("Enter");
  };
  const navigate = async (view) => {
    await key(`a[href="#${view}"]`);
    await el(`#${view} button`).waitFor({ state: "visible" });
  };
  async function screen(name) {
    assert(
      await page.evaluate(() =>
        [
          document.body,
          document.documentElement,
          document.querySelector("main"),
          document.querySelector(".wrap"),
        ].every((e) => e.scrollWidth <= e.clientWidth),
      ),
    );
    if (output)
      await page.screenshot({
        path: path.join(output, "history-" + name + "-" + width + "-" + colorScheme + ".png"),
      });
  }
  await page.goto(url);
  await page.getByRole("link", { name: "数据中心" }).click();
  await el("[name=auth]").fill("invalid");
  await key("#login button");
  await visible("没有访问权限");
  await screen("denied");
  const pattern = "**/api/v1/history/as-of?*";
  let release;
  const gate = new Promise((resolve) => {
    release = resolve;
  });
  await page.route(
    pattern,
    async (route) => {
      await gate;
      await route.continue();
    },
    { times: 1 },
  );
  await el("[name=auth]").fill(process.env.ALPHAMIND_ADMIN_TOKEN);
  await key("#login button");
  await visible("正在查询股票池");
  await screen("loading");
  assert(await el("#login button").isDisabled());
  release();
  await el("#workspace").waitFor();
  if (width === 1366) {
    await visible("暂无可见证券");
    await screen("empty");
    await key("#initial");
    await visible("合成演示新增");
    if (!(await el("#demo").evaluate((e) => e.open))) await key("#demo summary");
    await key("#initial");
    await visible("合成演示新增 0");
  }
  await el("tbody button").first().waitFor();
  await page.evaluate(() => (document.querySelector("main").scrollTop = 0));
  await screen("pool");
  await key("#audit > summary");
  await key("#diagnose");
  await visible("日线 有可见记录");
  await key("#audit > summary");
  await el("#sector").selectOption({ label: "制造" });
  assert.equal(await el("tbody tr").count(), 2);
  await el("#ticker").fill("none");
  await visible("没有匹配的证券");
  await el("#ticker").fill("syn");
  const detail = "tbody button";
  await key(detail);
  await el("dialog").waitFor();
  await page.getByText("2024-03-15 · 收盘", { exact: false }).first().click();
  await el("#evidence details[open]").getByText("记录摘要").waitFor();
  await screen("detail");
  await page.keyboard.press("Escape");
  assert(await el(detail).evaluate((e) => e === document.activeElement));
  await key("#freeze");
  await visible("已冻结全市场快照");
  assert.equal(await el("tbody tr").count(), 3);
  if (width === 1366) {
    if (!(await el("#demo").evaluate((e) => e.open))) await key("#demo summary");
    await key("#later");
    await visible("合成演示新增 6");
    await el("tbody").getByText("2.7", { exact: true }).waitFor();
  }
  // 宽屏冻结原版，窄屏冻结更正后版本。每次切换都要实际发出且完成一次回读。
  const price = width === 1366 ? "2.5" : "2.7";
  let reads = 0;
  page.on("request", (request) => {
    if (request.url().includes("/history/snapshots/")) reads++;
  });
  for (let count = 1; count <= 24; count++) {
    await navigate("snapshots");
    await key("#snapshots button");
    await visible("已按冻结记录回读");
    await el("tbody").getByText(price, { exact: true }).waitFor();
    assert.equal(reads, count);
    if (count === 1) await screen("frozen");
    await navigate("pool");
  }
  console.log(`${width}px 键盘切换后成功回读 ${reads} 次`);
  for (const market of ["US", "CN_A", "HK"]) {
    await el("[name=market]").selectOption(market);
    await key("#pool button");
    await el("tbody")
      .getByText("SYN-" + market, { exact: true })
      .waitFor();
  }
  await el("[name=trade_date]").fill("2024-03-18");
  await key("#pool button");
  await visible("查询完成");
  assert.equal(await el("tbody tr").count(), 2);
  await el("[name=cutoff]").fill("2024-03-01T10:00");
  await key("#pool button");
  await visible("不早于市场");
  assert(await el("[name=cutoff]").evaluate((e) => e === document.activeElement));
  await screen("error");
  await el("[name=cutoff]").fill("2024-04-02T05:30");
  await el("[name=data_class]").selectOption("verified_real");
  await key("#pool button");
  await visible("暂无可见证券");
  assert(await el("#demo").isHidden());
  await page.route(pattern, (route) => route.abort(), { times: 1 });
  await key("#pool button");
  await visible("无法连接应用");
  await page.emulateMedia({ forcedColors: "active", contrast: "more" });
  await page.setViewportSize({ width: 320, height: 180 });
  await key("#pool button");
  await visible("暂无可见证券");
  await screen("contrast");
  await key("#exit");
  await el("#login").waitFor();
  await page.close();
}
(async () => {
  const browser = await chromium.launch({ executablePath: process.env.CHROME_BIN, headless: true });
  try {
    await check(browser, 1366, 850, "light");
    await check(browser, 390, 844, "dark");
    assert.deepEqual(errors, []);
    console.log("数据中心三地查询、筛选、键盘下钻、冻结、更正、回读、缺口、离线及宽窄屏通过");
  } finally {
    await browser.close();
  }
})().catch((e) => {
  console.error(e);
  process.exitCode = 1;
});
