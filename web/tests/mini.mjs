/** Run against the built app. All browser traffic terminates in this fixture. */
import assert from "node:assert/strict";
import { mkdir, readdir } from "node:fs/promises";
import { join, resolve } from "node:path";
import { chromium } from "playwright";

const output = process.env.SBA_SCREENSHOTS;
if (output) await mkdir(output, { recursive: true });
const images = {};
for (const name of (await readdir("../assets")).sort()) {
  if (name.endsWith(".png") && !(parseInt(name) >= 28 && parseInt(name) <= 49))
    images[name.replace(/^\d+_/, "").slice(0, -4)] = name;
}
images.logo = "28_logo.png";
const plan = (id, name, days, devices, gb, stars, discount = 0) => ({
  id,
  name,
  days,
  devices,
  traffic: gb * 2 ** 30,
  prices: stars ? { stars } : {},
  trial: !stars,
  discount,
  description: "",
});
const tariffs = [
  plan(1, "Пробный период", 3, 1, 1, 0),
  ...[14, 30, 90, 180, 360].flatMap((days, i) => [
    plan(days, "Стандарт", days, 2, 15 * (i + 1), [59, 87, 197, 330, 605][i]),
    plan(days + 1, "Про", days, 5, 25 * (i + 1), [75, 117, 320, 562, 949][i]),
    plan(
      days + 2,
      "Премиум",
      days,
      15,
      30 * (i + 1),
      [100, 203, 488, 811, 1385][i],
      i === 1 ? 10 : 0,
    ),
  ]),
  plan(1000, "Навсегда", 0, 15, 75, 2100),
];
const account = {
  user: { tg: 123456, name: "Александр", bonus: 0, created: 1709000000 },
  subscriptions: [],
  orders: [],
  codes: [],
  tickets: [],
  topups: [],
  invited: 0,
  star_rate: 130,
  ref: "https://t.me/SbaTestBot?start=ref_fixture",
  referral: {
    percent: 10,
    currency: "RUB",
    hold: 7,
    available: 51000,
    pending: 900,
    reserved: 0,
    minimum: 50000,
    ticket: null,
  },
  used_trials: [],
  wallet: {
    text: "100 ₽",
    kopecks: 10000,
    fx: { rate: "83", date: "2026-12-12", updated: 1709000000 },
  },
};
const subscription = (id, tariff) => ({
  ...tariff,
  id,
  tid: tariff.id,
  created: Math.floor(Date.now() / 1000) - 86400,
  end: Math.floor(Date.now() / 1000) + 86400 * 29,
  used: 536870912,
  status: "active",
  link: "https://example.invalid/test-only/" + id,
});
let rubEnabled = false;
const browser = await chromium.launch({
  executablePath: process.env.CHROMIUM || undefined,
});
const problems = [];
try {
  const page = await browser.newPage({
    viewport: { width: 390, height: 844 },
    isMobile: true,
    hasTouch: true,
    locale: "ru-RU",
    reducedMotion: "reduce",
  });
  page.setDefaultTimeout(5000);
  page.on("pageerror", (error) => problems.push(error.message));
  const orders = [];
  let plans = tariffs;
  let me = account;
  let registeredDevices = [
    {
      id: 21,
      name: "Pixel 8",
      os: "Android",
      model: "Pixel 8",
      last_seen: "2026-12-13T20:10:00Z",
    },
  ];
  let devicesUnavailable = false;
  let failLogin = false;
  let signedSite = false;
  let requestState;
  let miniInvoice;
  let stagedPurchase = false;
  let lastPref;
  let fundingRequests = [];
  let manualRequests = [];
  let releasePublic;
  const publicReady = new Promise((resolve) => { releasePublic = resolve; });
  await page.route("**/*", async (route) => {
    const url = new URL(route.request().url()),
      path = url.pathname;
    const json = (data) => route.fulfill({ json: data });
    if (url.hostname === "telegram.org" && path === "/js/telegram-web-app.js")
      return route.fulfill({
        contentType: "application/javascript",
        body: `window.Telegram={WebApp:{ready(){},expand(){},initData:"signed-test-fixture",BackButton:{
      show(){},hide(){},onClick(fn){window.back=fn},offClick(){delete window.back}},
      HapticFeedback:{selectionChanged(){}},openInvoice(url){window.invoice=url},
      openTelegramLink(url){window.telegramPayment=url},openLink(url){window.browserPayment=url}}}`,
      });
    if (url.origin === "https://app.test") {
      if (path === "/mini/" || path === "/" || path === "/admin/")
        return route.fulfill({ path: resolve("dist/index.html") });
      if (path.startsWith("/static/"))
        return route.fulfill({ path: resolve("dist" + path) });
      if (path.startsWith("/assets/"))
        return route.fulfill({ path: resolve(".." + path) });
      if (path === "/api/public") {
        await publicReady;
        return json({ bot: "SbaTestBot", tariffs: plans, content: {}, images });
      }
      if (path === "/api/login") {
        assert.equal(
          route.request().postDataJSON().data,
          "signed-test-fixture",
        );
        return failLogin
          ? route.fulfill({ status: 401, json: { detail: "Ошибка входа" } })
          : json({});
      }
      if (path === "/api/me")
        return signedSite || route.request().headers()["x-sba"] === "mini"
          ? json(me)
          : route.fulfill({ status: 401, json: {} });

      if (path === "/api/preferences") {
        assert.equal(route.request().method(), "POST");
        lastPref = Object.fromEntries(url.searchParams);
        assert.equal(Object.keys(lastPref).length, 1);
        const flag = Object.keys(lastPref)[0];
        me = { ...me, user: { ...me.user, [flag]: lastPref[flag] === "true" } };
        return json(lastPref);
      }
      if (path === "/api/tickets" && route.request().method() === "POST") {
        assert.deepEqual(route.request().postDataJSON(), {
          ticket: 0,
          body: "Проверка",
          category: "Оплата",
          image: "",
        });
        return json({ id: 42 });
      }
      if (path === "/api/topups") {
        const data = route.request().postDataJSON();
        manualRequests.push(data);
        requestState = {
          id: 42,
          method: data.method,
          amount: data.amount,
          status: "pending",
          created: 1700000000,
        };
        me = { ...me, topups: [requestState] };
        return json({ id: 42 });
      }
      if (path === "/api/topups/42") return json(requestState);
      if (path === "/api/topups/42/cancel") {
        requestState = { ...requestState, status: "cancelled", url: "" };
        me = { ...me, topups: [requestState] };
        return json({ ok: true });
      }
      if (path === "/api/sub/8/devices") {
        assert.equal(route.request().method(), "POST");
        return devicesUnavailable
          ? route.fulfill({
              status: 503,
              json: { detail: "Поставщик временно недоступен" },
            })
          : json(registeredDevices);
      }
      if (path === "/api/sub/8/remove") {
        assert.equal(url.searchParams.get("device"), "21");
        registeredDevices = [];
        return json({});
      }
      if (path === "/api/sub/7/devices")
        return route.fulfill({
          status: 409,
          json: {
            detail: "Поставщик не показывает устройства для этой подписки",
          },
        });
      if (path === "/api/payout") {
        assert.deepEqual(route.request().postDataJSON(), {
          method: "crypto",
          expected: 51000,
        });
        me = {
          ...me,
          referral: {
            ...me.referral,
            available: 0,
            reserved: 51000,
            ticket: 77,
          },
          tickets: [
            { id: 77, category: "Вывод · Криптовалюта", closed: false },
          ],
        };
        return json(77);
      }
      if (path === "/api/tickets/77") return json([]);
      if (path === "/api/sessions" || path === "/api/admin/support_tickets")
        return json([]);
      if (path === "/api/admin/problems") return json([]);
      if (path === "/api/admin/customer/123")
        return json({
          name: "Клиент",
          tg: 123,
          balance: 2300,
          subscriptions: [],
          tickets: [],
          devices: [],
          orders: [],
          topups: [],
        });
      if (path === "/api/admin/activity")
        return json({
          summary: {
            registrations: 1,
            visitors: 1,
            trials: 0,
            purchases: 0,
            renewals: 0,
            deposits: 1,
            kopecks: 1000,
          },
          items: [
            {
              kind: "deposit",
              ts: 1700000000,
              seq: 1,
              tg: 123,
              uid: 123,
              amount: 1000,
              currency: "RUB",
              detail: "sbp",
              name: "Тестовый клиент",
            },
          ],
          more: false,
        });
      if (path === "/api/admin/traffic-prices")
        return json([
          {
            key: "term_10",
            group: "term",
            gb: 10,
            amount: 7900,
            cost: 67,
            fixed: 79,
          },
        ]);
      if (path === "/api/admin/action/telegram_rub") {
        const { data } = route.request().postDataJSON();
        assert.deepEqual(data, { previous: rubEnabled, enabled: !rubEnabled });
        rubEnabled = data.enabled;
        return json({ enabled: rubEnabled });
      }
      if (path === "/api/admin/analytics")
        return json({
          registered_users: 0,
          from_date: "2026-12-01",
          to_date: "2026-12-07",
          total: {
            registrations: 0, visitors: 0, trials: 0, converted: 0,
            purchases: 0, renewals: 0, traffic: 0, upgrades: 0,
            referrals: 0, referral_commission: 0, referral_bonus: 0,
            referral_payout: 0, revenue: {}, topups: {},
          },
          previous_total: {
            registrations: 0, visitors: 0, trials: 0, converted: 0,
            purchases: 0, renewals: 0, traffic: 0, upgrades: 0,
            referrals: 0, referral_commission: 0, referral_bonus: 0,
            referral_payout: 0, revenue: {}, topups: {},
          },
          series: [{
            date: "2026-12-07", registrations: 0, visitors: 0, trials: 0,
            converted: 0, purchases: 0, renewals: 0, traffic: 0, upgrades: 0,
            referrals: 0, referral_commission: 0, referral_bonus: 0,
            referral_payout: 0, revenue: {}, topups: {},
          }],
          fx: null,
          forecast: {
            balance_usd_cent: null, observed_days: 0, observed_spend_usd_cent: 0,
            estimated_days_left: null, additional_7d_usd_cent: null,
            additional_30d_usd_cent: null,
          },
        });
      if (path === "/api/admin/dashboard")
        return json({
          resources: ["support_tickets", "tariffs"],
          files: [],
          telegram_payments: {
            enabled: rubEnabled,
            rub_catalog: true,
            plans: 1,
            wallet: true,
            methods: ["stars", "sbp_link", "xrocket"],
            star_rate: 130,
            minimum: 10,
          },
          site_payments: [
            { method: "xrocket", enabled: false, missing: [], plans: 0 },
            { method: "usdt", enabled: false, missing: [], plans: 0 },
            {
              method: "lave",
              enabled: false,
              missing: ["LAVE_API_KEY"],
              plans: 0,
            },
          ],
        });
      if (path === "/api/admin/tariffs")
        return json([
          {
            id: 88,
            days: 30,
            name: "Стандарт",
            devices: 2,
            enabled: true,
            cost: 101,
            discount: 10,
            prices: { wallet: 20000 },
          },
        ]);
      if (path === "/api/admin/action/rub_price") {
        assert.deepEqual(route.request().postDataJSON(), {
          id: 88,
          data: { kopecks: 13950, previous: 20000, discount: 10 },
        });
        return json({ id: 88 });
      }
      if (path === "/api/admin/channel/preview")
        return json({
          ...route.request().postDataJSON(),
          channel: "@SbaVPNOfficial",
          token: "test",
        });
      if (path === "/api/admin/channel/publish/test")
        return json({ link: "https://t.me/SbaVPNOfficial/48" });
      if (path === "/api/admin/site-prices") {
        const data = route.request().postDataJSON();
        assert.equal(data.markup, 30);
        assert.equal(data.usdt_per_usd, "1");
        assert.deepEqual(data.methods, ["xrocket", "usdt"]);
        assert.equal(
          data.quote,
          url.searchParams.get("preview") === "true" ? "" : "pricing",
        );
        return json({
          quote: "pricing",
          updated: 1,
          methods: data.methods,
          plans: [
            {
              id: 30,
              name: "Стандарт",
              days: 30,
              devices: 2,
              prices: {},
              new: { usdt: 1140000, xrocket: 1140000 },
            },
          ],
        });
      }
      if (path === "/api/order") {
        const body = route.request().postDataJSON();
        orders.push(body);
        if (route.request().headers()["x-sba"] === "site") {
          assert.equal(url.searchParams.get("preview"), "true");
          assert.equal(body.quote, "");
          return json({
            quote: "preview-site",
            amount: plans[0].prices[body.method],
            currency:
              body.method === "wallet"
                ? "RUB"
                : body.method === "lave"
                  ? "USD"
                  : "USDT",
            extra: 0,
          });
        }
        assert.equal(route.request().headers()["x-sba"], "mini");
        if (url.searchParams.get("preview") === "true") {
          if (body.code === "BAD")
            return route.fulfill({
              status: 400,
              json: { detail: "Промокод не подходит" },
            });
          const t = plans.find((t) => t.id === body.tid);
          const amount = Math.floor(
            ((t.prices.wallet || t.prices.stars || 0) * (100 - t.discount)) /
              100,
          );
          return json({
            quote: "review-" + body.tid,
            ...(stagedPurchase && { intent: "buy-token", rub: 30 }),
            amount: body.code === "SALE" ? amount - 10 : amount,
            currency: t.trial ? "FREE" : t.prices.wallet ? "RUB" : "XTR",
            extra: 0,
          });
        }
        assert.equal(body.quote, "review-" + body.tid);
        return json({ ref: "fixture" });
      }
      if (path === "/api/funding") {
        const data = route.request().postDataJSON();
        if (route.request().headers()["x-sba"] === "mini") {
          fundingRequests.push(data);
          if (!data.quote)
            return json(
              data.method === "stars"
                ? { amount: 8, currency: "XTR", deposit: 1040, quote: "8" }
                : { amount: 300000, currency: "USDT", quote: "mini-quote" },
            );
          miniInvoice = {
            number: 99,
            status: "pending",
            method: data.method,
            amount: data.method === "stars" ? 8 : 300000,
            currency: data.method === "stars" ? "XTR" : "USDT",
            deposit: data.method === "stars" ? 1040 : 3000,
            expires: Math.floor(Date.now() / 1000) + 3600,
            url:
              data.method === "stars"
                ? "https://t.me/$fixture"
                : "https://t.me/fixture",
          };
          return json({ ref: "mini-invoice" });
        }
        assert.equal(data.method, "xrocket");
        assert.equal(data.rub, 500);
        return data.quote === "test-review"
          ? json({ ref: "deposit" })
          : json({ amount: 5000000, currency: "USDT", quote: "test-review" });
      }
      if (path === "/api/order/mini-invoice") return json(miniInvoice);
      if (path === "/api/order/deposit")
        return json({
          number: 12,
          name: "Пополнение",
          status: "credited",
          amount: 5000000,
          currency: "USDT",
        });
      if (path === "/api/order/fixture")
        return json({
          number: 10,
          name: "Про",
          status: "pending",
          amount: 310,
          currency: "XTR",
          method: "stars",
          expires: Math.floor(Date.now() / 1000) + 3600,
          url: "https://example.invalid/invoice",
        });
    }
    problems.push("Unexpected request " + url);
    return route.abort();
  });
  await page.goto("https://app.test/mini/");
  await page.getByRole("status", { name: "SbaVPN загружается" }).waitFor();
  assert.match(await page.locator(".brand-loader img").getAttribute("src"), /28_logo\.png/);
  assert.equal(await page.locator(".brand-loader-ring").first().evaluate((element) => getComputedStyle(element).animationName), "none");
  releasePublic();
  await page.locator(".mini-bar").waitFor();
  const button = (name) =>
    page.getByRole("button", { name, exact: typeof name === "string" });
  const visit = async (path = "") => {
    await page.goto("https://app.test/mini/" + path);
    await page.locator(".mini-bar").waitFor();
  };
  async function check(name) {
    const expected = {
      home: "home",
      profile: "profile",
      "support-320": "support",
      "promo-320": "promo",
      "settings-320": "settings",
      "mini-fund": "payment",
      "mini-amount": "sbp",
      "mini-sbp": "waiting",
      "site-plans-390": "plans",
    }[name];
    if (expected)
      await page
        .locator(
          'img:is(.mini-banner,.banner)[src="/assets/' +
            images[expected] +
            '"]',
        )
        .waitFor();
    await page.evaluate(async () => {
      await document.fonts.ready;
      await Promise.all([...document.images].map((img) => img.decode()));
    });
    const report = await page.evaluate(() => {
      const broken = [
        ...document.querySelectorAll("button,a,main article,main form"),
      ]
        .filter((el) => {
          const r = el.getBoundingClientRect();
          return (
            r.left < -0.5 ||
            r.right > innerWidth + 0.5 ||
            el.scrollWidth > el.clientWidth + 1
          );
        })
        .map((el) => el.innerText);
      if (document.documentElement.scrollWidth > innerWidth)
        broken.push("page");
      return broken;
    });
    assert.deepEqual(report, [], name + " overflows: " + report);
    if (output) await page.screenshot({ path: join(output, name + ".png") });
    assert.deepEqual(problems, []);
  }
  await visit();
  await check("home");
  for (const key of ["terms", "offer", "privacy"]) {
    await page.locator('.legal-links a[href="#' + key + '"]').click();
    await page.locator(".legal-doc h2").first().waitFor();
    assert.ok(await page.locator(".legal-doc h2").count() >= 9);
    await check("legal-" + key);
    await button("Назад").click();
    await page.locator(".mini-identity").waitFor();
  }
  await page.getByText("Все тарифы").click();
  await button("1 мес.").waitFor();
  await check("legacy-plans");
  assert.equal(await page.locator(".mini-options button").count(), 3);
  assert.match(await button(/Премиум/).innerText(), /236,6 ₽/);
  await button("3 мес.").click();
  await button(/Про.*416/).click();
  await button("Оформить заказ").waitFor();
  assert.equal(orders.length, 1);
  assert.deepEqual(orders[0], {
    tid: 91,
    method: "stars",
    quote: "",
    code: "",
    renew: null,
  });
  await check("checkout");
  await page.evaluate(() => window.back());
  await page.locator(".mini-options").waitFor();
  assert.equal(await button("3 мес.").getAttribute("aria-pressed"), "true");
  await button("Навсегда").click();
  await button(/Навсегда.*75/).waitFor();
  await check("forever");
  await button("На срок").click();
  await button(/Про.*416/).click();
  await button("Оформить заказ").waitFor();
  const promo = page.getByRole("textbox", { name: "Промокод" });
  await promo.fill("BAD");
  await button("Применить промокод").click();
  await page.getByText("Промокод не подходит").waitFor();
  await promo.fill("SALE");
  await button("Применить промокод").click();
  await page.getByText("310 ★").waitFor();
  await button("Оформить заказ").click();
  await button("Перейти к оплате").click();
  assert.equal(
    await page.evaluate(() => window.invoice),
    "https://example.invalid/invoice",
  );
  assert.equal(orders.filter((o) => o.quote).length, 1);
  await check("order");
  await visit("?page=plans&category=31");
  await button("Все тарифы").waitFor();
  assert.equal(await page.locator(".mini-option").count(), 5);
  await check("category");
  await button(/90 дней.*416/).click();
  await button("Оформить заказ").waitFor();
  assert.equal(orders.at(-1).tid, 91);
  await button("Назад").click();
  await button("Все тарифы").click();
  await button("1 мес.").waitFor();
  await visit("?page=plans&days=0");
  await button(/Навсегда.*75/).waitFor();
  await visit("?page=plans&days=90");
  await button(/Про.*416/).waitFor();
  await button(/Попробовать бесплатно/).click();
  await button("Активировать").waitFor();
  assert.equal(orders.at(-1).method, "free");
  await check("trial");
  me = {
    ...account,
    used_trials: [1],
    subscriptions: [
      {
        ...subscription(
          8,
          tariffs.find((t) => t.id === 31),
        ),
        devices: 1,
      },
      subscription(7, tariffs.at(-1)),
    ],
  };
  await visit();
  await check("active");
  await button("Подключить VPN").click();
  await button("Скопировать ссылку").waitFor();
  await page.getByText("Pixel 8", { exact: true }).waitFor();
  await page.getByText(/Профиль обновлялся/).waitFor();
  const fullLimit = page.getByText(/Все места заняты по текущему лимиту/);
  const emptyDevices = page.getByText(/Пока нет привязанных устройств/);
  const deviceCounter = page.locator(".device-counter");
  await fullLimit.waitFor();
  assert.equal(await deviceCounter.innerText(), "1 из 1");
  await button(/INCY Альтернатива/).click();
  assert.equal(
    await page
      .getByRole("link", { name: /Открыть в INCY/ })
      .getAttribute("href"),
    "incy://import/https://example.invalid/test-only/8",
  );
  await button("Android").click();
  await button("v2RayTun").click();
  assert.equal(
    await page
      .getByRole("link", { name: /Открыть в v2RayTun/ })
      .getAttribute("href"),
    "v2raytun://import/https://example.invalid/test-only/8",
  );
  devicesUnavailable = true;
  await button("Обновить список").click();
  await page
    .getByRole("alert")
    .getByText(/Поставщик временно недоступен/)
    .waitFor();
  assert.equal(await button("Отключить Pixel 8").isDisabled(), true);
  assert.equal(await fullLimit.count(), 0);
  assert.equal(await emptyDevices.count(), 0);
  assert.equal(await deviceCounter.innerText(), "Лимит: 1");
  await page.clock.install();
  devicesUnavailable = false;
  await button("Обновить список").click();
  await fullLimit.waitFor();
  await page.clock.fastForward(5 * 60 * 1000 + 1);
  await page.getByText("Обновите список, чтобы проверить занятость.").waitFor();
  assert.equal(await fullLimit.count(), 0);
  assert.equal(await deviceCounter.innerText(), "Лимит: 1");
  await button("Обновить список").click();
  await fullLimit.waitFor();
  await button("Отключить Pixel 8").click();
  await button("Подтвердить").click();
  await emptyDevices.waitFor();
  assert.equal(await deviceCounter.innerText(), "0 из 1");
  devicesUnavailable = true;
  await button("Обновить список").click();
  await page
    .getByRole("alert")
    .getByText(/Поставщик временно недоступен/)
    .waitFor();
  assert.equal(await emptyDevices.count(), 0);
  assert.equal(await deviceCounter.innerText(), "Лимит: 1");
  devicesUnavailable = false;
  await button("Обновить список").click();
  await emptyDevices.waitFor();
  await check("connect");
  await button(/Happ Рекомендуем/).click();
  await button("Android TV").click();
  await page.getByText(/Установите Happ на телевизор/).waitFor();
  await page.locator(".journey").evaluate((el) => el.scrollIntoView());
  await check("guide");

  await button("Подписки").click();
  await button("Продлить").waitFor();
  assert.equal(await button("Продлить").count(), 1);
  await check("subscriptions");
  await button("Продлить").click();
  await button("Оформить заказ").waitFor();
  assert.equal(orders.at(-1).renew, 8);
  await visit("?page=connect&sid=7");
  await page.getByText("Без срока окончания").waitFor();
  await page
    .getByText("Поставщик не показывает устройства для этой подписки")
    .waitFor();
  assert.equal(await button("Продлить").count(), 0);
  await page.locator("summary").first().click();
  await page.locator(".mini-qr svg").waitFor();
  await check("qr");
  const previous = me;
  me = {
    ...me,
    subscriptions: me.subscriptions.map((s) =>
      s.id !== 8
        ? s
        : { ...s, end: Math.floor(Date.now() / 1000) - 1, link: "" },
    ),
  };
  await visit("?page=connect&sid=8");
  await page.getByRole("heading", { name: "Подписка истекла" }).waitFor();
  assert.equal(await button("Скопировать ссылку").count(), 0);
  assert.equal(await page.locator(".device-panel").count(), 0);
  await page.getByRole("link", { name: "Мои подписки", exact: true }).click();
  await button("Продлить").waitFor();
  await check("expired");
  for (const [status, message] of [
    ["active", "Подписка недоступна"],
    ["expired", "Подписка истекла"],
  ]) {
    me = {
      ...previous,
      subscriptions: previous.subscriptions.map((s) =>
        s.id === 7 ? { ...s, status, end: 1, link: "" } : s,
      ),
    };
    await visit("?page=connect&sid=7");
    await page.getByRole("heading", { name: message }).waitFor();
  }
  registeredDevices = [{ id: 21, name: "Pixel 8" }];
  for (const [devices, transition, counter] of [
    [0, false, "Лимит неизвестен"],
    [1, true, "Лимит: 1"],
  ]) {
    me = {
      ...previous,
      subscriptions: previous.subscriptions.map((s) =>
        s.id === 8 ? { ...s, devices, transition } : s,
      ),
    };
    await visit("?page=connect&sid=8");
    await page.getByText("Pixel 8", { exact: true }).waitFor();
    assert.equal(await fullLimit.count(), 0);
    assert.equal(await deviceCounter.innerText(), counter);
  }
  assert.equal(await button("Отключить Pixel 8").isDisabled(), true);
  // A foreground Mini App must invalidate a link even when there is no navigation.
  const expiring = {
    ...previous.subscriptions[0],
    end: Math.floor((await page.evaluate(() => Date.now())) / 1000) + 60,
  };
  me = { ...previous, subscriptions: [expiring] };
  await visit("?page=connect&sid=8");
  await fullLimit.waitFor();
  await button("Скопировать ссылку").waitFor();
  await page.locator("summary").first().click();
  await page.locator(".mini-qr svg").waitFor();
  await page.clock.fastForward(61000);
  await page.getByRole("heading", { name: "Подписка истекла" }).waitFor();
  assert.equal(await button("Скопировать ссылку").count(), 0);
  assert.equal(await page.locator(".mini-qr svg,.device-panel").count(), 0);
  await page.getByRole("link", { name: "Мои подписки", exact: true }).click();
  await button("Продлить").waitFor();
  assert.equal(await button("Подключить VPN").count(), 0);
  assert.equal(await button("Включить автопродление").count(), 0);
  me = { ...previous, subscriptions: [{ ...expiring, end: 0, link: "" }] };
  await visit("?page=subscriptions");
  await page.getByText(/Дата окончания пока неизвестна/).waitFor();
  assert.doesNotMatch(await page.locator(".mini-sub").innerText(), /1970/);
  me = previous;
  await visit("?page=connect&sid=12345678");
  await page.getByText("Подписка недоступна").waitFor();
  assert.equal(await button("Скопировать ссылку").count(), 0);
  console.log("Expired subscription and fresh device occupancy notices OK");

  await button("Профиль").click();
  await page.locator(".wallet").waitFor();
  await check("profile");
  await page.locator("a[href='#plans']").click();
  await button("1 мес.").waitFor();
  assert.equal(await button(/Попробовать бесплатно/).count(), 0);
  for (const [width, height] of [
    [320, 568],
    [375, 667],
    [430, 932],
    [768, 1024],
  ]) {
    await page.setViewportSize({ width, height });
    await check("plans-" + width);
    await button("360 дн.").click();
    await button(/Премиум.*1\s?800,5/).click();
    await button("Оформить заказ").waitFor();
    await check("checkout-" + width);
    await button("Назад").click();
    await button("1 мес.").click();
  }
  await page.setViewportSize({ width: 320, height: 640 });
  me = {
    ...account,
    user: { ...account.user, name: "Александр Константинопольский" },
  };
  plans = [{ ...tariffs.find((t) => t.id === 30), prices: { wallet: 12950 } }];
  await visit("?page=plans");
  const orderCount = orders.length;
  await button(/Стандарт.*129,5 ₽/).click();
  await button("Вернуться к тарифам").waitFor();
  await check("rub-review");
  assert.equal(orders.length, orderCount);
  assert.ok(!(await page.locator("body").innerText()).includes("★"));
  await button("Проверить заказ").click();
  await button("Пополнить баланс").first().waitFor();
  assert.equal(orders.at(-1).method, "wallet");
  console.log("RUB Mini App catalog and review OK");
  await button("Пополнить баланс").first().click();
  await page.getByText("Пополнение пока недоступно").waitFor();
  assert.equal(await button(/xRocket/).count(), 0);
  me = { ...me, can_pay: true, sbp_enabled: false, funding: [] };
  await visit("?page=fund");
  const unavailableSbp = button(/СБП, вручную/);
  await unavailableSbp.waitFor();
  assert.equal(await unavailableSbp.isDisabled(), true);
  await page.getByText(/Нет доступного администратора/).waitFor();
  me = {
    ...me,
    can_pay: true,
    sbp_enabled: true,
    manual_crypto: true,
    funding: ["xrocket", "usdt", "ton", "lave", "stars"],
    user: {
      ...me.user,
      alerts: true,
      traffic_alerts: true,
      access_alerts: true,
      marketing: false,
    },
  };
  await visit("?page=settings");
  const preference = page.getByRole("switch", { name: "Остаток ГБ" });
  await preference.click();
  await page
    .getByRole("switch", { name: "Остаток ГБ", checked: false })
    .waitFor();
  assert.deepEqual(lastPref, { traffic_alerts: "false" });
  assert.equal(me.user.alerts, true);
  await check("preferences");
  await visit();
  await button("Пополнить баланс").click();
  await button(/xRocket/).waitFor();
  await check("mini-fund-320");
  const input = page.locator(".fund-input input");
  assert.equal(await input.count(), 0);
  assert.equal(await page.locator(".fund-methods button").count(), 7);
  await button("Telegram Stars").click();
  assert.equal(await input.inputValue(), "10");
  await input.fill("100000");
  assert.equal(await button("Рассчитать сумму").isDisabled(), true);
  await page.getByRole("button", { name: /Изменить/ }).click();
  await button("Telegram Stars").click();
  await input.fill("9");
  assert.equal(await button("Рассчитать сумму").isDisabled(), true);
  await button("10 ₽").click();
  await button("Рассчитать сумму").click();
  await page.getByText("На баланс 10,4 ₽").waitFor();
  await check("stars-review");
  await button("Перейти к оплате").click();
  await page
    .locator("article")
    .getByRole("button", { name: "Перейти к оплате" })
    .click();
  assert.equal(
    await page.evaluate(() => window.invoice),
    "https://t.me/$fixture",
  );
  assert.deepEqual(fundingRequests.at(-1), {
    rub: 10,
    method: "stars",
    quote: "8",
    intent: "",
  });
  assert.equal(await page.getByText("Баланс пополнен").count(), 0);
  await page.setViewportSize({ width: 390, height: 844 });
  await visit("?page=fund");
  await check("mini-fund");
  await button(/СБП, вручную/).click();
  await check("mini-amount");
  await button("100 ₽").click();
  await button("Оставить заявку").click();
  await page.getByText(/Администратор готовит/).waitFor();
  assert.deepEqual(manualRequests.at(-1), {
    method: "sbp_link",
    amount: 10000,
    intent: "",
  });
  requestState = { ...requestState, url: "https://pay.invalid/sbp" };
  await button("Проверить заявку").click();
  await button("Оплатить счёт").click();
  assert.equal(
    await page.evaluate(() => window.browserPayment),
    "https://pay.invalid/sbp",
  );
  await check("mini-sbp");
  requestState = { ...requestState, status: "approved", url: "" };
  me = {
    ...me,
    topups: [requestState],
    wallet: { ...me.wallet, kopecks: 20000 },
  };
  await button("Проверить заявку").click();
  await page.getByText("Баланс пополнен").waitFor();
  await button("К способам пополнения").click();
  await page.getByText("200 ₽", { exact: true }).waitFor();
  await button(/Криптовалюта/).click();
  await input.fill("10,129");
  assert.equal(await button("Оставить заявку").isDisabled(), true);
  await input.fill("10,29");
  await button("Оставить заявку").click();
  await button("Отменить заявку").click();
  await button("Перевода не было, отменить").click();
  await page.getByText("Заявка отменена", { exact: true }).waitFor();
  assert.deepEqual(manualRequests.at(-1), {
    method: "crypto",
    amount: 1029,
    intent: "",
  });
  me = { ...me, topups: [], wallet: account.wallet };
  stagedPurchase = true;
  await visit("?page=plans");
  await button(/Стандарт.*129,5 ₽/).click();
  await button("Проверить заказ").click();
  await button("Пополнить на 30 ₽ и купить").click();
  await button(/xRocket/).click();
  assert.equal(await input.getAttribute("readonly"), "");
  assert.equal(await input.inputValue(), "30");
  await button("Рассчитать сумму").click();
  await page.getByText(/К оплате 0,3 USDT/).waitFor();
  await button("Перейти к оплате").click();
  await page
    .locator("article")
    .getByRole("button", { name: "Перейти к оплате" })
    .click();
  assert.equal(
    await page.evaluate(() => window.telegramPayment),
    "https://t.me/fixture",
  );
  assert.deepEqual(fundingRequests.at(-1), {
    rub: 30,
    method: "xrocket",
    quote: "mini-quote",
    intent: "buy-token",
  });
  miniInvoice = {
    ...miniInvoice,
    status: "credited",
    url: "",
    purchase: { status: "queued" },
  };
  await page.getByText(/Оформляем выбранную/).waitFor();
  miniInvoice.purchase = { status: "paid", ref: "fixture" };
  await button("Перейти к заказу").waitFor();
  await check("mini-purchase");
  stagedPurchase = false;
  const priceRubs = [
    0, 69, 99, 119, 139, 179, 249, 309, 439, 649, 539, 749, 999, 819, 1099,
    1499, 1999,
  ];
  const rubPlans = tariffs.map((t, i) =>
    t.trial ? t : { ...t, discount: 0, prices: { wallet: priceRubs[i] * 100 } },
  );
  plans = rubPlans;
  await visit("?page=plans");
  await button(/Стандарт.*139/).waitFor();
  await check("plans");
  assert.ok(!(await page.locator("body").innerText()).includes("★"));
  await button(/Стандарт.*139/).click();
  await check("rub-checkout");
  await page.setViewportSize({ width: 320, height: 640 });
  console.log(
    "Mini App checkout, SBP invoice, crypto request, Stars, xRocket and purchase after deposit OK",
  );
  plans = [
    plan(222, "Мой собственный тариф", 28, 3, 200, 270),
    plan(200, "Сайт", 30, 3, 20, 0),
  ];
  plans[1].trial = false;
  await visit("?page=plans&days=999");
  await page.getByText("Мой собственный тариф").waitFor();
  assert.equal(await page.locator(".mini-options button").count(), 1);
  assert.equal(await button("Навсегда").count(), 0);
  await page.evaluate(() => {
    document.documentElement.style.setProperty(
      "--tg-safe-area-inset-bottom",
      "32px",
    );
    document.documentElement.style.setProperty(
      "--tg-content-safe-area-inset-top",
      "52px",
    );
    window.scrollTo(0, document.documentElement.scrollHeight);
  });
  const bottom = await page.locator(".bottom").boundingBox();
  const last = await page.locator(".mini-foot-link").boundingBox();
  assert.ok(
    last.y + last.height < bottom.y,
    "Bottom links must remain reachable",
  );
  await check("safe-areas");
  plans = [];
  await visit("?page=plans");
  await page.getByText("Пока нет доступных тарифов").waitFor();
  await check("empty");
  for (const route of [
    "home",
    "subscriptions",
    "profile",
    "support",
    "promo",
    "referral",
    "settings",
    "history",
    "connect",
  ]) {
    await visit("?page=" + route);
    await check(route + "-320");
    assert.equal(await page.locator("select:visible").count(), 0);
    assert.doesNotMatch(await page.locator("body").innerText(), /бонус/i);
    if (route === "support") {
      await button(/Оплата.*Счёт/).click();
      await page.locator("textarea").fill("Проверка");
      await page
        .locator("input[type=file]")
        .setInputFiles("../bot/emoji/35_profile.png");
      await button(/Убрать · 35_profile/).click();
      await check("support-topic");
      await button("Отправить обращение").click();
      await page.getByText(/Обращение отправлено/).waitFor();
    }
  }
  failLogin = true;
  await page.goto("https://app.test/mini/");
  await page.getByText("Ошибка входа").waitFor();
  failLogin = false;
  await button("Повторить").click();
  await page.locator(".mini-bar").waitFor();
  await check("retry");
  plans = rubPlans;
  await page.setViewportSize({ width: 1280, height: 800 });
  await page.goto("https://app.test/");
  await page.locator(".hero").waitFor();
  await check("site-home");
  assert.equal(await page.locator(".mini").count(), 0);
  assert.equal(await page.locator(".price-grid .offer").count(), 3);
  assert.match(
    await page.locator(".price-grid .offer").first().innerText(),
    /139 ₽/,
  );
  await button("3 месяца").click();
  assert.match(
    await page.locator(".price-grid .offer").nth(1).innerText(),
    /439 ₽/,
  );
  await page
    .getByRole("group", { name: "Количество устройств" })
    .getByRole("button", { name: /^5 / })
    .click();
  assert.equal(await page.locator(".price-grid .offer").count(), 1);
  await button("Навсегда").click();
  assert.match(await page.locator(".price-grid").innerText(), /1\s?999 ₽/);
  await button("1 месяц").click();
  await page.locator(".site-plans").evaluate((el) => el.scrollIntoView());
  await check("site-plans");
  for (const width of [320, 390, 768, 875, 1024, 1110, 1440]) {
    await page.setViewportSize({ width, height: 844 });
    await page.evaluate(() => window.scrollTo(0, 0));
    await check("site-home-" + width);
  }
  await page.setViewportSize({ width: 390, height: 844 });
  await button("Меню").click();
  await page.locator("header nav").getByText("Тарифы").click();
  await page.locator(".price-grid").waitFor();
  await check("site-plans-390");
  await button(/Пробный период/).click();
  await page.getByRole("heading", { name: "Вход через Telegram" }).waitFor();
  await check("site-login");
  assert.equal(await page.getByRole("button", { name: "Войти" }).count(), 1);
  await page.setViewportSize({ width: 1280, height: 800 });
  console.log(
    "Website landing, trial, mobile menu, period and seat filters OK",
  );
  await page.goto("https://app.test/admin/");
  await page.getByText("Администрирование").waitFor();
  assert.equal(await page.locator(".mini").count(), 0);

  signedSite = true;
  const siteAccount = me;
  me = previous;
  await page.goto("https://app.test/#connect");
  await fullLimit.waitFor();
  assert.equal(await deviceCounter.innerText(), "1 из 1");
  me = { ...siteAccount, funding: ["xrocket", "usdt", "lave", "ton"] };
  plans = [
    {
      ...tariffs.find((t) => t.id === 30),
      prices: { wallet: 9900, usdt: 1140000, lave: 114, xrocket: 1140000 },
    },
  ];
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto("https://app.test/?pricing=fixture#plans");
  await button("Выбрать").click();
  await button(/xRocket/).waitFor();
  await check("payments");
  assert.equal(await page.locator(".site-methods button").count(), 4);
  const boxes = await page.locator(".site-methods button").evaluateAll(items => items.map(i => i.getBoundingClientRect()));
  assert.equal(boxes[0].y, boxes[1].y);
  assert.ok(boxes[1].x > boxes[0].x && boxes[2].y > boxes[0].y);
  await page.getByRole("checkbox", { name: "Подарить подписку" }).check();
  assert.match(await button(/Crypto Pay/).innerText(), /1,14 USDT/);
  for (const [label, m] of [
    [/Рубли/, "wallet"],
    [/Crypto Pay/, "usdt"],
    [/xRocket/, "xrocket"],
    [/Lave Pay/, "lave"],
  ]) {
    await button(label).click();
    await button("Рассчитать стоимость").click();
    await button("Оформить заказ").waitFor();
    assert.equal(orders.at(-1).method, m);
    assert.equal(orders.at(-1).gift, true);
  }
  await page.goto("https://app.test/#profile");
  await page.locator(".wallet").waitFor();
  assert.equal(await page.getByText(/Курс ЦБ|проверено/).count(), 0);
  await button("Пополнить баланс").click();
  await page.locator(".fund-view").waitFor();
  await button(/СБП, вручную/).click();
  await button("Оставить заявку").waitFor();
  await page.getByText(/Администратор пришлёт ссылку на счёт/).waitFor();
  await button(/Изменить/).click();
  await button(/xRocket/).click();
  assert.equal(
    await page.locator(".wallet input[type=number]").first().inputValue(),
    "10",
  );
  await button("500 ₽").click();
  await button("Рассчитать сумму").click();
  await page.getByText(/К оплате 5 USDT/).waitFor();
  await check("funding");
  await button("Перейти к оплате").click();
  await page.getByText("Баланс пополнен").waitFor();
  console.log("Site wallet funding preview and credit status OK");
  await page.goto("https://app.test/#referral");
  await page.getByText(/Вы получаете 10%/).waitFor();
  await page.getByText(/Минимум для заявки: 500 ₽/).waitFor();
  await page
    .getByRole("group", { name: "Способ вывода" })
    .getByRole("button", { name: "Криптовалюта" })
    .click();
  await button("Отправить заявку").click();
  await button("Подтвердить").click();
  await page.waitForURL(/#support$/);
  await page.getByText(/Вывод · Криптовалюта/).waitFor();
  console.log(
    "Referral percentage, exact payout method and hidden FX quote OK",
  );
  await page.setViewportSize({ width: 1024, height: 820 });
  await page.goto("https://app.test/admin/");
  await page.getByText("Тестовый клиент").waitFor();
  await button("Проверить очередь").click();
  await page.getByText("Задержек нет").waitFor();
  await page.getByText("Клиент №123").click();
  await page.getByText("Баланс · 23 ₽").waitFor();
  await button("Загрузить цены пакетов").click();
  assert.equal(await page.locator('input[name="term_10"]').inputValue(), "79");
  await page.getByText("Цены тарифов в рублях").click();
  await page.locator(".rub-editor select").selectOption("88");
  await page.locator(".rub-editor input").fill("139,50");
  await page.getByText(/Итого 125.55 ₽/).waitFor();
  await button("Сохранить цену").click();
  await page.getByText(/Сохранено · Стандарт/).waitFor();
  await page.getByText(/Оплата в боте и Mini App/).click();
  await page.getByText(/Минимум пополнения · 10 ₽/).waitFor();
  page.once("dialog", (dialog) => dialog.accept());
  await button("Включить рублёвые операции").click();
  await button("Отключить рублёвые операции").waitFor();
  assert.equal(rubEnabled, true);
  await page.getByText(/Пост в канал/).click();
  await page.getByLabel("Текст поста").fill("Новость");
  await page.getByLabel("Текст кнопки").fill("Читать");
  await page.getByLabel("Ссылка кнопки").fill("https://t.me/example");
  await button("Предпросмотр поста").click();
  await page.getByText("Читать ↗").waitFor();
  page.once("dialog", (dialog) => dialog.accept());
  await button("Опубликовать в канале").click();
  await page.getByText(/Открыть опубликованный пост/).waitFor();
  await page.getByText(/Оплата на сайте/).click();
  assert.ok(
    await page.getByRole("checkbox", { name: /Lave Pay/ }).isDisabled(),
  );
  await page.getByRole("checkbox", { name: /xRocket/ }).check();
  await page.getByRole("checkbox", { name: /Crypto Pay/ }).check();
  await button("Проверить цены").click();
  await button("Опубликовать цены и включить оплату").waitFor();
  await button("Опубликовать цены и включить оплату").click();
  await page.getByText(/Оплата включена/).waitFor();
  assert.deepEqual(problems, []);
  console.log("Site payment buttons and owner pricing preview OK");
  console.log(
    "Mini App OK: 5 viewports, plans, lifetime, trial, renewal, promo, invoice, SDK Back, activation links, account, errors",
  );
} finally {
  await browser.close();
}
