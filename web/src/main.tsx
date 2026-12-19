import { SiteHero, SitePlans, SiteFeatures } from "./Site";
import { Funding, Wallet, PurchaseProgress, payInvoice, rub } from "./Wallet";
import { Traffic } from "./Traffic";
import React, { useCallback, useEffect, useRef, useState } from "react";
import { createRoot } from "react-dom/client";
import {
  ArrowUpRight,
  ArrowRight,
  User,
  Check,
  Copy,
  ChevronRight,
  Menu,
  X,
  Plus,
  Smartphone,
  RefreshCw,
  Link2,
} from "lucide-react";
import { QRCodeSVG } from "qrcode.react";
import {
  mini,
  admin,
  tg,
  api,
  dt,
  deadline,
  money,
  labels,
  copy,
  file,
} from "./shared";
import { Panel } from "./panel";
import { SiteMethods, siteMethods } from "./sitePayments";
import {
  MiniFrame,
  MiniHome,
  MiniPlans,
  MiniCheckout,
  MiniProfile,
  Silver,
  eligiblePlans,
  daysText,
  devicesText,
  trafficText,
} from "./mini";
import "@fontsource-variable/manrope";
import "./style.css";
import "./mini.css";
import "./account.css";
import "./site.css";
const titles = {
  home: "Главная",
  about: "Возможности",
  plans: "Тарифы",
  buy: "Купить VPN",
  profile: "Личный кабинет",
  subscriptions: "Подписки",
  connect: "Подключение",
  faq: "FAQ",
  support: "Поддержка",
  contacts: "Контакты",
  privacy: "Политика конфиденциальности",
  terms: "Пользовательское соглашение",
  refund: "Условия возврата",
  history: "Платежи",
  fund: "Пополнить баланс",
  referral: "Пригласить друга",
  promo: "Промокоды",
  settings: "Настройки",
  news: "Новости",
  server: "Сеть",
  order: "Заказ",
  login: "Вход",
};
function detectOS() {
  const a = navigator.userAgent;
  return /Android TV|\bSmartTV\b|\bBRAVIA\b|\bAFT[A-Z0-9]*\b|GoogleTV|Google TV/i.test(
    a,
  )
    ? "Android TV"
    : /Android/i.test(a)
      ? "Android"
      : /iPhone|iPad|iPod/i.test(a) ||
          (/Macintosh/.test(a) && navigator.maxTouchPoints > 1)
        ? "iOS"
        : /Windows/.test(a)
          ? "Windows"
          : /Mac/.test(a)
            ? "macOS"
            : /Linux/.test(a)
              ? "Linux"
              : "Android";
}
const devices = ["Android", "iOS", "Windows", "macOS", "Linux", "Android TV"];
const hash = () => {
  const key = location.hash.slice(1).split(/[?&]/)[0];
  if (Object.hasOwn(titles, key)) return key;
  const route = new URLSearchParams(location.search).get("page");
  return route && Object.hasOwn(titles, route) ? route : "home";
};
const go = (path: string) => {
  location.hash = path;
  tg()?.HapticFeedback?.selectionChanged();
};
const miniParam = (key: string) => {
  const value = new URLSearchParams(location.search).get(key);
  return mini && value && /^\d+$/.test(value) ? Number(value) : null;
};
function Links({ items }: { items: string[] }) {
  return (
    <>
      {items.map((k) => (
        <a key={k} href={"#" + k}>
          {titles[k]}
        </a>
      ))}
    </>
  );
}
function Login({ pub, done }) {
  return (
    <form
      onSubmit={async (e) => {
        e.preventDefault();
        await api("login", Object.fromEntries(new FormData(e.currentTarget)));
        await done();
      }}
    >
      <h2>{admin ? "Администрирование" : "Вход через Telegram"}</h2>
      <p>
        В боте откройте «Мой профиль» → «Настройки» → «Вход на сайт». Код
        действует 2 минуты.{" "}
        <a
          className="underline"
          target="_blank"
          rel="noreferrer"
          href={"https://t.me/" + pub.bot}
        >
          Открыть @{pub.bot} <ArrowUpRight />
        </a>
      </p>
      <input
        required
        name="data"
        aria-label="Одноразовый код"
        placeholder="Одноразовый код"
        autoComplete="one-time-code"
      />
      {admin && (
        <>
          <input
            required
            type="password"
            placeholder="Пароль"
            name="password"
          />
          <input required placeholder="Код TOTP" name="otp" />
        </>
      )}
      <button className="primary">
        Войти <ArrowRight />
      </button>
    </form>
  );
}
function Ticket({
  i,
  staff = false,
  closed = false,
  canClose = true,
  reload = async () => {},
}) {
  const [list, set] = useState<any[]>([]),
    url = staff ? "admin/messages/" : "tickets/";
  async function load() {
    if (i) set(await api(url + i));
  }
  useEffect(() => {
    load();
  }, [i]);
  return (
    <article>
      {list.map((x) => (
        <section key={x.id}>
          <small>
            #{x.uid} · {dt(x.created)}
          </small>
          <p>{x.body}</p>
          {x.image && (
            <img
              className="max-w-xs w-full"
              src={"data:image/jpeg;base64," + x.image}
            />
          )}
        </section>
      ))}
      {!closed && (
        <form
          onSubmit={async (e) => {
            e.preventDefault();
            const f = e.currentTarget,
              d = new FormData(f);
            await api(staff ? "admin/reply" : "tickets", {
              ticket: i,
              category: d.get("category") || "Общее",
              body: d.get("body"),
              image: await file(d.get("image") as File),
            });
            f.reset();
            await load();
            await reload();
          }}
        >
          {!i && (
            <select name="category">
              <option>Подключение</option>
              <option>Оплата</option>
              <option>Другое</option>
            </select>
          )}
          <textarea
            required
            name="body"
            placeholder="Опишите проблему без паролей и ключей"
            maxLength={3000}
          />
          <input type="file" name="image" accept="image/*" />
          <button>Отправить</button>
        </form>
      )}
      {!staff && !!i && !closed && canClose && (
        <button
          onClick={async () => {
            await api("tickets/" + i + "/close", {});
            await reload();
          }}
        >
          Закрыть обращение
        </button>
      )}
    </article>
  );
}
function SessionList() {
  const [sessions, set] = useState<any[]>([]);
  const load = () => api("sessions").then(set);
  useEffect(() => {
    load();
  }, []);
  async function revoke(id = 0) {
    if (
      !confirm(
        id
          ? "Завершить выбранный сеанс?"
          : "Завершить все сеансы, кроме текущего?",
      )
    )
      return;
    await api("sessions/revoke?sid=" + id, {});
    await load();
  }
  return (
    <article>
      <h3>Активные сеансы</h3>
      {sessions.map((s) => (
        <div className="session" key={s.id}>
          <div>
            <strong>
              {
                {
                  site: "Сайт",
                  mini: "Telegram Mini App",
                  admin: "Админ-панель",
                }[s.channel]
              }
            </strong>
            <p>{new Date(s.created * 1000).toLocaleString("ru")}</p>
          </div>
          {s.current ? (
            <small>ТЕКУЩИЙ</small>
          ) : (
            <button onClick={() => revoke(s.id)}>Завершить</button>
          )}
        </div>
      ))}
      {sessions.some((s) => !s.current) && (
        <button onClick={() => revoke()}>Завершить остальные сеансы</button>
      )}
    </article>
  );
}
type LinkedDevice = {
  id: number;
  name: string;
  os?: string | null;
  model?: string | null;
  last_seen?: string | null;
};

