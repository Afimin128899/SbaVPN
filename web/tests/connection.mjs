/** Run from web/: PYTHON=python CHROMIUM=chromium node tests/connection.mjs */
import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import { chromium } from "playwright";

const link = "https://connect.example.invalid/api/connect/1/" + "a".repeat(64);
const fixture = execFileSync(
  process.env.PYTHON || "python",
  [
    "-c",
    `import json, sys
from types import SimpleNamespace
from backend.connect import landing
from backend.core import now
page = landing(sys.argv[1], SimpleNamespace(id=1, name="Тестовая подписка", end=now()+3600, days=30, devices=3, plan_devices=3, traffic=0, traffic_cap=0, trial=False, enabled=True))
print(json.dumps(dict(body=page.body.decode(), headers=dict(page.headers))))`,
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
const response = JSON.parse(fixture);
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
} finally {
  await browser.close();
}
