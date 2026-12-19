/** Run from web/: PYTHON=python CHROMIUM=chromium node tests/connection.mjs */
import assert from "node:assert/strict";
import { mkdirSync } from "node:fs";
import { execFileSync } from "node:child_process";
import { chromium } from "playwright";

const link = "https://connect.example.invalid/api/connect/1/" + "a".repeat(64);
const fixture = execFileSync(
  process.env.PYTHON || "python",
  [
    "-c",
    `import json, sys
from types import SimpleNamespace
from backend.connect import landing, restriction_page, _BRAND
from backend.core import now
page = landing(sys.argv[1], SimpleNamespace(id=1, name="Тестовая подписка", end=now()+3600, days=30, devices=3, plan_devices=3, traffic=0, traffic_cap=0, trial=False, enabled=True))
import os,base64
os.environ["BOT_USERNAME"]="SbaFixtureBot"
def payload(response):
    return dict(body=response.body.decode(),headers=dict(response.headers),status=response.status_code)
item=SimpleNamespace(id=12,end=now()-60,days=30,trial=False,enabled=True,transition=False)
pages={reason:payload(restriction_page(item,reason)) for reason in ("limit","full","expired","frozen")}
item.trial=True
pages["trial"]=payload(restriction_page(item,"expired"))
print(json.dumps(dict(page=payload(page),pages=pages,marks={k:base64.b64encode(v).decode() for k,v in _BRAND.items()})))`,
    link,
  ],
  {
    cwd: "..",
    env: {
      ...process.env,
      APP_SECRET: "a".repeat(64),
      DATABASE_URL: "sqlite+aiosqlite://",
      REDIS_URL: "redis://127.0.0.1:1",
      BOT_USERNAME: "",
      PYTHONDONTWRITEBYTECODE: "1",
    },
    encoding: "utf8",
    maxBuffer: 8 * 1024 * 1024,
  },
);
const { page: response, pages, marks } = JSON.parse(fixture);
const browser = await chromium.launch({
  executablePath: process.env.CHROMIUM || undefined,
});
try {
  const cases = [
    ["Android", "Mozilla/5.0 (Linux; Android 15; Pixel 8)", true],
    ["iOS", "Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X)", true],
    ["Windows", "Mozilla/5.0 (Windows NT 10.0; Win64; x64)", false],
    ["macOS", "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7)", false],
    ["Linux", "Mozilla/5.0 (X11; Linux x86_64)", false],
    ["Android TV", "Mozilla/5.0 (Linux; Android 12; BRAVIA)", false],
  ];
  for (const [platform, userAgent, hasTouch] of cases) {
    const page = await browser.newPage({
      userAgent,
      hasTouch,
      viewport: { width: 360, height: 800 },
    });
    try {
      const pageErrors = [];
      const nonLocalRequests = [];
      page.on("pageerror", (e) => pageErrors.push(e.message));
      await page.route("**/*", (route) => {
        if (route.request().url() === link) return route.fulfill(response);
        nonLocalRequests.push(route.request().url());
        return route.abort();
      });
      await page.goto(link);
      assert.equal(
        await page.getByLabel("Устройство", { exact: true }).inputValue(),
        platform,
      );
      assert.match(await page.locator("#install").textContent(), /Happ/);
      const qr = page.getByAltText("QR-код для импорта подписки");
      assert.ok(
        await qr.evaluate(
          (image) => image.complete && image.naturalWidth > 100,
        ),
      );
      const tabs = page.getByRole("group", { name: "Приложение" });
      for (const [name, scheme] of [
        ["INCY", "incy://import/"],
        ["v2RayTun", "v2raytun://import/"],
        ["Happ", "happ://add/"],
      ]) {
        await tabs.getByRole("button", { name, exact: true }).click();
        assert.equal(
          await tabs.getByRole("button", { name }).getAttribute("aria-pressed"),
          "true",
        );
        const primary = page.locator(`a.primary[data-app="${name}"]`);
        assert.equal(await primary.getAttribute("href"), scheme + link);
        assert.equal(
          await primary.isVisible(),
          platform !== "Android TV" &&
            !(platform === "Linux" && name === "v2RayTun"),
        );
        if (platform === "Android TV")
          assert.match(
            await page.locator("#qr-guide").textContent(),
            /не код сопряжения/,
          );
        if (
          name === "v2RayTun" &&
          ["iOS", "macOS", "Linux"].includes(platform)
        ) {
          assert.equal(await page.locator("#download").isVisible(), false);
          assert.match(
            await page.locator("#install").textContent(),
            /не подтвердили/,
          );
        } else {
          assert.equal(await page.locator("#download").isVisible(), true);
          assert.match(
            await page.locator("#download").getAttribute("href"),
            /^https:\/\//,
          );
        }
      }
      await tabs.getByRole("button", { name: "INCY" }).click();
      await page
        .getByLabel("Устройство", { exact: true })
        .selectOption("Android TV");
      assert.match(
        await page.locator("#guide").textContent(),
        /код сопряжения/,
      );
      await page
        .getByLabel("Устройство", { exact: true })
        .selectOption("Windows");
      assert.match(
        await page.locator("#install").textContent(),
        /Setup для Windows/,
      );
      assert.match(await page.locator("#guide").textContent(), /INCY/);
      await page.evaluate(() => {
        Object.defineProperty(navigator, "clipboard", {
          value: {
            writeText: async () => {
              throw new Error("Permission denied");
            },
          },
        });
      });
      await page.getByRole("button", { name: "Скопировать ссылку" }).click();
      await page
        .getByRole("status")
        .getByText(/Скопируйте выделенную ссылку/)
        .waitFor();
      assert.equal(await page.locator("#manual code").textContent(), link);
      assert.equal(
        await page.evaluate(() => window.getSelection().toString()),
        link,
      );
      assert.deepEqual(pageErrors, []);
      assert.deepEqual(nonLocalRequests, []);
    } finally {
      await page.close();
    }
  }
  console.log("Public connection page: 6 platform/browser cases passed.");
  const restricted = await browser.newPage({
    viewport: { width: 390, height: 844 },
  });
  const failures = [];
  restricted.on("pageerror", (error) => failures.push(error.message));
  const short = "https://sub.example.invalid/sub/12-" + "e".repeat(64);
  let current;
  await restricted.route("**/*", (route) => {
    const url = route.request().url();
    if (url === short) return route.fulfill(pages[current]);
    const mark = new URL(url).pathname.match(
      /^\/api\/connect\/brand\/(logo|clock|key|devices)\.png$/,
    );
    if (mark && new URL(url).origin === new URL(short).origin) {
      assert.equal(route.request().headers().referer, undefined);
      return route.fulfill({
        contentType: "image/png",
        body: Buffer.from(marks[mark[1]], "base64"),
      });
    }
    failures.push("unexpected request");
    return route.abort();
  });
  const dir = process.env.SBA_SCREENSHOTS;
  if (dir) mkdirSync(dir, { recursive: true });
  for (const [reason, title, action] of [
    ["limit", "Лимит устройств", "devices_12"],
    ["full", "Лимит устройств", "devices_12"],
    ["expired", "Подписка истекла", "renew_12"],
    ["trial", "Подписка истекла", "plans"],
    ["frozen", "Подписка неактивна", "diagnose_12"],
  ]) {
    current = reason;
    const resp = await restricted.goto(short);
    assert.equal(resp.status(), pages[current].status);
    assert.equal(await restricted.locator("h1").innerText(), title);
    assert.equal(
      await restricted.locator("nav a").first().getAttribute("href"),
      "https://t.me/SbaFixtureBot?start=" + action,
    );
    assert.equal(await restricted.locator("script,code,.qr,button").count(), 0);
    assert.equal(
      await restricted.evaluate(
        () =>
          Array.from(document.images).filter((img) => img.naturalWidth > 0)
            .length,
      ),
      2,
    );
    assert.ok(!pages[current].body.includes(short));
    for (const [width, height] of [
      [320, 568],
      [390, 844],
      [1280, 800],
    ]) {
      await restricted.setViewportSize({ width, height });
      assert.ok(
        await restricted.evaluate(
          () => document.documentElement.scrollWidth <= window.innerWidth,
        ),
      );
      if (dir)
        await restricted.screenshot({
          path: dir + "/status-" + reason + "-" + width + ".png",
        });
    }
    if (reason === "limit") {
      current = "expired";
      await restricted.getByRole("link", { name: "Проверить ещё раз" }).click();
      await restricted.getByText("Подписка истекла", { exact: true }).waitFor();
    }
  }
  assert.deepEqual(failures, []);
  await restricted.close();
  console.log(
    "Signed status pages: 5 states, 3 widths, local marks and no configuration leaks OK",
  );
} finally {
  await browser.close();
}