type AccessTerm = { status: string; end: number; days: number };

function subscriptionExpired(s: AccessTerm, now: number) {
  return (
    s.status === "expired" ||
    (s.status === "active" && s.days > 0 && s.end > 0 && s.end <= now)
  );
}

function hasAccess(s: AccessTerm, now: number) {
  return s.status === "active" && s.end > now;
}

// Wake at the next visible day change, including the exact expiry. No intervals
// for inactive accounts, and no overflowing setTimeout for a 2100 lifetime date.
function useSubscriptionClock(profile, reload: () => Promise<void>) {
  const [, tick] = useState(0);
  const offset = profile?.clockOffset ?? 0;
  useEffect(() => {
    const terms: AccessTerm[] = profile?.subscriptions ?? [];
    if (!terms.length) return;
    let timer: number;
    let previous = Date.now() + offset;
    const schedule = () => {
      window.clearTimeout(timer);
      let next = Infinity;
      for (const s of terms) {
        const remaining = s.end * 1000 - previous;
        if (s.status !== "active" || remaining <= 0) continue;
        const day = 86400000;
        const wait = s.days ? remaining % day || day : remaining;
        next = Math.min(next, wait);
      }
      if (Number.isFinite(next))
        timer = window.setTimeout(wake, Math.min(next, 2147483647));
    };
    function wake() {
      const current = Date.now() + offset;
      const ended = terms.some(
        (s) => hasAccess(s, previous / 1000) && !hasAccess(s, current / 1000),
      );
      previous = current;
      tick((v) => v + 1);
      // A renewal may already have completed. Never leave the old QR visible
      // while waiting for an answer or on a temporary network failure.
      if (ended) void reload().catch(() => {});
      schedule();
    }
    const resume = () => {
      if (!document.hidden) wake();
    };
    schedule();
    document.addEventListener("visibilitychange", resume);
    window.addEventListener("pageshow", resume);
    return () => {
      window.clearTimeout(timer);
      document.removeEventListener("visibilitychange", resume);
      window.removeEventListener("pageshow", resume);
    };
  }, [profile, offset, reload]);
  return (Date.now() + offset) / 1000;
}

const deviceListMaxAge = 5 * 60 * 1000;

function SubscriptionDevices({
  sid,
  capacity,
  endsAt,
  auto,
  transition,
  refreshKey,
  afterRemoval,
}) {
  const [reading, setReading] = useState<{
    items: LinkedDevice[];
    capacity: number;
    transition: boolean;
    refreshKey: number;
    freshUntil: number;
  } | null>(null);
  const linked = reading?.items ?? null;
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const request = useRef(0);

  const refresh = useCallback(async () => {
    const next = ++request.current;
    setBusy(true);
    setError("");
    try {
      const result = await api(`sub/${sid}/devices`, {});
      if (request.current !== next) return;
      if (!Array.isArray(result))
        throw new Error("Поставщик не вернул список устройств.");
      setReading({
        items: result,
        capacity,
        transition,
        refreshKey,
        freshUntil: Date.now() + deviceListMaxAge,
      });
    } catch (e) {
      if (request.current === next) setError(e.message);
    } finally {
      if (request.current === next) setBusy(false);
    }
  }, [sid, capacity, transition, refreshKey]);

  useEffect(() => {
    if (!reading?.freshUntil) return;
    const timer = window.setTimeout(
      () =>
        setReading((current) =>
          current === reading ? { ...reading, freshUntil: 0 } : current,
        ),
      Math.max(0, reading.freshUntil - Date.now()),
    );
    return () => window.clearTimeout(timer);
  }, [reading]);

  useEffect(() => {
    if (auto || refreshKey) void refresh();
    else {
      setBusy(false);
      setError("");
      setReading((old) => (old?.freshUntil ? { ...old, freshUntil: 0 } : old));
    }
    return () => {
      request.current++;
    };
  }, [auto, refreshKey, refresh]);

  async function remove(d: LinkedDevice) {
    if (
      !fresh ||
      !confirm(
        `Отключить «${d.name}» и освободить место для другого устройства?`,
      )
    )
      return;
    if (reading.freshUntil <= Date.now() || endsAt <= Date.now()) {
      setError("Сначала обновите список устройств.");
      return;
    }
    const next = ++request.current;
    setBusy(true);
    setError("");
    try {
      await api(`sub/${sid}/remove?device=${d.id}`, {});
      if (request.current !== next) return;
      // Never show a stale warning after a successful removal. Read the actual remaining devices.
      await Promise.all([
        refresh(),
        afterRemoval().catch(() => {
          if (request.current === next + 1)
            setError("Устройство отключено. Обновите данные подписки.");
        }),
      ]);
    } catch (e) {
      if (request.current !== next) return;
      setError(e.message);
      setBusy(false);
    }
  }

  const current =
    !!reading &&
    !busy &&
    !error &&
    reading.transition === transition &&
    reading.capacity === capacity &&
    reading.refreshKey === refreshKey &&
    reading.freshUntil > Date.now() &&
    endsAt > Date.now();
  const fresh = current && !transition;
  const knownCapacity = Number.isSafeInteger(capacity) && capacity > 0;

  return (
    <section className="device-panel" aria-label="Подключённые устройства">
      <div className="device-heading">
        <h3>
          <Smartphone /> Устройства
        </h3>
        <span className="device-counter">
          {knownCapacity
            ? fresh
              ? `${linked.length} из ${capacity}`
              : `Лимит: ${capacity}`
            : "Лимит неизвестен"}
        </span>
      </div>
      {transition && (
        <p>
          При переходе на новую сеть обновите профиль в VPN-приложении по
          текущей ссылке.
        </p>
      )}
      {busy && <p role="status">Обновляем список устройств…</p>}
      {error && (
        <p role="alert" className="device-error">
          {error}
          {!!linked?.length && " Ниже последний загруженный список."}
        </p>
      )}
      {!fresh && !busy && !error && !transition && linked !== null && (
        <p>Обновите список, чтобы проверить занятость.</p>
      )}
      {fresh && knownCapacity && linked.length === capacity && (
        <p role="status">
          Все места заняты по текущему лимиту. Чтобы добавить новое устройство,
          освободите место.
        </p>
      )}
      {fresh && linked.length === 0 && (
        <p>
          Пока нет привязанных устройств. Добавьте подписку в VPN-приложение,
          загрузите список серверов и нажмите «Обновить список». Открытие
          страницы в браузере не добавляет устройство.
        </p>
      )}
      {!busy && !error && linked === null && (
        <p>Загрузите список, чтобы увидеть привязанные устройства.</p>
      )}
      {linked?.length > 0 && (
        <ul className="device-list">
          {linked.map((d) => {
            const last = d.last_seen ? new Date(d.last_seen) : null;
            return (
              <li key={d.id}>
                <span className="device-icon">
                  <Smartphone aria-hidden />
                </span>
                <div>
                  <strong>{d.name}</strong>
                  {(d.os || (d.model && d.model !== d.name)) && (
                    <small>
                      {[d.os, d.model !== d.name ? d.model : null]
                        .filter(Boolean)
                        .join(" · ")}
                    </small>
                  )}
                  {last && !Number.isNaN(last.getTime()) && (
                    <small>
                      Профиль обновлялся:{" "}
                      {last.toLocaleString("ru", {
                        dateStyle: "short",
                        timeStyle: "short",
                      })}
                    </small>
                  )}
                </div>
                <button
                  type="button"
                  disabled={!fresh}
                  onClick={() => remove(d)}
                  aria-label={`Отключить ${d.name}`}
                >
                  Отключить
                </button>
              </li>
            );
          })}
        </ul>
      )}
      <button type="button" disabled={busy} onClick={refresh}>
        <RefreshCw />{" "}
        {linked === null && !auto ? "Показать устройства" : "Обновить список"}
      </button>
    </section>
  );
}

