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
  Globe,
  Clock,
  Headphones,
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
  money,
  currency,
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
  return /Android TV|\bSmartTV\b|\bBRAVIA\b|\bAFT[A-Z0-9]*\b|GoogleTV|Google TV/i.test(a)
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
        Запросите код командой /login в{" "}
        <a
          className="underline"
          target="_blank"
          rel="noreferrer"
          href={"https://t.me/" + pub.bot}
        >
          @{pub.bot}
        </a>
        . Он действует 2 минуты.
      </p>
      <input
        required
        name="data"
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
function Wallet({
  me,
  reload,
  openOrder,
}: {
  me: any;
  reload: () => unknown;
  openOrder?: (o: any) => void;
}) {
  const [rub, setRub] = useState(
    String(me.suggested || me.wallet.minimum || 10),
  );
  const [provider, setProvider] = useState("");
  const [bill, setBill] = useState<any>(null);
  const [error, setError] = useState("");

  const [sending, setSending] = useState(false);
  const w = me.wallet;
  const pending = me.topups.find((t) => t.status === "pending");
  return (
    <section className="wallet">
      {me.finish && (
        <p>
          После зачисления автоматически спишем {money(me.finish.amount, "RUB")}{" "}
          за «{me.finish.name}». Остаток сохранится на балансе.{" "}
          <button onClick={me.cancelFinish}>Только пополнить</button>
        </p>
      )}
      <small>БАЛАНС</small>
      <h2>{(w.kopecks / 100).toLocaleString("ru")} ₽</h2>
      <button onClick={reload}>Обновить данные</button>
      {!!me.credits && <p>Для покупок в боте · {me.credits} ед. SbaVPN</p>}
      {openOrder && (me.can_pay ?? !mini) && (
        <details>
          <summary>Пополнить онлайн</summary>
          {!me.funding?.length && (
            <p>Пока нет доступных онлайн-касс. Обратитесь в поддержку.</p>
          )}
          <form
            onSubmit={async (e) => {
              e.preventDefault();
              if (sending) return;
              setSending(true);
              setError("");
              try {
                const response = await api("funding", {
                  intent: me.finish?.intent || "",
                  rub: Number(rub),
                  method: provider,
                  quote: bill?.quote || "",
                });
                if (response.ref) openOrder(response);
                else setBill(response);
              } catch (err) {
                setError((err as Error).message);
                setBill(null);
              } finally {
                setSending(false);
              }
            }}
          >
            <div className="fund-presets">
              {[...new Set([w.minimum || 10, 100, 300, 500])]
                .filter((x) => x >= (w.minimum || 10))
                .map((x) => (
                  <button
                    type="button"
                    disabled={sending}
                    key={x}
                    aria-pressed={rub === String(x)}
                    onClick={() => {
                      setRub(String(x));
                      setBill(null);
                      setError("");
                    }}
                  >
                    {x} ₽
                  </button>
                ))}
            </div>
            <label>
              Зачислить на баланс, ₽
              <input
                type="number"
                min={w.minimum || 10}
                max="100000"
                required
                disabled={sending}
                value={rub}
                onChange={(e) => {
                  setRub(e.target.value);
                  setBill(null);
                  setError("");
                }}
              />
            </label>
            {[
              "xrocket",
              "usdt",
              "ton",
              "lave",
              ...(me.funding?.includes("stars") ? ["stars"] : []),
            ].map((m: string) => (
              <button
                type="button"
                disabled={sending || !me.funding?.includes(m)}
                key={m}
                aria-pressed={provider === m}
                className={provider === m ? "primary" : ""}
                onClick={() => {
                  setProvider(m);
                  setBill(null);
                  setError("");
                }}
              >
                {labels[m]}
                {!me.funding?.includes(m) && " · недоступно"}
              </button>
            ))}
            {bill && (
              <p>
                К оплате {money(bill.amount, bill.currency)} · зачислим{" "}
                {bill.deposit ? money(bill.deposit, "RUB") : rub + " ₽"}
              </p>
            )}
            {error && <p role="alert">{error}</p>}
            <button type="submit" disabled={sending || !provider}>
              {sending
                ? "Подождите…"
                : bill
                  ? "Перейти к оплате"
                  : "Рассчитать сумму"}
            </button>
          </form>
        </details>
      )}
      {!mini && !me.sbp_enabled && <p>СБП · недоступно</p>}
      {(me.sbp_enabled || pending) && (
        <details open={!!pending}>
          <summary>
            {pending?.method === "crypto"
              ? "Заявка на криптооплату"
              : "Пополнить через СБП"}
          </summary>
          {pending ? (
            <>
              <h3>
                Заявка №{pending.id} · {money(pending.amount, "RUB")}
              </h3>
              {pending.url ? (
                <a className="primary" href={pending.url}>
                  Оплатить счёт
                </a>
              ) : (
                <p>
                  {me.sbp ||
                    "Ожидаем ссылку от администратора. Обновите данные, чтобы проверить статус."}
                </p>
              )}
              <p>
                Уже оплатили? Дождитесь сверки, не переводите деньги повторно.
              </p>
              <button
                onClick={async () => {
                  if (
                    confirm(
                      "Отменить неоплаченную заявку? Если вы уже перевели деньги, дождитесь проверки.",
                    )
                  ) {
                    try {
                      await api("topups/" + pending.id + "/cancel", {});
                      await reload();
                    } catch (e) {
                      alert(e.message);
                    }
                  }
                }}
              >
                Отменить заявку
              </button>
              <a href="#support">Сообщить о проблеме →</a>
            </>
          ) : (
            <form
              onSubmit={async (e) => {
                e.preventDefault();
                if (sending) return;
                const value = String(new FormData(e.currentTarget).get("rub"))
                  .trim()
                  .replace(",", ".");
                const [rub, kop = ""] = value.split(".");
                const amount = Number(rub) * 100 + Number(kop.padEnd(2, "0"));
                if (
                  !/^\d{1,6}(\.\d{1,2})?$/.test(value) ||
                  amount < (w.minimum || 10) * 100 ||
                  amount > 10000000
                )
                  return alert(`Введите от ${w.minimum || 10} до 100 000 ₽`);
                setSending(true);
                try {
                  await api("topups", {
                    amount,
                    intent: me.finish?.intent || "",
                  });
                  await reload();
                } finally {
                  setSending(false);
                }
              }}
            >
              <label>
                Сумма в рублях
                <input
                  required
                  inputMode="decimal"
                  name="rub"
                  defaultValue={me.suggested}
                  placeholder="Например, 250,50"
                />
              </label>
              <p>
                Администратор пришлёт ссылку на оплату. Зачисление вручную после
                проверки перевода.
              </p>
              <button className="primary" disabled={sending}>
                Оставить заявку
              </button>
            </form>
          )}
        </details>
      )}
      {me.topups.length > 0 && (
        <details>
          <summary>История пополнений</summary>
          {me.topups.map((t) => (
            <p key={t.id}>
              №{t.id} · {dt(t.created)} · {money(t.amount, "RUB")} ·{" "}
              {
                {
                  pending: "На проверке",
                  approved: "Зачислено",
                  rejected: "Отклонено",
                  cancelled: "Отменено",
                  expired: "Истекла",
                }[t.status]
              }{" "}
              {t.comment}
            </p>
          ))}
        </details>
      )}
    </section>
  );
}
type LinkedDevice = {
  id: number;
  name: string;
  os?: string | null;
  model?: string | null;
  last_seen?: string | null;
};

