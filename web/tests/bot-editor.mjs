/** The real mobile admin UI on a local stub, with no Telegram or payment traffic. */
import assert from "node:assert/strict";
import { resolve, join } from "node:path";
import { mkdir, writeFile } from "node:fs/promises";
import { chromium } from "playwright";

const browser = await chromium.launch({
  executablePath: process.env.CHROMIUM || undefined,
});
const output = process.env.SBA_SCREENSHOTS;
if (output) await mkdir(output, { recursive: true });
try {
  const page = await browser.newPage({
    viewport: { width: 390, height: 844 },
    isMobile: true,
    hasTouch: true,
    locale: "ru-RU",
  });
  page.setDefaultTimeout(5000);
  async function capture(name) {
    if (!output && !process.env.CI) return;
    const png = await page.screenshot({ fullPage: true, animations: "disabled" });
    if (output) await writeFile(join(output, name + ".png"), png);
    // Only the isolated fixture is captured, never a production session.
    if (process.env.CI) {
      const chunks = png.toString("base64").match(/.{1,12000}/g) || [];
      chunks.forEach((chunk, index) => console.log(`SBA_DESIGN ${name} ${index} ${chunk}`));
    }
  }
  const errors = [];
  const mutations = [];
  page.on("pageerror", (e) => errors.push(e.message));
  let saved = {};
  let releasePublic;
  const publicReady = new Promise((resolve) => { releasePublic = resolve; });
  await page.route("**/*", async (route) => {
    const req = route.request();
    const url = new URL(req.url());
    const path = url.pathname;
    const respond = (json) => route.fulfill({ json });
    if (url.hostname === "telegram.org")
      return route.fulfill({ body: "", contentType: "application/javascript" });
    if (url.origin !== "https://app.test") return route.abort();
    if (path === "/admin/")
      return route.fulfill({ path: resolve("dist/index.html") });
    if (path.startsWith("/static/"))
      return route.fulfill({ path: resolve("dist" + path) });
    if (path.startsWith("/assets/"))
      return route.fulfill({ path: resolve(".." + path) });
    if (path === "/api/public") {
      await publicReady;
      return respond({
        images: { logo: "28_logo.png" },
        content: {},
        tariffs: [],
      });
    }
    if (path === "/api/me") return respond({ user: { tg: 1 }, tickets: [] });
    if (path === "/api/admin/dashboard")
      return respond({
        resources: ["support_tickets", "tariffs", "users"], files: [],
        users: 2, new24h: 0, active: 0, expired: 0, conversion_bp: 0,
        offer_settings: { enabled: true },
      });
    if (path === "/api/admin/activity")
      return respond({
        summary: { registrations: 0, visitors: 0, trials: 0, purchases: 0, renewals: 0, deposits: 0, kopecks: 0 },
        conversion: { started: 0, converted: 0 }, items: [], more: false,
      });
    if (path === "/api/admin/support_tickets") return respond([]);
    if (path === "/api/admin/bot-editor")
      return respond([
        {
          section: "home",
          default_asset: "02_menu.png",
          assets: ["02_menu.png"],
          title_editable: true,
          body_editable: false,
          button_keys: ["cb:buy", "cb:promo"],
        },
      ]);
    if (path === "/api/admin/bot-editor/home") {
      if (req.method() === "GET")
        return respond({ version: "fixture", screen: saved });
      const { screen } = req.postDataJSON();
      if (url.searchParams.get("preview") === "true")
        return respond({ version: "fixture", screen });
      if (!req.headers()["x-sba-otp"])
        return route.fulfill({
          status: 403,
          headers: { "X-Sba-Step-Up": "required" },
          json: { detail: "Код 2FA" },
        });
      mutations.push(req.headers()["x-sba-otp"]);
      saved = screen;
      return respond({ version: "fixture2", screen: saved });
    }
    return route.fulfill({ status: 404, json: {} });
  });

  await page.goto("https://app.test/admin/");
  await page.getByRole("status", { name: "SbaVPN загружается" }).waitFor();
  assert.match(await page.locator(".brand-loader img").getAttribute("src"), /28_logo\.png/);
  assert.equal(await page.locator(".brand-loader").getByText("Загрузка…", { exact: true }).count(), 0);
  await capture("admin-loader");
  await page.emulateMedia({ reducedMotion: "reduce" });
  assert.equal(await page.locator(".brand-loader-ring").first().evaluate((element) => getComputedStyle(element).animationName), "none");
  releasePublic();
  await page.locator(".admin-shell").waitFor();
  await page.getByRole("heading", { name: "Панель управления", exact: true }).waitFor();
  await page.getByText("Всего пользователей", { exact: true }).waitFor();
  assert.equal(await page.getByText("[object Object]", { exact: true }).count(), 0);
  await page.evaluate(() => document.fonts.ready);
  const design = await page.locator(".admin-shell").evaluate((element) => {
    const style = getComputedStyle(element);
    return { font: style.fontFamily, background: style.backgroundColor };
  });
  assert.match(design.font, /Manrope/);
  assert.notEqual(design.background, "rgba(0, 0, 0, 0)");
  for (const width of [320, 390, 1280]) {
    await page.setViewportSize({ width, height: 900 });
    await page.evaluate(() => new Promise(requestAnimationFrame));
    await capture(`admin-${width}`);
    assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1), `Admin overflow at ${width}px`);
  }
  await page.setViewportSize({ width: 390, height: 844 });
  await page.getByText("Оформление Telegram-бота", { exact: true }).click();
  await page.getByLabel("Заголовок").fill("Семейный VPN");
  await page.getByLabel("Вводный текст").fill("Начните с главного меню");
  await page.getByRole("button", { name: "Предпросмотр", exact: true }).click();
  const preview = page.getByRole("region", { name: "Предпросмотр оформления" });
  await preview.getByText("Семейный VPN").waitFor();
  assert.equal(mutations.length, 0);
  await page.getByRole("button", { name: "Сохранить с 2FA" }).click();
  const dialog = page.getByRole("dialog", { name: "Подтвердите действие" });
  const otp = dialog.getByLabel("Новый шестизначный код из приложения 2FA");
  await otp.waitFor();
  assert.equal(await otp.getAttribute("type"), "password");
  await otp.fill("123456");
  await dialog
    .getByRole("button", { name: "Подтвердить", exact: true })
    .click();
  await page.getByText("Сохранено. Откройте раздел в боте заново.").waitFor();
  assert.deepEqual(mutations, ["123456"]);
  assert.equal(saved.heading, "Семейный VPN");
  assert.deepEqual(errors, []);
  console.log(
    "Mobile admin editor: safe preview, password-masked 2FA, one publish",
  );
} finally {
  await browser.close();
}