const connectApps = {
  Happ: {
    scheme: "happ://add/",
    site: "https://happ.info/ru/",
    note: "Рекомендуем",
  },
  INCY: {
    scheme: "incy://import/",
    site: "https://incy.cc/#downloads",
    note: "Альтернатива",
  },
  v2RayTun: {
    scheme: "v2raytun://import/",
    site: "https://v2raytun.com/",
    note: "",
  },
};

function ConnectApps({ link, guide }: { link: string; guide?: string }) {
  const [app, choose] = useState<keyof typeof connectApps>("Happ");
  const [copied, setCopied] = useState(false);
  const [copyError, setCopyError] = useState(false);
  const selected = connectApps[app];
  return (
    <section className="connect-apps" aria-label="Подключение в приложении">
      <div className="device-heading">
        <h3>
          <Link2 /> Подключение
        </h3>
      </div>
      <p>Выберите одно VPN-приложение для этого устройства.</p>
      <div
        className="connect-app-choice"
        role="group"
        aria-label="VPN-приложение"
      >
        {(Object.keys(connectApps) as (keyof typeof connectApps)[]).map(
          (name) => (
            <button
              key={name}
              type="button"
              aria-pressed={app === name}
              onClick={() => choose(name)}
            >
              {name}
              {connectApps[name].note && (
                <small>{connectApps[name].note}</small>
              )}
            </button>
          ),
        )}
      </div>
      <ol>
        <li>Установите {app}, если его ещё нет.</li>
        <li>
          Откройте ссылку в {app}. Если приложение не открылось, скопируйте
          ссылку и импортируйте подписку из буфера обмена.
        </li>
        <li>Дождитесь списка серверов, выберите сервер и включите VPN.</li>
      </ol>
      <div className="row">
        <button
          type="button"
          className="primary"
          onClick={async () => {
            try {
              await navigator.clipboard.writeText(link);
              setCopied(true);
              setCopyError(false);
            } catch {
              setCopyError(true);
              setCopied(false);
            }
          }}
        >
          <Copy /> Скопировать ссылку
        </button>
        <a className="connect-install" href={selected.scheme + link}>
          Открыть в {app} <ArrowUpRight />
        </a>
        <a
          className="connect-install"
          href={selected.site}
          rel="noreferrer"
          target="_blank"
        >
          {app === "v2RayTun" ? "Сайт v2RayTun" : "Скачать " + app}{" "}
          <ArrowUpRight />
        </a>
        {guide && (
          <a
            className="connect-install"
            href={guide}
            rel="noreferrer"
            target="_blank"
          >
            Инструкция для моего устройства <ArrowUpRight />
          </a>
        )}
      </div>
      {copied && <p role="status">Ссылка скопирована.</p>}
      {copyError && (
        <p role="alert">
          Не удалось скопировать. Откройте QR-код и скопируйте адрес вручную.
        </p>
      )}
      <details className="mini-qr" open={copyError || undefined}>
        <summary>QR-код и ссылка</summary>
        <QRCodeSVG value={link} size={210} marginSize={4} />
        <p>{link}</p>
      </details>
      <small>Не пересылайте личную ссылку и QR-код.</small>
    </section>
  );
}

function Referral({ me, reload, go, copy }) {
  const [method, selectMethod] = useState<"sbp" | "crypto">("sbp");
  const [sending, setSending] = useState(false);
  const [error, setError] = useState("");
  const r = me.referral;
  const rubles = (n: number) => (n / 100).toLocaleString("ru") + " ₽";
  return (
    <article>
      <h3>Приглашено: {me.invited}</h3>
      {r?.stats && (
        <div className="ref-grid">
          {[
            ["Пополнили", r.stats.funded],
            ["Активны", r.stats.active],
            ["Конверсия", r.stats.conversion + "%"],
            ["За 30 дней", rubles(r.stats.month)],
            ["Заработано", rubles(r.stats.total)],
            ["Доступно", rubles(r.available)],
          ].map(([label, n]) => (
            <div key={label}>
              <small>{label}</small>
              <strong>{n}</strong>
            </div>
          ))}
        </div>
      )}
      {r?.on_deposit && (
        <p>
          С каждого пополнения друга вы получаете {r.deposit_percent}%. При
          первом пополнении от {r.threshold} ₽ друг получит {r.welcome} ₽, вы —
          ещё {r.inviter} ₽.
        </p>
      )}
      <details className="invite-qr">
        <summary>Показать QR-код приглашения</summary>
        <QRCodeSVG value={me.ref} size={208} marginSize={4} />
      </details>
      <p>Друг должен впервые запустить бота по вашей ссылке.</p>
      <p>{me.ref}</p>
      <button onClick={() => copy(me.ref)}>Скопировать ссылку</button>
      {r && (
        <>
          <p>
            {r.percent && r.currency
              ? r.currency === "RUB"
                ? `Вы получаете ${r.percent}% с подходящих покупок друзей в рублях на сайте.`
                : `Вознаграждение: ${r.percent}% за платежи в ${r.currency}. Это не рублёвый баланс для вывода.`
              : r.on_deposit
                ? ""
                : "Процент пока не настроен."}
            {r.hold > 0 && ` Ожидание начисления: ${r.hold} дн.`}
          </p>
          <p>
            Доступно к выводу: {rubles(r.available)} · Ожидается:{" "}
            {rubles(r.pending)}
          </p>
          {!!me.user.bonus && <p>Бонусные баллы (отдельно): {me.user.bonus}</p>}
          <p>
            Минимум для заявки: {rubles(r.minimum)}. Вывод через СБП или
            криптой, по заявке в поддержку.
          </p>
          {r.ticket ? (
            <p>
              Заявка №{r.ticket} · Зарезервировано {rubles(r.reserved)} ·{" "}
              <button onClick={() => go("support")}>Открыть поддержку</button>
            </p>
          ) : (
            <form
              onSubmit={async (e) => {
                e.preventDefault();
                if (sending || r.available < r.minimum) return;
                if (
                  !confirm(
                    `Зарезервировать ${rubles(r.available)} и отправить заявку в поддержку?`,
                  )
                )
                  return;
                setError("");
                setSending(true);
                try {
                  await api("payout", { method, expected: r.available });
                  await reload();
                  go("support");
                } catch (e) {
                  setError(e.message);
                } finally {
                  setSending(false);
                }
              }}
            >
              <label>
                Способ вывода
                <select
                  value={method}
                  disabled={sending}
                  onChange={(e) =>
                    selectMethod(e.target.value === "crypto" ? "crypto" : "sbp")
                  }
                >
                  <option value="sbp">СБП</option>
                  <option value="crypto">Криптовалюта</option>
                </select>
              </label>
              <button
                className="primary"
                disabled={sending || r.available < r.minimum}
              >
                Отправить заявку
              </button>
              {error && <p role="alert">{error}</p>}
            </form>
          )}
        </>
      )}
    </article>
  );
}