function subscriptionExpired(s: { status: string; end: number; days: number }) {
  return (
    s.status === "expired" ||
    (s.status === "active" && s.days > 0 && s.end > 0 && s.end <= Date.now() / 1000)
  );
}

const deviceListMaxAge = 5 * 60 * 1000;

function SubscriptionDevices({
  sid, capacity, end, auto, transition, refreshKey,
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
        freshUntil: Math.min(Date.now() + deviceListMaxAge, end * 1000),
      });
    } catch (e) {
      if (request.current === next) setError(e.message);
    } finally {
      if (request.current === next) setBusy(false);
    }
  }, [sid, capacity, end, transition, refreshKey]);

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
      setReading((old) => old?.freshUntil ? { ...old, freshUntil: 0 } : old);
    }
    return () => {
      request.current++;
    };
  }, [auto, refreshKey, refresh]);

  async function remove(d: LinkedDevice) {
    if (
      busy ||
      !confirm(
        `Отключить «${d.name}» и освободить место для другого устройства?`,
      )
    )
      return;
    const next = ++request.current;
    setBusy(true);
    setError("");
    try {
      await api(`sub/${sid}/remove?device=${d.id}`, {});
      if (request.current !== next) return;
      // Only a new provider list can confirm the resulting occupancy.
      await refresh();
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
    end > Date.now() / 1000;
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
                  disabled={!current}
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
      <div className="connect-app-choice" role="group" aria-label="VPN-приложение">
        {(Object.keys(connectApps) as (keyof typeof connectApps)[]).map((name) => (
          <button
            key={name}
            type="button"
            aria-pressed={app === name}
            onClick={() => choose(name)}
          >
            {name}
            {connectApps[name].note && <small>{connectApps[name].note}</small>}
          </button>
        ))}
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
          {app === "v2RayTun" ? "Сайт v2RayTun" : "Скачать " + app} <ArrowUpRight />
        </a>
        {guide && (
          <a className="connect-install" href={guide} rel="noreferrer" target="_blank">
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
  useEffect(() => {
    if (location.hash !== "#profile") setFinish(null);
  }, [location.hash]);
  const [suggested, suggest] = useState<number>();
  const [duration, Duration] = useState(0),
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
  const banner =
    page === "order"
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
  const reload = async () => {
    const id = ++lastLoad.current;
    const profile = await api("me");
    if (id === lastLoad.current) M(profile);
  };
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
      if (["pending", "paid"].includes(next.status))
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
    active = subs.filter(
      (s) => s.status === "active" && s.end > Date.now() / 1000,
    ),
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
  const cards = mini ? (
    <MiniPlans
      plans={available}
      pick={pick}
      selected={term}
      change={setTerm}
      category={category}
      showAll={() => setCategory(null)}
    />
  ) : (
    <>
      {plans.length > 1 && (
        <div className="row">
          <select
            aria-label="Срок"
            value={duration}
            onChange={(e) => {
              Duration(+e.target.value);
              Seats(0);
            }}
          >
            <option value="0">Любой срок</option>
            {Array.from(new Set<number>(plans.map((t) => t.days || -1)))
              .sort((a, b) => a - b)
              .map((n) => (
                <option key={n} value={n}>
                  {n === -1 ? "Навсегда" : n + " дн."}
                </option>
              ))}
          </select>
          {duration !== -1 && (
            <select
              aria-label="Количество устройств"
              value={seats}
              onChange={(e) => Seats(+e.target.value)}
            >
              <option value="0">Все устройства</option>
              {Array.from(
                new Set<number>(
                  plans
                    .filter((t) => !duration || duration === (t.days || -1))
                    .map((t) => t.devices),
                ),
              ).map((n) => (
                <option key={n} value={n}>
                  {n} устр.
                </option>
              ))}
            </select>
          )}
        </div>
      )}
      <div className="cards">
        {plans
          .filter(
            (t) =>
              (!duration || duration === (t.days || -1)) &&
              (!seats || seats === t.devices),
          )
          .map((t) => {
            const m = siteMethods(t.prices)[0];
            return (
              <article key={t.id} className="offer">
                <Silver
                  name={
                    t.trial
                      ? "referral"
                      : !t.days
                        ? "infinity"
                        : t.devices >= 10
                          ? "plans"
                          : t.devices >= 5
                            ? "bolt"
                            : "layers"
                  }
                />
                <small>
                  {t.days ? t.days + " ДНЕЙ" : "НАВСЕГДА"} · {t.devices} УСТР.
                </small>
                <h2>{t.name}</h2>
                <p>{t.description}</p>
                {!!t.traffic && <p>Белые списки · {trafficText(t.traffic)}</p>}
                <h3>
                  {t.trial
                    ? "Пробный период"
                    : m
                      ? money(
                          Math.floor((t.prices[m] * (100 - t.discount)) / 100),
                          currency[m],
                        )
                      : "Оплата недоступна"}
                </h3>
                {!t.trial && m && (
                  <p className="site-hint">
                    {siteMethods(t.prices)
                      .map((key) => labels[key].split(" · ")[0])
                      .join(" / ")}
                  </p>
                )}
                {(t.trial || m) && (
                  <button className="primary" onClick={() => pick(t)}>
                    Выбрать <ArrowUpRight />
                  </button>
                )}
              </article>
            );
          })}
        {!plans.length && <p>Пока нет доступных тарифов.</p>}
      </div>
    </>
  );
  const features = (
    <div className="cards">
      {[
        [
          Globe,
          "Состояние сети",
          "Смотрите доступность серверов перед подключением.",
          "server",
        ],
        [
          Clock,
          "Контроль срока",
          "Заранее узнавайте об окончании подписки.",
          "settings",
        ],
        [
          Headphones,
          "Помощь с настройкой",
          "Задавайте вопросы и следите за ответами в кабинете.",
          "support",
        ],
      ].map(([Icon, name, description, target]: any) => (
        <article key={name}>
          <Icon size={28} />
          <h3>{name}</h3>
          <p>{description}</p>
          <a href={"#" + target}>
            Открыть <ChevronRight />
          </a>
        </article>
      ))}
    </div>
  );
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
        Если предпочитаете INCY или v2RayTun, откройте «Подписки» →
        «Подключить VPN» и выберите приложение. После импорта обновите список
        в разделе «Устройства».
      </p>
      <a href="#support">Помощь с настройкой →</a>
    </article>
  );
  const connecting = page === "connect";
  const selected =
    connecting && selectedSub ? subs.find((s) => s.id === selectedSub) : null;
  const expiredTarget = !!selected && subscriptionExpired(selected);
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
                Откройте «Мои подписки», чтобы продлить доступ или выбрать другой тариф.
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
              {subscriptionExpired(s)
                ? labels.expired
                : labels[s.status] || s.status}{" "}
              · №{s.id}
            </small>
            <h2>{s.name}</h2>
            <p>
              {!s.days
                ? "Без срока окончания"
                : dt(s.created) +
                  " — " +
                  dt(s.end) +
                  " · " +
                  daysText(
                    Math.max(0, Math.ceil((s.end - Date.now() / 1000) / 86400)),
                  )}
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
            {mini &&
              !connecting &&
              (s.link || s.transition) &&
              s.status === "active" &&
              s.end > Date.now() / 1000 && (
                <button className="primary" onClick={() => connect(s.id)}>
                  <Silver name="connect" />
                  {s.transition ? "Завершить переход" : "Подключить VPN"}
                  <ArrowRight />
                </button>
              )}
            {s.link &&
              !s.trial &&
              !s.transition &&
              s.traffic > 0 &&
              s.status === "active" &&
              s.end > Date.now() / 1000 && (
                <Traffic sid={s.id} reload={reload} />
              )}
            {s.link && connecting && (
              <ConnectApps key={s.id} link={s.link} guide={s.connect_page} />
            )}
            {s.link && !mini && !connecting && (
              <button className="primary" onClick={() => connect(s.id)}>
                <Silver name="connect" /> Подключить VPN <ArrowRight />
              </button>
            )}
            <div className="row">
              {!!s.days &&
                (!mini || available.some((t) => t.id === s.tid)) &&
                !s.trial &&
                !s.transition &&
                s.status !== "frozen" && (
                  <button
                    onClick={() =>
                      pick(
                        plans.find((t) => t.id === s.tid),
                        s.id,
                      )
                    }
                  >
                    Продлить
                  </button>
                )}
              {(() => {
                const t = plans.find((x) => x.id === s.tid),
                  limit = Math.floor(
                    ((t?.prices.wallet || 0) * (100 - (t?.discount || 0))) /
                      100,
                  );
                if (
                  !s.auto_limit &&
                  (!limit || !s.days || s.trial || !s.link || !me.can_pay)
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
              {!mini && <a href="#connect">Инструкция</a>}
            </div>
            {s.transition && (
              <p>
                Переход на новую сеть. Обновите профиль в VPN-приложении по
                постоянной ссылке, затем нажмите «Проверить переход».{' '}
                {s.link
                  ? "Если подписка ещё не добавлена, импортируйте её на этом экране."
                  : "Если постоянной ссылки нет, воспользуйтесь приглашением."}
              </p>
            )}
            {s.transition && s.status === "active" && (
              <div className="row">
                {!s.link && (
                  <button onClick={() => run("invite")}>Приглашение</button>
                )}
                <button onClick={() => run("confirm")}>
                  Проверить переход
                </button>
              </div>
            )}
            {s.status === "active" && s.end > Date.now() / 1000 && (
              <SubscriptionDevices
                sid={s.id}
                capacity={s.devices}
                end={s.end}
                transition={s.transition}
                auto={connecting}
                refreshKey={deviceRefresh[s.id] || 0}
              />
            )}
          </article>
        );
      })}
      {mini && !connecting && <div className="mini-restore">{restore}</div>}
    </>
  );
  const body = () => {
    if (
      !me &&
      [
        "profile",
        "login",
        "history",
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
                <a href="#subscriptions">
                  Подписки · {active.length} <ChevronRight />
                </a>
              </div>
            )}
            <section className="hero">
              <div>
                <small>SBAVPN &nbsp; / &nbsp; VPN-СЕРВИС</small>
                <h1>
                  Ваш VPN.
                  <br />
                  <span>Ваши правила.</span>
                </h1>
                <p>
                  Выберите срок и количество устройств. Управляйте подпиской на
                  сайте и в Telegram с одного аккаунта.
                </p>
                <div className="row">
                  <a
                    className="primary"
                    href={active.length ? "#subscriptions" : "#plans"}
                  >
                    {active.length ? "Мои подписки" : "Выбрать тариф"}{" "}
                    <ArrowUpRight />
                  </a>
                  <a href="#connect">
                    Как подключиться <ArrowRight />
                  </a>
                </div>
              </div>
              <div className="metal">
                <img src={img("orbit")} />
                <img src={img("logo")} />
              </div>
            </section>
            {features}
            <h2>Тарифы</h2>
            {cards}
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
              if (sending) return;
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
            {quote?.intent && (
              <button
                type="button"
                className="primary"
                onClick={() => {
                  setFinish({ ...quote, name: choice.name });
                  suggest(quote.rub);
                  go("profile");
                }}
              >
                Пополнить на {quote.rub} ₽ и купить
              </button>
            )}
            {mini ? (
              <>
                {choice.prices.wallet && !choice.trial && (
                  <>
                    <p>
                      Баланс ·{" "}
                      {money(me.wallet.kopecks, "RUB").replace(
                        "Бесплатно",
                        "0 ₽",
                      )}
                    </p>
                    {me.can_pay === false && (
                      <p>Покупка с рублёвого баланса в Mini App отключена.</p>
                    )}
                    {quote?.amount > me.wallet.kopecks && (
                      <button
                        type="button"
                        onClick={() => {
                          suggest(
                            Math.max(
                              me.wallet.minimum || 10,
                              Math.ceil(
                                (quote.amount - me.wallet.kopecks) / 100,
                              ),
                            ),
                          );
                          go("profile");
                        }}
                      >
                        Пополнить баланс
                      </button>
                    )}
                    <button type="button" onClick={() => go("plans")}>
                      Вернуться к тарифам
                    </button>
                  </>
                )}
                <MiniCheckout
                  choice={choice}
                  quote={quote}
                  code={code}
                  sending={sending}
                  insufficient={
                    !!choice.prices.wallet &&
                    (me.can_pay === false || quote?.amount > me.wallet.kopecks)
                  }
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
                    · <a href="#profile">Пополнить баланс</a>
                  </p>
                )}
                {quote && (
                  <h3>
                    Итого · {money(quote.amount, quote.currency)}
                    {quote.extra > 0 && " · +" + daysText(quote.extra)}
                  </h3>
                )}
                <button className="primary" disabled={sending}>
                  {quote ? "Оформить заказ" : "Рассчитать стоимость"}
                </button>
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
            {!mini && labels[order?.method] && <p>{labels[order.method]}</p>}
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
            {order?.url && (
              <button
                className="primary"
                onClick={() =>
                  mini && order.method === "stars"
                    ? tg().openInvoice(order.url)
                    : location.assign(order.url)
                }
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
      case "profile":
        if (mini)
          return (
            <MiniProfile me={me}>
              <Wallet
                me={{
                  ...me,
                  suggested,
                  finish,
                  cancelFinish: () => setFinish(null),
                }}
                reload={reload}
                openOrder={(o) => {
                  S(o);
                  go("order");
                }}
              />
            </MiniProfile>
          );
        return (
          <article>
            <small>
              ID {me.user.tg} · С {dt(me.user.created)} · Аккаунт активен
            </small>
            <h2>{me.user.name}</h2>
            <Wallet
              me={{
                ...me,
                suggested,
                finish,
                cancelFinish: () => setFinish(null),
              }}
              reload={reload}
              openOrder={(o) => {
                S(o);
                go("order");
              }}
            />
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
              {["alerts", "marketing"].map((k) => (
                <button
                  key={k}
                  onClick={async () => {
                    const v = { ...me.user, [k]: !me.user[k] };
                    await api(
                      "preferences?alerts=" +
                        v.alerts +
                        "&marketing=" +
                        v.marketing,
                      {},
                    );
                    await reload();
                  }}
                >
                  {k === "alerts"
                    ? "Напоминания о сроке"
                    : "Рекламные сообщения"}{" "}
                  · {me.user[k] ? "Вкл" : "Выкл"}
                </button>
              ))}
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
    <div>
      {toast}
      <main>
        <header>
          {brand}
          <nav className={open ? "show" : ""}>
            <Links items={["about", "plans", "connect", "faq", "support"]} />
          </nav>
          <a className="pill" href="#profile">
            <User /> Кабинет
          </a>
          <button className="hamb" onClick={() => O(!open)}>
            {open ? <X /> : <Menu />}
          </button>
        </header>
        <div key={page} className="enter">
          {page !== "home" && (
            <>
              {pub.images[banner] && (
                <img className="banner" src={img(banner)} />
              )}
              <h2>{titles[page]}</h2>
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
