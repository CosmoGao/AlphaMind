// 仅限隔离空库和回环地址，模型为本地替身。先冻结原版，再补入更正。
const { chromium } = require("playwright-core");
const assert = require("node:assert/strict");
const path = require("node:path");
const host = process.argv[2];
assert.match(host, /^127\.0\.0\.1:\d+$/);
const root = "http://" + host;
const output = process.env.ALPHAMIND_SCREENSHOTS;
const errors = [];
async function check(browser, market, width, colorScheme) {
  const page = await browser.newPage({
    viewport: { width, height: width === 390 ? 844 : 900 },
    colorScheme,
    locale: "zh-CN",
    reducedMotion: "reduce",
  });
  page.on("pageerror", (e) => errors.push(e.message));
  page.setDefaultTimeout(6500);
  const el = (selector) => page.locator(selector);
  const wait = (message) => el("#research").getByText(message, { exact: false }).first().waitFor();
  const key = async (selector) => {
    const element = el(selector);
    await element.waitFor();
    await element.focus();
    await page.keyboard.press("Enter");
  };
  async function screen(name, anchor = "#research") {
    await el(anchor)
      .first()
      .evaluate((e) => e.scrollIntoView({ block: "start" }));
    assert(
      await page.evaluate(() =>
        [
          document.body,
          document.documentElement,
          ...document.querySelectorAll(
            "main, .wrap, #research, #analysis, .metric, .measurement, .reasoning",
          ),
        ].every((e) => e.scrollWidth <= e.clientWidth),
      ),
      name + " 溢出",
    );
    if (output)
      await page.screenshot({
        path: path.join(output, "research-" + name + "-" + market + "-" + colorScheme + ".png"),
      });
  }
  await page.goto(root + "/admin/history.html");
  assert.equal(await el("html").getAttribute("data-theme"), colorScheme);
  await el("[name=auth]").fill(process.env.ALPHAMIND_ADMIN_TOKEN);
  await key("#login button");
  await el("#pool").waitFor();
  if (market === "HK") {
    await key("#initial");
    await page.getByText("合成演示新增").waitFor();
  }
  await el("[name=market]").selectOption(market);
  await key("#pool button");
  await el("#freeze").waitFor();
  await key("#freeze");
  await el("#security").selectOption("SYN-LISTING-" + market);
  await wait("暂无研究卡");
  assert(await el("#versions").isHidden());
  await screen("empty");
  const route = "**/api/v1/history/research";
  await page.route(route, (r) => r.abort(), { times: 1 });
  await key("#generate");
  await wait("无法连接应用");
  await screen("error");
  let release;
  const gate = new Promise((resolve) => {
    release = resolve;
  });
  await page.route(
    route,
    async (r) => {
      await gate;
      await r.continue();
    },
    { times: 1 },
  );
  await key("#generate");
  await wait("正在生成行业");
  assert(await el("#generate").isDisabled());
  await screen("loading");
  release();
  await wait("已保存第 1 版");
  await wait("制造 · SYN-v1");
  await screen("industry");
  const original = await el("#version").inputValue();
  await key("#explain");
  if (market === "HK") {
    await wait("未配置可用路由");
    await screen("missing", ".interpretation");
    const response = await page.request.post(root + "/api/v1/models/verify", {
      headers: { Authorization: "Bearer " + process.env.ALPHAMIND_ADMIN_TOKEN },
    });
    assert(response.ok());
    await key("#explain");
  }
  await wait("已追加模型选读");
  await key(".interpretation details:last-of-type summary");
  await wait("mock-runtime-a");
  await screen("model", ".interpretation");
  await key('[data-section="fundamentals"]');
  await wait("已见股息率");
  await key(".metric:first-of-type .measurement > details > summary");
  await key(".metric:first-of-type .measurement details details summary");
  await wait("记录摘要");
  await screen("evidence", "#sections");
  await key('[data-section="stock"]');
  await wait("35.355339");
  await screen("stock", "#sections");
  await key("#generate");
  await wait("已保存第 2 版");
  await el("#compare").selectOption(original);
  await wait("已并列展示");
  assert.equal(await el(".metric .badge").count(), 0);
  if (market === "CN_A") {
    if (!(await el("#demo").evaluate((e) => e.open))) await key("#demo summary");
    await key("#later");
    await page.getByText("合成演示新增 6").waitFor();
    await key("#freeze");
    await el("#security").selectOption("SYN-LISTING-CN_A");
    await wait("本快照还没有");
    await key("#generate");
    await wait("已保存第 3 版");
    await key('[data-section="fundamentals"]');
    await el("#compare").selectOption(original);
    await wait("已并列展示");
    await wait("123.50 CNY");
    await wait("120 CNY");
    assert((await el(".metric .badge").count()) >= 3);
    await screen("comparison");
    await el("#version").selectOption(original);
    await wait("已回读所选版本");
    await wait("123.50 CNY");
    assert.equal(await el(".measurement").getByText("120 CNY", { exact: true }).count(), 0);
  }
  await page.setViewportSize({ width: 320, height: 180 });
  await page.emulateMedia({ forcedColors: "active" });
  await key('[data-section="industry"]');
  await wait("价格景气度");
  await screen("zoom", "#sections");
  await key("#exit");
  await el("#login").waitFor();
  assert(await el("#research").isHidden());
  await page.close();
  console.log(
    market,
    colorScheme,
    width,
    "研究卡键盘、空态、加载、错误、证据、解释、重做与对照通过",
  );
}
(async () => {
  const browser = await chromium.launch({ executablePath: process.env.CHROME_BIN, headless: true });
  try {
    await check(browser, "HK", 1366, "light");
    await check(browser, "US", 390, "dark");
    await check(browser, "CN_A", 1366, "dark");
    assert.deepEqual(errors, []);
  } finally {
    await browser.close();
  }
})().catch((e) => {
  console.error(e);
  process.exitCode = 1;
});