function App() {
  const [finish, setFinish] = useState<any>(null);
  const [suggested, suggest] = useState<number>();
  const [duration, Duration] = useState<number | null>(null),
    [seats, Seats] = useState(0),
    [term, setTerm] = useState(() => miniParam("days")),
    [category, setCategory] = useState(() => miniParam("category")),
    [selectedSub, selectSub] = useState(() => miniParam("sid")),
    [sending, setSending] = useState(false);
  const [page, setPage] = useState(hash()),
    [pub, P] = useState<any>(),
    [me, M] = useState<any>(),
    [err, E] = useState(""),
    [open, O] = useState(false),
    [busy, B] = useState(true),
    [choice, C] = useState<any>(),
    [code, K] = useState(""),
    [quote, Q] = useState<any>(),
    [order, S] = useState<any>(),
    [device, V] = useState(detectOS),
    [network, N] = useState<any>(),
    [deviceRefresh, setDeviceRefresh] = useState<Record<number, number>>({}),
    [method, F] = useState("");
  useEffect(() => {
    if (page !== "fund") {
      setFinish(null);
      suggest(undefined);
    }
  }, [page]);
  const openOrder = (v: { ref: string }) => {
    S(v);
    go("order");
  };
  const banner =
    page === "fund"
      ? "payment"
      : page === "order"
        ? {
            pending: "waiting",
            issued: "active",
            paid: "success",
            credited: "success",
            cancelled: "error",
            expired: "error",
          }[order?.status] || "waiting"
        : page === "buy" && choice?.renew
          ? "renew"
          : page === "buy" && choice
            ? {
                wallet: "payment",
                xrocket: "crypto",
                lave: "payment",
                ton: "crypto",
                usdt: "crypto",
              }[method] || "payment"
            : page;
  const lastLoad = React.useRef(0);
  const reload = useCallback(async () => {
    const id = ++lastLoad.current;
    const profile = await api("me");
    if (id !== lastLoad.current) return;
    const clockOffset =
      typeof profile.server_time === "number"
        ? profile.server_time * 1000 - Date.now()
        : 0;
    M({ ...profile, clockOffset });
  }, []);
  const stamp = useSubscriptionClock(me, reload);
  useEffect(() => {
    if (page !== "connect" || selectedSub || !me?.subscriptions?.length) return;
    const target =
      me.subscriptions.find((s) => hasAccess(s, stamp)) ?? me.subscriptions[0];
    selectSub(target.id);
  }, [page, me, selectedSub, stamp]);
  const signedIn = React.useRef(false);
  async function init() {
    B(true);
    E("");
    try {
      P(await api("public"));
      if (mini) {
        if (!signedIn.current) {
          await api("login", { data: tg()?.initData || "" });
          signedIn.current = true;
        }
        await reload();
      } else {
        try {
          await reload();
        } catch {
          M(null);
        }
      }
    } catch (e) {
      E(e.message);
    } finally {
      B(false);
    }
  }
  useEffect(() => {
    const change = () => {
      setPage(hash());
      O(false);
      E("");
      window.scrollTo(0, 0);
      if (me && !admin) reload();
      if (mini && hash() === "plans") api("public").then(P);
    };
    const error = (e: PromiseRejectionEvent) => {
      E(e.reason.message || "Ошибка соединения");
      B(false);
    };
    window.addEventListener("hashchange", change);
    window.addEventListener("unhandledrejection", error);
    return () => {
      window.removeEventListener("hashchange", change);
      window.removeEventListener("unhandledrejection", error);
    };
  }, [me]);
  useEffect(() => {
    tg()?.ready();
    tg()?.expand();
    if (mini && tg()?.isVersionAtLeast?.("6.9")) {
      tg().setHeaderColor("#080808");
      tg().setBackgroundColor("#080808");
    }
    init();
  }, []);
  useEffect(() => {
    if (page === "server") api("network").then(N);
    if (page !== "order" || !order?.ref) return;
    const ref = order.ref;
    let alive = true;
    let failures = 0;
    async function poll() {
      let next;
      try {
        next = await api("order/" + ref);
        if (failures) E("");
        failures = 0;
      } catch (e) {
        if (!alive) return;
        failures++;
        if (failures > 5) {
          E(
            "Не удалось обновить заказ. Откройте его снова в истории платежей.",
          );
          return;
        }
        E("Восстанавливаем связь. Повторно оплачивать заказ не нужно.");
        timer = window.setTimeout(poll, Math.min(30000, 2000 * 2 ** failures));
        return;
      }
      if (!alive) return;
      S({ ...next, ref });
      if (
        ["pending", "paid"].includes(next.status) ||
        next.purchase?.status === "queued"
      )
        timer = window.setTimeout(poll, 2600);
      else await reload();
    }
    let timer = window.setTimeout(poll, 100);
    return () => {
      alive = false;
      clearTimeout(timer);
    };
  }, [page, order?.ref]);
  const checkoutData = () => ({
    quote: quote?.quote || "",
    tid: choice.id,
    method,
    code: choice.trial ? "" : code.trim(),
    renew: choice.renew,
  });
  // Only preview the terms when opening checkout. A separate tap creates the order.
  useEffect(() => {
    if (!mini || page !== "buy" || !choice || quote || choice.prices.wallet)
      return;
    let active = true;
    setSending(true);
    api("order?preview=true", checkoutData())
      .then((result) => {
        if (active) Q(result);
      })
      .catch((error) => {
        if (active) E(error.message);
      })
      .finally(() => {
        if (active) setSending(false);
      });
    return () => {
      active = false;
      setSending(false);
    };
  }, [page, choice]);
  if (mini && (busy || !pub || !me)) {
    return (
      <div className="mini">
        <main className="mini-loading">
          <img src="/assets/28_logo.png" alt="" />
          <h2>SbaVPN</h2>
          {busy ? (
            <p role="status">Загрузка…</p>
          ) : (
            <>
              <p>{err || "Откройте приложение через Telegram заново."}</p>
              <button onClick={init}>Повторить</button>
              {pub?.bot && (
                <a href={"https://t.me/" + pub.bot}>
                  Открыть бота <ArrowUpRight />
                </a>
              )}
            </>
          )}
        </main>
      </div>
    );
  }
  if (!pub || busy)
    return (
      <main>
        <h2>SbaVPN</h2>
        {err || "Загрузка…"}
        {err && <button onClick={init}>Повторить</button>}
      </main>
    );
  const content = pub.content,
    plans = pub.tariffs,
    subs = me?.subscriptions || [],
    active = subs.filter((s) => hasAccess(s, stamp)),
    img = (k: string) => "/assets/" + pub.images[k];
  const logout = async () => {
    await api("logout", {});
    lastLoad.current++;
    M(null);
    go("home");
  };
  const login = (
    <Login
      pub={pub}
      done={async () => {
        await reload();
        E("");
      }}
    />
  );
  const brand = (
    <a className="brand" href="#home">
      <img src={img("logo")} />
      SbaVPN
    </a>
  );
  const toast = err && (
    <aside onClick={() => E("")}>
      {err} <X />
    </aside>
  );
  if (admin)
    return (
      <main>
        {toast}
        <header>
          {brand}
          {me && <button onClick={logout}>Выйти</button>}
        </header>
        {me ? <Panel Ticket={Ticket} /> : login}
      </main>
    );
  const pick = (t, renew = null) => {
    if (
      !t ||
      (!t.trial &&
        (mini
          ? !(t.prices.wallet || t.prices.stars)
          : !siteMethods(t.prices).length))
    )
      return E("Тариф временно недоступен");
    C({ ...t, renew });
    Q(null);
    F(
      t.trial
        ? "free"
        : mini
          ? t.prices.wallet
            ? "wallet"
            : "stars"
          : siteMethods(t.prices)[0],
    );
    go("buy");
  };
  const available = mini ? eligiblePlans(plans, me) : [];
  const connect = (sid: number) => {
    selectSub(sid);
    go("connect");
  };
  const trial = plans.find((t) => t.trial && !me?.used_trials?.includes(t.id));
  const cards = mini ? (
    <MiniPlans
      plans={available}
      pick={pick}
      selected={term}
      change={setTerm}
      category={category}
      showAll={() => setCategory(null)}
      starRate={me.star_rate}
    />
  ) : (
    <SitePlans
      plans={plans}
      trial={trial}
      duration={duration}
      setDuration={Duration}
      seats={seats}
      setSeats={Seats}
      pick={pick}
      landing={page === "home"}
    />
  );
  const features = <SiteFeatures />;
  const steps = {
    Android:
      "Установите Happ из Google Play. Скопируйте ссылку в разделе «Подписки», откройте Happ и добавьте подписку из буфера обмена. При первом подключении разрешите VPN.",
    iOS: "Установите Happ из App Store, скопируйте ссылку и импортируйте её из буфера обмена. Подтвердите добавление конфигурации VPN в iOS.",
    Windows:
      "Установите Happ для Windows с официального сайта. Добавьте подписку из буфера обмена и выберите нужный сервер в окне приложения.",
    macOS:
      "Установите сборку Happ для macOS, импортируйте ссылку из буфера обмена. Подтвердите запрошенные системой сетевые разрешения.",
    Linux:
      "На странице Happ выберите пакет для вашей системы. Откройте клиент в графическом сеансе, добавьте скопированную ссылку подписки, обновите список и выберите сервер.",
    "Android TV":
      "Установите Happ на телевизор и телефон. Подключите их к одной локальной сети. Импортируйте подписку на телефоне. Отсканируйте в мобильном Happ QR-код с экрана телевизора и передайте подписку.",
  };
  const instruction = (
    <article className="mini-guide">
      <h2>Как подключиться</h2>
      <div className="row">
        {devices.map((k) => (
          <button
            key={k}
            className={device === k ? "primary" : ""}
            onClick={() => V(k)}
          >
            {k}
          </button>
        ))}
      </div>
      <p>{content[device] || steps[device]}</p>
      <a href="https://happ.info/ru/" rel="noreferrer" target="_blank">
        Скачать Happ <ArrowUpRight />
      </a>
      <p>
        Если предпочитаете INCY или v2RayTun, откройте «Подписки» → «Подключить
        VPN» и выберите приложение. После импорта обновите список в разделе
        «Устройства».
      </p>
      <a href="#support">Помощь с настройкой →</a>
    </article>
  );
  const connecting = page === "connect";
  const selected = connecting
    ? selectedSub
      ? subs.find((s) => s.id === selectedSub)
      : active[0] || subs[0]
    : null;
  const expiredTarget = !!selected && subscriptionExpired(selected, stamp);
  const target = selectedSub
    ? active.find((s) => s.id === selectedSub)
    : active[0];
  const restore = (
    <button
      onClick={async () => {
        const result = await api("subscriptions/restore", {});
        await reload();
        alert(
          "Добавлено подписок: " +
            result.imported +
            ". Пропущено: " +
            result.skipped +
            (result.more ? ". Повторите поиск через 30 секунд." : ""),
        );
      }}
    >
      Найти прежние подписки
    </button>
  );
  const subscriptions = (
    <>
      {mini && !connecting && (
        <a className="primary" href="#plans">
          <Silver name="plans" />
          Выбрать тариф
          <ArrowRight />
        </a>
      )}
      {(connecting ? !target : !subs.length) && (
        <article className="mini-empty">
          {expiredTarget ? (
            <>
              {mini && <Silver name="subscriptions" />}
              <h2>Подписка истекла</h2>
              <p>
                Откройте «Мои подписки», чтобы продлить доступ или выбрать
                другой тариф.
              </p>
              <a className="primary" href="#subscriptions">
                Мои подписки <ArrowRight />
              </a>
            </>
          ) : mini ? (
            <>
              <Silver name="subscriptions" />
              <h2>
                {connecting
                  ? selectedSub
                    ? "Подписка недоступна"
                    : "Нет активной подписки"
                  : "Здесь появятся подписки"}
              </h2>
              <p>
                После активации вы сможете скопировать ссылку, открыть QR-код и
                управлять устройствами.
              </p>
              {connecting && (
                <a
                  className="primary"
                  href={subs.length ? "#subscriptions" : "#plans"}
                >
                  {subs.length ? "Мои подписки" : "Выбрать тариф"}
                  <ArrowRight />
                </a>
              )}
            </>
          ) : (
            <>
              Подписок пока нет. <a href="#plans">Выбрать тариф →</a>
            </>
          )}
        </article>
      )}
      {!mini && restore}
      {connecting && (active.length > 1 || (!target && active.length > 0)) && (
        <div className="mini-terms" role="group" aria-label="Подписка">
          {active.map((s) => (
            <button
              key={s.id}
              aria-pressed={target?.id === s.id}
              onClick={() => selectSub(s.id)}
            >
              {s.name} №{s.id}
            </button>
          ))}
        </div>
      )}
      {(connecting ? (target ? [target] : []) : subs).map((s) => {
        const usable = hasAccess(s, stamp);
        const plan = (mini ? available : plans).find((t) => t.id === s.tid);
        const canRenew =
          s.days > 0 &&
          !s.trial &&
          !s.transition &&
          s.end > 0 &&
          ["active", "expired"].includes(s.status) &&
          plan &&
          (mini || siteMethods(plan.prices).length > 0);
        const run = async (action: string) => {
          try {
            const v = await api("sub/" + s.id + "/" + action, {});
            if (action === "invite") {
              prompt("Одноразовое приглашение", v.url);
              return;
            }
            if (action === "confirm" && v.activated === false) {
              E(
                "Подключение пока не подтверждено. Обновите профиль в VPN-клиенте и повторите проверку позже.",
              );
              return;
            }
            await reload();
            setDeviceRefresh((cur) => ({
              ...cur,
              [s.id]: (cur[s.id] || 0) + 1,
            }));
          } catch (e) {
            E(e.message);
          }
        };
        return (
          <article className="mini-sub" key={s.id}>
            <small>
              {subscriptionExpired(s, stamp)
                ? labels.expired
                : labels[s.status] || "Статус уточняется"}{" "}
              · №{s.id}
            </small>
            <h2>{s.name}</h2>
            {usable && s.access_notice && (
              <div role="status" className="access-notice">
                <strong>Последнее подключение</strong>
                <p>{s.access_notice}</p>
                {pub.bot && (
                  <a
                    href={"https://t.me/" + pub.bot + "?start=diagnose_" + s.id}
                  >
                    Диагностика <ChevronRight />
                  </a>
                )}
              </div>
            )}
            {usable && !s.link && !s.transition && (
              <p role="status">
                Ссылка пока недоступна. Обновите данные подписки.
              </p>
            )}
            {s.created > 0 && <small>Дата активации · {dt(s.created)}</small>}
            <p>
              {!s.days
                ? "Без срока окончания"
                : s.end > 0
                  ? deadline(s.end) +
                    (usable
                      ? " · " + daysText(Math.ceil((s.end - stamp) / 86400))
                      : "")
                  : "Дата окончания пока неизвестна"}
            </p>
            <p>
              {devicesText(s.devices)} · Использовано {trafficText(s.used)}
              {s.traffic > 0 && " · Белые списки · " + trafficText(s.traffic)}
            </p>
            {s.traffic > 0 && (
              <div>
                <progress
                  style={{ accentColor: "#d0d0d0", width: "100%" }}
                  max={s.traffic}
                  value={Math.max(0, s.traffic - s.used)}
                />
                <small>
                  Осталось{" "}
                  {(Math.max(0, s.traffic - s.used) / 2 ** 30).toFixed(2)} ГБ
                </small>
              </div>
            )}
            {mini && !connecting && (s.link || s.transition) && usable && (
              <button className="primary" onClick={() => connect(s.id)}>
                <Silver name="connect" />
                {s.transition ? "Завершить переход" : "Подключить VPN"}
                <ArrowRight />
              </button>
            )}
            {s.link && !s.trial && !s.transition && s.traffic > 0 && usable && (
              <Traffic sid={s.id} reload={reload} />
            )}
            {usable && s.link && connecting && (
              <ConnectApps key={s.id} link={s.link} guide={s.connect_page} />
            )}
            {usable && (s.link || s.transition) && !mini && !connecting && (
              <button className="primary" onClick={() => connect(s.id)}>
                <Silver name="connect" /> Подключить VPN <ArrowRight />
              </button>
            )}
            <div className="row">
              {canRenew && (
                <button onClick={() => pick(plan, s.id)}>Продлить</button>
              )}
              {(() => {
                const t = plans.find((x) => x.id === s.tid),
                  limit = Math.floor(
                    ((t?.prices.wallet || 0) * (100 - (t?.discount || 0))) /
                      100,
                  );
                if (
                  !s.auto_limit &&
                  (!limit || !usable || !canRenew || !s.link || !me.can_pay)
                )
                  return null;
                return (
                  <button
                    onClick={async () => {
                      if (
                        !s.auto_limit &&
                        !confirm(
                          "В последний час каждого срока с баланса будет списано до " +
                            money(limit, "RUB") +
                            " за " +
                            s.days +
                            " дн. Отключить можно здесь. Включить автопродление?",
                        )
                      )
                        return;
                      try {
                        await api("auto-renew/" + s.id, {
                          limit: s.auto_limit ? 0 : limit,
                          tid: s.tid,
                        });
                        await reload();
                      } catch (e) {
                        E(e.message);
                      }
                    }}
                  >
                    {s.auto_limit
                      ? "Отключить автопродление"
                      : "Включить автопродление"}
                  </button>
                );
              })()}
              <button onClick={() => run("sync")}>Обновить</button>
              {!mini && usable && (
                <a href="#connect" onClick={() => selectSub(s.id)}>
                  Инструкция
                </a>
              )}
            </div>
            {s.transition && usable && (
              <p>
                Переход на новую сеть. Обновите профиль в VPN-приложении по
                постоянной ссылке, затем нажмите «Проверить переход».{" "}
                {s.link
                  ? "Если подписка ещё не добавлена, импортируйте её на этом экране."
                  : "Если постоянной ссылки нет, воспользуйтесь приглашением."}
              </p>
            )}
            {s.transition && usable && (
              <div className="row">
                {!s.link && (
                  <button onClick={() => run("invite")}>Приглашение</button>
                )}
                <button onClick={() => run("confirm")}>
                  Проверить переход
                </button>
              </div>
            )}
            {usable && (
              <SubscriptionDevices
                sid={s.id}
                capacity={s.devices}
                endsAt={s.end * 1000 - me.clockOffset}
                transition={s.transition}
                auto={connecting}
                refreshKey={deviceRefresh[s.id] || 0}
                afterRemoval={reload}
              />
            )}
          </article>
        );
      })}
      {mini && !connecting && <div className="mini-restore">{restore}</div>}
    </>
  );
  const fundCheckout = () => {
    if (!quote || sending || me.can_pay === false) return;
    if (quote.intent) setFinish({ ...quote, name: choice.name });
    suggest(
      quote.rub ||
        Math.max(
          me.wallet.minimum || 10,
          Math.ceil((quote.amount - me.wallet.kopecks) / 100),
        ),
    );
    go("fund");
  };
  const body = () => {
    if (
      !me &&
      [
        "profile",
        "login",
        "history",
        "fund",
        "referral",
        "settings",
        "promo",
        "support",
        "subscriptions",
        "buy",
        "order",
      ].includes(page)
    )
      return login;
    switch (page) {
      case "home":
        if (mini)
          return (
            <MiniHome
              active={active}
              now={stamp}
              me={me}
              plans={available}
              pick={pick}
              connect={connect}
            />
          );
        return (
          <>
            {me && (
              <div className="account-strip">
                <Silver name="profile" />
                <span>
                  {me.user.name} ·{" "}
                  {((me.wallet?.kopecks || 0) / 100).toLocaleString("ru")} ₽
                </span>
                <a href="#fund">
                  <Plus /> Пополнить
                </a>
                <a href="#subscriptions">
                  Подписки · {active.length} <ChevronRight />
                </a>
              </div>
            )}
            <SiteHero
              bot={pub.bot}
              trial={trial}
              pick={pick}
              img={img}
              active={active.length > 0}
            />
            {cards}
            {features}
          </>
        );
      case "plans":
        return cards;
      case "about":
        return features;
      case "buy":
        if (!choice) return cards;
        return (
          <form
            className={mini ? "mini-checkout" : undefined}
            onSubmit={async (e) => {
              e.preventDefault();
              if (
                sending ||
                quote?.intent ||
                (method === "wallet" &&
                  (me.can_pay === false || quote?.amount > me.wallet.kopecks))
              )
                return;
              setSending(true);
              E("");
              try {
                const result = await api(
                  "order?preview=" + !quote,
                  checkoutData(),
                );
                if (!quote) Q(result);
                else {
                  S(result);
                  go("order");
                  if (!choice.trial) K("");
                  Q(null);
                  C(undefined);
                }
              } catch (e) {
                Q(null);
                E(e.message);
              } finally {
                setSending(false);
              }
            }}
          >
            {mini ? (
              <>
                <MiniCheckout
                  choice={choice}
                  quote={quote}
                  code={code}
                  sending={sending}
                  balance={me.wallet.kopecks}
                  canPay={me.can_pay !== false}
                  fund={fundCheckout}
                  setCode={(value) => {
                    K(value);
                    Q(null);
                    E("");
                  }}
                />
              </>
            ) : (
              <>
                <h2>
                  {choice.name} ·{" "}
                  {choice.days ? choice.days + " дн." : "Навсегда"}
                </h2>
                <p>Устройств: {choice.devices}</p>
                {!choice.trial && (
                  <>
                    <SiteMethods
                      prices={choice.prices}
                      discount={choice.discount}
                      method={method}
                      disabled={sending}
                      choose={(m) => {
                        F(m);
                        Q(null);
                        E("");
                      }}
                    />
                    <input
                      placeholder="Промокод"
                      maxLength={64}
                      disabled={sending}
                      value={code}
                      onChange={(e) => {
                        K(e.target.value);
                        Q(null);
                      }}
                    />
                  </>
                )}
                {method === "wallet" && (
                  <p>
                    Доступно: {(me.wallet.kopecks / 100).toLocaleString("ru")} ₽
                    · <a href="#fund">Пополнить баланс</a>
                  </p>
                )}
                {quote && (
                  <h3>
                    Итого · {money(quote.amount, quote.currency)}
                    {quote.extra > 0 && " · +" + daysText(quote.extra)}
                  </h3>
                )}
                {quote?.intent ||
                (method === "wallet" && quote?.amount > me.wallet.kopecks) ? (
                  <button
                    type="button"
                    className="primary"
                    disabled={sending}
                    onClick={fundCheckout}
                  >
                    {quote?.intent
                      ? "Пополнить на " + quote.rub + " ₽ и купить"
                      : "Пополнить баланс"}
                  </button>
                ) : (
                  <button className="primary" disabled={sending}>
                    {quote ? "Оформить заказ" : "Рассчитать стоимость"}
                  </button>
                )}
                <a href="#terms">Условия использования</a>
              </>
            )}
          </form>
        );
      case "order":
        if (!order?.ref)
          return <a href="#history">Открыть историю платежей →</a>;
        return (
          <article>
            {order?.number && <small>ЗАКАЗ № {order.number}</small>}
            <h2>
              {order?.status === "issued"
                ? "Подписка активирована"
                : labels[order?.status] || "Проверяем заказ…"}
            </h2>
            {order?.name && (
              <h3>
                {order.name} · {money(order.amount, order.currency)}
              </h3>
            )}
            {labels[order?.method] && <p>{labels[order.method]}</p>}
            {order?.deposit > 0 && (
              <p>
                {order.status === "credited" ? "Зачислено" : "На баланс"} ·{" "}
                {rub(order.deposit)}
              </p>
            )}
            {order?.status === "credited" && (
              <>
                <p>Баланс · {rub(me.wallet.kopecks)}</p>
                <PurchaseProgress
                  purchase={order.purchase}
                  openOrder={openOrder}
                />
                {!order.purchase && (
                  <a className="primary" href="#plans">
                    Выбрать тариф <ArrowRight />
                  </a>
                )}
              </>
            )}
            {order?.status === "pending" && (
              <p>
                {order.expires * 1000 < Date.now()
                  ? "Время оплаты истекло. Проверяем итоговый статус."
                  : order.url
                    ? "Счёт доступен до " +
                      new Date(order.expires * 1000).toLocaleTimeString("ru")
                    : "Готовим счёт. Статус обновится автоматически."}
              </p>
            )}
            {order?.status === "paid" && (
              <p>
                Платёж получен. Повторно оплачивать заказ не нужно. После
                активации вы получите сообщение в Telegram.
              </p>
            )}
            {order?.status === "issued" && (
              <button className="primary" onClick={() => connect(order.issued)}>
                Подключить устройство
                <ArrowRight />
              </button>
            )}
            {order?.url &&
              order.status === "pending" &&
              order.expires > stamp && (
                <button
                  className="primary"
                  onClick={() => {
                    try {
                      payInvoice(order.url, order.method);
                    } catch (e) {
                      E(e.message || "Не удалось открыть счёт");
                    }
                  }}
                >
                  Перейти к оплате
                </button>
              )}
            {order?.status && order.status !== "issued" && (
              <a href="#support">
                Помощь с заказом <ChevronRight />
              </a>
            )}
            <a href="#subscriptions">
              Мои подписки <ChevronRight />
            </a>
          </article>
        );
      case "fund":
        return (
          <Funding
            me={me}
            finish={finish}
            suggested={suggested}
            cancelFinish={() => setFinish(null)}
            reload={reload}
            openOrder={openOrder}
          />
        );
      case "profile":
        if (mini)
          return (
            <MiniProfile me={me}>
              <Wallet me={me} reload={reload} openFund={() => go("fund")} />
            </MiniProfile>
          );
        return (
          <article>
            <small>
              ID {me.user.tg} · С {dt(me.user.created)} · Аккаунт активен
            </small>
            <h2>{me.user.name}</h2>
            <Wallet me={me} reload={reload} openFund={() => go("fund")} />
            <p>
              Активных подписок: {active.length} · Бонусы: {me.user.bonus}
            </p>
            <div className="gridLinks">
              <Links
                items={[
                  "subscriptions",
                  "plans",
                  "history",
                  "referral",
                  "promo",
                  "support",
                  "settings",
                  "news",
                ]}
              />
            </div>
            {!mini && <button onClick={logout}>Выйти</button>}
          </article>
        );
      case "history":
        return me.orders.length ? (
          me.orders.map((o) => (
            <button
              className="mini-order"
              key={o.id}
              onClick={() => {
                S(o);
                go("order");
              }}
            >
              #{o.id} · {dt(o.created)} · {money(o.amount, o.currency)} ·{" "}
              {labels[o.status]} <ChevronRight />
            </button>
          ))
        ) : (
          <article className="mini-empty">
            <h2>Покупок пока нет</h2>
            <a href="#plans" className="primary">
              Выбрать тариф
              <ArrowRight />
            </a>
          </article>
        );
      case "subscriptions":
        return subscriptions;
      case "connect":
        return (
          <>
            {me && subscriptions}
            {instruction}
          </>
        );
      case "support":
        return (
          <>
            <Ticket i={0} reload={reload} />
            {me.tickets.map((t) => (
              <details key={t.id}>
                <summary>
                  #{t.id} · {t.category} · {t.closed ? "Закрыто" : "Открыто"}
                </summary>
                <Ticket
                  i={t.id}
                  reload={reload}
                  closed={t.closed}
                  canClose={me.referral?.ticket !== t.id}
                />
              </details>
            ))}
          </>
        );
      case "referral":
        return <Referral me={me} reload={reload} go={go} copy={copy} />;
      case "promo":
        return (
          <article>
            <p>
              Введите промокод и выберите тариф. До подтверждения заказа вы
              увидите итоговую стоимость.
            </p>
            {!!me.codes.length && (
              <div className="row">
                {me.codes.map((item) => (
                  <button
                    key={item}
                    onClick={() => {
                      K(item);
                      Q(null);
                    }}
                  >
                    {item}
                  </button>
                ))}
              </div>
            )}
            <input
              maxLength={64}
              placeholder="Промокод"
              value={code}
              onChange={(e) => {
                K(e.target.value);
                Q(null);
              }}
            />
            <a className="primary" href="#plans">
              Выбрать тариф <ArrowRight />
            </a>
          </article>
        );
      case "settings":
        return (
          <>
            <article>
              <h3>Уведомления</h3>
              <div className="alert-settings">
                {[
                  [
                    "alerts",
                    "Срок подписки",
                    "Напоминания о продлении и окончании доступа",
                  ],
                  [
                    "traffic_alerts",
                    "Остаток ГБ",
                    "Когда заканчивается трафик для белых списков",
                  ],
                  [
                    "access_alerts",
                    "Проблемы подключения",
                    "Если приложение не смогло обновить подписку",
                  ],
                  [
                    "marketing",
                    "Новости и предложения",
                    "Обновления и акции SbaVPN",
                  ],
                ].map(([k, title, detail]) => (
                  <button
                    key={k}
                    role="switch"
                    aria-label={title}
                    aria-checked={!!me.user[k]}
                    disabled={sending}
                    onClick={async () => {
                      setSending(true);
                      try {
                        await api("preferences?" + k + "=" + !me.user[k], {});
                        await reload();
                        tg()?.HapticFeedback?.selectionChanged();
                      } catch (e) {
                        E(e.message);
                      } finally {
                        setSending(false);
                      }
                    }}
                  >
                    <span>
                      {title}
                      <small>{detail}</small>
                    </span>
                    <i aria-hidden="true" />
                  </button>
                ))}
              </div>
              <p>
                Подтверждения платежей и ответы поддержки приходят отдельно.
              </p>
            </article>
            <SessionList />
          </>
        );
      case "server":
        return (
          <article>
            {network
              ? network.available
                ? "Доступно серверов: " +
                  network.servers_up +
                  " / " +
                  network.servers_total
                : "Нет данных"
              : "Загрузка…"}
          </article>
        );
      case "contacts":
        return (
          <article>
            <a href={"https://t.me/" + (pub.support || pub.bot)}>
              Telegram · @{pub.support || pub.bot}
            </a>
            <p>{content.contacts}</p>
          </article>
        );
      case "faq":
        return (
          <>
            <details>
              <summary>Как войти?</summary>Отправьте /login боту и введите код
              на сайте.
            </details>
            <details>
              <summary>Где найти ссылку?</summary>Откройте «Подписки» после
              активации заказа.
            </details>
            <details>
              <summary>
                Что делать, если оплата прошла, но подписки нет?
              </summary>
              Проверьте историю платежей. Сообщите номер заказа поддержке, не
              оплачивайте его повторно.
            </details>
          </>
        );
      default:
        return (
          <article>
            <p>{content[page] || "Информация ещё не опубликована."}</p>
          </article>
        );
    }
  };
  if (mini) {
    const title =
      page === "buy"
        ? choice
          ? choice.renew
            ? "Продление"
            : "Оформление"
          : titles.plans
        : titles[page];
    const art =
      page === "buy" && !choice?.renew ? (choice ? "buy" : "plans") : banner;
    return (
      <div className="mini">
        {toast}
        <MiniFrame
          page={page}
          title={title}
          banner={pub.images[art] ? img(art) : undefined}
          me={me}
          go={go}
        >
          {body()}
        </MiniFrame>
      </div>
    );
  }
  return (
    <div className="site" data-page={page}>
      {toast}
      <main>
        <header>
          {brand}
          <nav
            className={open ? "show" : ""}
            aria-label="Разделы сайта"
            onClick={() => O(false)}
          >
            <Links items={["about", "plans", "connect", "faq", "support"]} />
          </nav>
          <a className="pill" href="#profile">
            <User /> Кабинет
          </a>
          <button
            className="hamb"
            aria-label="Меню"
            aria-expanded={open}
            onClick={() => O(!open)}
          >
            {open ? <X /> : <Menu />}
          </button>
        </header>
        <div key={page} className="enter">
          {page !== "home" && (
            <>
              {pub.images[banner] && (
                <img className="banner" src={img(banner)} />
              )}
              {page !== "plans" && <h2>{titles[page]}</h2>}
            </>
          )}
          {body()}
        </div>
        <footer>
          {brand}
          <Links items={["contacts", "privacy", "terms", "refund", "news"]} />
        </footer>
      </main>
    </div>
  );
}
function mount() {
  createRoot(document.getElementById("root")!).render(<App />);
}
if (mini) {
  const s = document.createElement("script");
  s.src = "https://telegram.org/js/telegram-web-app.js";
  s.onload = mount;
  s.onerror = mount;
  document.head.appendChild(s);
} else mount();
