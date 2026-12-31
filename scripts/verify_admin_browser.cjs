// 仅由一次性 Compose 验收脚本调用。浏览器不访问外部站点。
const { chromium } = require("playwright-core");
const assert = require("node:assert/strict");
const path = require("node:path");
const fs = require("node:fs");
const url = process.argv[2];
assert.match(url, /^127\.0\.0\.1:\d+$/);
const root = "http://" + url + "/admin/";
const output = process.env.ALPHAMIND_SCREENSHOTS;
const errors = [];

async function verify(browser, width, height, scheme) {
  const p = await browser.newPage({
    viewport: { width, height },
    colorScheme: scheme,
    locale: "zh-CN",
    reducedMotion: "reduce",
  });
  p.setDefaultTimeout(5000);
  p.on("pageerror", (error) => errors.push(error.message));
  p.on("console", (m) => {
    if (m.type() === "error" && !m.text().includes("Failed to load resource"))
      errors.push(m.text());
  });
  const button = (name) => p.getByRole("button", { name, exact: true });
  const fill = (key, value) => p.locator('[name="' + key + '"]').fill(value);
  const click = (name) => button(name).click();
  const wait = (text) => p.getByText(text, { exact: false }).first().waitFor();
  async function screen(name) {
    assert(
      await p.evaluate(() =>
        [document.body, document.documentElement, document.querySelector("main")].every(
          (el) => el.scrollWidth <= el.clientWidth,
        ),
      ),
    );
    if (output)
      await p.screenshot({ path: path.join(output, name + "-" + p.viewportSize().width + ".png") });
  }
  // 分别对应 1280×720 与 1440×900 在 400% 缩放下的 CSS 视口。
  async function checkZoom() {
    const open = button("新增服务");
    await open.waitFor();
    for (const [w, h] of [
      [320, 180],
      [360, 225],
    ]) {
      await p.setViewportSize({ width: w, height: h });
      await open.focus();
      await p.keyboard.press("Enter");
      await button("保存").focus();
      await p.keyboard.press("Enter");
      await wait("请填写服务名称");
      assert.equal(await p.evaluate(() => document.activeElement.name), "display_name");
      // 仅判断元素存在不能发现被固定区裁切。检查上下沿的实际命中元素。
      for (const selector of [":focus", "#problem", "#dismiss", "#edit .primary"]) {
        assert(
          await p.locator(selector).evaluate((el) => {
            const r = el.getBoundingClientRect();
            return (
              r.width > 0 &&
              r.height > 0 &&
              [r.top + 1, r.bottom - 1].every((y) =>
                el.contains(document.elementFromPoint(r.left + r.width / 2, y)),
              )
            );
          }),
          scheme + " " + w + " " + selector + " 被遮挡",
        );
      }
      await screen("zoom-" + scheme);
      await p.keyboard.press("Tab");
      assert.equal(await p.evaluate(() => document.activeElement.name), "runtime_key");
      await p.keyboard.press("Escape");
      assert(await open.evaluate((el) => el === document.activeElement));
    }
    await p.setViewportSize({ width, height });
  }
  await p.goto(root);
  assert.equal(await p.locator("html").getAttribute("data-theme"), scheme);
  await fill("auth", "invalid");
  await p.keyboard.press("Enter");
  await wait("没有管理权限");
  await screen("denied");
  await p.route(
    "**/models/logs",
    async (route) => {
      await new Promise((resolve) => setTimeout(resolve, 450));
      await route.continue();
    },
    { times: 1 },
  );
  await fill("auth", process.env.ALPHAMIND_ADMIN_TOKEN);
  await p.keyboard.press("Enter");
  await wait("正在读取");
  await screen("loading");
  await checkZoom();
  if (scheme === "light") {
    await wait("尚未配置");
    await screen("empty");
    await button("新增服务").focus();
    await p.keyboard.press("Enter");
    await p.keyboard.press("Tab");
    assert(
      await p.evaluate(() => document.querySelector("dialog").contains(document.activeElement)),
    );
    await p.keyboard.press("Escape");
    assert(await button("新增服务").evaluate((el) => el === document.activeElement));
    for (const key of ["a", "b"]) {
      await click("新增服务");
      await fill("display_name", "模拟服务 " + key.toUpperCase());
      await fill("runtime_key", "mock-runtime-" + key);
      for (const tier of ["light", "reasoning"])
        await fill(
          tier + "_model_id",
          "mock-runtime-" + key + (tier === "light" ? "-light" : "-deep"),
        );
      await click("保存");
      await wait("已保存");
      await p.locator("article").last().getByText("测试连接").click();
      await wait("连接正常，目录");
    }
    await screen("services");
    await p.getByText("任务路由", { exact: true }).click();
    const industry = p.locator("article").filter({ hasText: "行业分析" });
    await industry.getByText("验证调用").click();
    await wait("已记录");
    await industry.getByRole("button", { name: "配置", exact: true }).click();
    await p.locator('[name="service"]').selectOption("mock-runtime-b");
    await fill("model_id_override", "manual-demo");
    await screen("switch");
    await click("保存");
    await wait("已保存行业");
    await industry.getByText("验证调用").click();
    await wait("manual-demo · 成功");
    await p.locator("article").filter({ hasText: "个股分析" }).getByText("验证调用").click();
    await wait("个股分析 · mock-runtime-a");
    await screen("routes");
    await p.getByText("调用记录", { exact: true }).click();
    await p.locator("tbody tr").nth(2).waitFor();
    await screen("history");
    await p.getByRole("link", { name: "模型服务" }).click();
    await button("编辑").last().click();
    await p.locator('[name="is_enabled"]').uncheck();
    await click("保存");
    await wait("已停用");
    await p.getByText("任务路由", { exact: true }).click();
    await industry.getByText("验证调用").click();
    await wait("未生成信号");
    await screen("failure");
    await industry.getByRole("button", { name: "配置", exact: true }).click();
    await p.locator('[name="service"]').selectOption("mock-runtime-a");
    await click("保存");
    await wait("已保存行业");
    await p.getByText("调用记录", { exact: true }).click();
    await click("重试");
    await wait("mock-runtime-a / manual-demo · 成功");
    assert.equal(await p.locator("tbody tr").first().locator("td").nth(5).textContent(), "#4");
    await screen("retry");
    await p.getByRole("link", { name: "模型服务" }).click();
    await button("编辑").last().click();
    await p.locator('[name="is_enabled"]').check();
    await click("保存");
    await wait("已保存模拟服务 B");
    await p.getByText("任务路由", { exact: true }).click();
    await industry.getByRole("button", { name: "配置", exact: true }).click();
    await p.locator('[name="service"]').selectOption("mock-runtime-b");
    await click("保存");
    await wait("已保存行业");
    await p.getByRole("link", { name: "模型服务" }).click();
    for (const kind of ["openai_http", "cli_runner"]) {
      const isHttp = kind === "openai_http";
      const key = isHttp ? "http-test" : "cli-test";
      await click("新增服务");
      await fill("display_name", key);
      await fill("runtime_key", key);
      await p.locator('[name="runtime_type"]').selectOption(kind);
      if (isHttp) {
        await fill("base_url", "https://models.example/v1");
        await fill("api_key", require("node:crypto").randomUUID());
      }
      await fill("light_model_id", "fixture-light");
      await fill("reasoning_model_id", "fixture-deep");
      await click("保存");
      await wait("已保存" + key);
      const card = p.locator("article").last();
      await card.getByText("测试连接").click();
      await wait(isHttp ? "测试连接失败" : "连接正常，目录");
      if (isHttp) {
        await card.getByText("编辑").click();
        assert.equal(await p.locator('[name="api_key"]').inputValue(), "");
        await wait("已设置，留空保持不变");
        await p.keyboard.press("Escape");
      }
    }
    await p.getByRole("link", { name: "任务路由" }).click();
    const review = p.locator("article").filter({ hasText: "复盘" });
    await review.getByRole("button", { name: "配置", exact: true }).click();
    await p.locator('[name="service"]').selectOption("cli-test");
    await fill("model_id_override", "fixture-slow");
    await click("保存");
    await wait("已保存复盘");
    await review.getByText("验证调用").click();
    await button("取消调用").waitFor();
    await p.waitForTimeout(300);
    await click("取消调用");
    await wait("已取消，未生成信号");
    await screen("cancelled");
  } else {
    await wait("模拟服务 A");
    await screen("services");
    await button("编辑").first().click();
    await screen("edit");
    await p.keyboard.press("Escape");
    await p.getByText("任务路由", { exact: true }).click();
    await screen("routes");
    await p.getByText("调用记录", { exact: true }).click();
    await screen("history");
    await p.emulateMedia({ forcedColors: "active", contrast: "more" });
    await screen("contrast");
    await p.emulateMedia({ forcedColors: "none", contrast: "no-preference" });
    await click("浅色模式");
    await p.reload();
    assert.equal(await p.locator("html").getAttribute("data-theme"), "light");
    await p.locator("#login").waitFor();
  }
  await p.close();
}

(async () => {
  if (output) fs.mkdirSync(output, { recursive: true });
  const browser = await chromium.launch({ executablePath: process.env.CHROME_BIN, headless: true });
  try {
    await verify(browser, 1366, 850, "light");
    await verify(browser, 390, 844, "dark");
    assert.deepEqual(errors, []);
    console.log("宽窄屏、浅深色、400% 等效视口、键盘、加载、空态、鉴权、配置和任务切换通过");
  } finally {
    await browser.close();
  }
})().catch((e) => {
  console.error(e);
  process.exitCode = 1;
});
