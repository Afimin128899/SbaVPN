import { ChannelPost } from "./ChannelPost";
import React, { useEffect, useState } from "react";
import { api, labels } from "./shared";
import { SitePaymentSetup } from "./sitePayments";
const actions = {
  import: ["Импортировать тарифы", {}],
  tariffs: [
    "Тариф",
    {
      name: "",
      description: "",
      plan: "",
      days: 30,
      devices: 1,
      cost: 0,
      traffic: 0,
      prices: {},
      enabled: false,
      discount: 0,
      trial: false,
      position: 0,
    },
  ],
  promo_codes: [
    "Промокод",
    {
      code: "",
      percent: 0,
      fixed: 0,
      currency: "",
      extra: 0,
      quota: 1,
      expires: 0,
      tid: null,
      uid: null,
      public: false,
      enabled: true,
    },
  ],
  provider: ["Платёжный метод", { name: "stars", enabled: false }],
  referral: [
    "Реферальные условия",
    {
      percent: 0,
      currency: "RUB",
      fixed: 0,
      first: 0,
      renew: 0,
      hold: 0,
      minimum: 0,
      limit: 0,
    },
  ],
  rates: ["Курсы за доллар", {}],
  content: [
    "Публикации",
    {
      news: "",
      contacts: "",
      terms: "",
      privacy: "",
      refund: "",
      Android: "",
      iOS: "",
      Windows: "",
      macOS: "",
      Linux: "",
      "Android TV": "",
    },
  ],
  image: ["Изображение", { section: "home", file: "home.png" }],
  broadcast: [
    "Рассылка",
    { body: "", segment: "all", send_at: 0, image: "", button: "", url: "" },
  ],
  cancel: ["Отменить рассылку", {}],
  block: ["Блокировка", {}],
  unblock: ["Разблокировка", {}],
  credit: ["Бонусы", { amount: 0 }],
  grant: ["Выдача по ID пользователя", { tid: 0, renew: null }],
  notify: ["Сообщение", { body: "" }],
  freeze: ["Заморозить", {}],
  unfreeze: ["Разморозить", {}],
  sync: ["Синхронизация", {}],
  admin: ["Администратор", { role_id: 1, enabled: false }],
  retry: ["Повтор задачи", {}],
};
const sections = {
  users: "Пользователи",
  subscriptions: "Подписки",
  tariffs: "Тарифы",
  orders: "Заказы",
  payments: "Платежи",
  payment_events: "События оплаты",
  payment_providers: "Способы оплаты",
  sbp_requests: "Заявки СБП",
  wallet_entries: "Операции с балансом",
  referrals: "Рефералы",
  referral_rewards: "Вознаграждения",
  promo_codes: "Промокоды",
  promo_activations: "Активации промокодов",
  balance_transactions: "Бонусы",
  support_tickets: "Поддержка",
  broadcasts: "Рассылки",
  broadcast_deliveries: "Доставка рассылок",
  admins: "Администраторы",
  admin_roles: "Роли",
  audit_logs: "Журнал действий",
  api_logs: "Ошибки API",
  settings: "Настройки",
  assets: "Баннеры",
  background_jobs: "Фоновые задачи",
};
const requested = new URLSearchParams(location.search).get("section") || "";
const initialSection = Object.hasOwn(sections, requested)
  ? requested
  : "support_tickets";
const defaults = {
  tariffs: "tariffs",
  promo_codes: "promo_codes",
  settings: "content",
  payment_providers: "provider",
  referrals: "referral",
  assets: "image",
  admins: "admin",
  subscriptions: "sync",
  users: "notify",
  broadcasts: "broadcast",
  background_jobs: "retry",
};
export function Panel({ Ticket }) {
  const [sbp, selectSbp] = useState<any>();
  const [stats, S] = useState<any>(),
    [name, N] = useState(initialSection),
    [q, Q] = useState(""),
    [page, P] = useState(0),
    [list, L] = useState<any[]>([]),
    [sort, R] = useState("id"),
    [asc, H] = useState(false),
    [op, O] = useState("import"),
    [id, I] = useState(0),
    [data, D] = useState("{}"),
    [ticket, T] = useState<any>(),
    [status, F] = useState(requested === "sbp_requests" ? "pending" : ""),
    [uid, U] = useState(""),
    [preview, V] = useState<any>();
  const load = async () =>
    L(
      await api(
        "admin/" +
          name +
          "?" +
          new URLSearchParams({
            q,
            page: String(page),
            sort,
            asc: String(asc),
            status,
            uid: uid || "0",
          }),
      ),
    );
  const dashboard = () =>
    api("admin/dashboard")
      .then(S)
      .catch(() => S({ resources: ["support_tickets"] }));
  useEffect(() => {
    dashboard();
    if (defaults[initialSection]) choose(defaults[initialSection]);
  }, []);
  useEffect(() => {
    if (!stats || !requested) return;
    if (!stats.resources?.includes(initialSection)) N("support_tickets");
    const id =
      requested === "channel"
        ? "channel"
        : requested === "backup"
          ? "backup"
          : requested === "payment_providers"
            ? "providers"
            : "records";
    const target = document.getElementById(id);
    target?.querySelector("details")?.setAttribute("open", "");
    target?.scrollIntoView();
  }, [!!stats]);
  useEffect(() => {
    load();
  }, [name, page, sort, asc, status]);
  function choose(k, i = 0, v = actions[k][1]) {
    O(k);
    I(i);
    D(JSON.stringify(v, null, 2));
    V(null);
  }
  function exportData() {
    const a = document.createElement("a");
    a.href = URL.createObjectURL(
      new Blob([JSON.stringify({ stats, list }, null, 2)], {
        type: "application/json",
      }),
    );
    a.download = name + ".json";
    a.click();
    URL.revokeObjectURL(a.href);
  }
  return (
    <>
      <h2>Управление</h2>
      {stats?.today && (
        <section>
          <h3>Сегодня · МСК</h3>
          <div className="cards">
            {Object.entries({
              "Пробных активаций": stats.today.activated,
              "Оплаченных заказов": stats.today.purchases,
              Покупателей: stats.today.buyers,
              Продлений: stats.today.renewals,
              "Подарков куплено": stats.today.gifts,
              Регистраций: stats.today.joined,
              "Сумма оплат": stats.today.revenue.join(" · ") || "0",
            }).map(([label, value]) => (
              <article key={label}>
                <small>{label}</small>
                <h3>{String(value)}</h3>
              </article>
            ))}
          </div>
          <h3>Подписки сейчас</h3>
          <div className="cards">
            {Object.entries({
              "Активные без пробных": stats.today.regular,
              "Активные пробные": stats.today.trials,
              Подписчиков: stats.today.subscribers,
              "Истекут за 24 ч": stats.today.ending,
              Заморожено: stats.today.frozen,
            }).map(([label, value]) => (
              <article key={label}>
                <small>{label}</small>
                <h3>{String(value)}</h3>
              </article>
            ))}
          </div>
        </section>
      )}
      {stats?.site_payments && <ChannelPost />}
      {stats?.backup && (
        <button
          onClick={() => {
            N("sbp_requests");
            Q("");
            F("pending");
            U("");
            P(0);
            R("id");
            selectSbp(null);
          }}
        >
          Заявки СБП · {stats.pending_sbp}
        </button>
      )}
      {stats?.site_payments && (
        <div id="providers">
          <SitePaymentSetup
            status={stats.site_payments}
            refresh={async () => {
              await dashboard();
              await load();
            }}
          />
        </div>
      )}
      {stats?.backup && (
        <div id="backup">
          <DatabaseBackup backup={stats.backup} refresh={dashboard} />
        </div>
      )}
      <div className="cards">
        {Object.entries(stats || {})
          .filter(
            ([k]) =>
              ![
                "files",
                "resources",
                "sales",
                "backup",
                "site_payments",
                "today",
              ].includes(k),
          )
          .map(([k, v]) => (
            <article key={k}>
              <small>
                {{
                  users: "Пользователи",
                  new24h: "Новые за 24 ч",
                  conversion_bp: "Конверсия, базисные пункты",
                  active: "Всего активных подписок",
                  expired: "Истекшие подписки",
                  pending: "Задачи в очереди",
                  errors: "Ошибки за 24 ч",
                  worker: "Обработчик",
                  scheduler: "Планировщик",
                  balance: "Депозит HexPartners",
                  usd_rub: "USD / RUB · ЦБ РФ",
                  pending_sbp: "Проверка СБП",
                }[k] || k}
              </small>
              <h3>{String(v ?? "—")}</h3>
            </article>
          ))}
      </div>
      {stats?.sales?.map((x) => (
        <article key={x.currency}>
          {x.currency} · Продаж {x.sales} · Выручка {x.gross} · Комиссии{" "}
          {x.fees ?? "—"} · Затраты ¢{x.cost_usd_cent} · Прибыль{" "}
          {x.profit_minor ?? "—"}
        </article>
      ))}
      <h3 id="records">{sections[name]}</h3>
      <div className="row">
        <select
          value={name}
          onChange={(e) => {
            N(e.target.value);
            choose(defaults[e.target.value] || "import");
            selectSbp(null);
            R("id");
            P(0);
            Q("");
            F("");
            U("");
            T(null);
          }}
        >
          {stats?.resources?.map((k) => (
            <option key={k} value={k}>
              {sections[k] || k}
            </option>
          ))}
        </select>
        <input
          placeholder="Поиск"
          value={q}
          onChange={(e) => Q(e.target.value)}
        />
        <input
          placeholder="Статус"
          value={status}
          onChange={(e) => F(e.target.value)}
        />
        <input
          placeholder="ID пользователя"
          type="number"
          value={uid}
          onChange={(e) => U(e.target.value)}
        />
        <button
          onClick={() => {
            P(0);
            if (!page) load();
          }}
        >
          Найти
        </button>
        <button onClick={exportData}>Экспорт</button>
      </div>
      <div className="overflow-auto">
        <table>
          <thead>
            <tr>
              {Object.keys(list[0] || {}).map((k) => (
                <th
                  key={k}
                  onClick={() => {
                    R(k);
                    H(!asc);
                  }}
                >
                  {k} ↕
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {list.map((x) => (
              <tr
                key={x.id}
                onClick={() => {
                  if (name === "sbp_requests") selectSbp(x);
                  else if (name === "support_tickets") T(x);
                  else if (["tariffs", "promo_codes"].includes(name)) {
                    const { id, created, ...rest } = x;
                    choose(name, id, rest);
                  } else if (
                    name === "settings" &&
                    Object.hasOwn(actions, x.key)
                  )
                    choose(x.key, x.id, x.value);
                  else if (name === "payment_providers")
                    choose("provider", x.id, {
                      name: x.name,
                      enabled: x.enabled,
                    });
                  else if (name === "assets")
                    choose("image", x.id, { section: x.section, file: x.file });
                  else if (name === "admins")
                    choose("admin", x.id, {
                      role_id: x.role_id,
                      enabled: x.enabled,
                    });
                  else I(x.id);
                }}
              >
                {Object.values(x).map((v, i) => (
                  <td key={i}>
                    {typeof v === "object" ? JSON.stringify(v) : String(v)}
                  </td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <div className="row">
        <button disabled={!page} onClick={() => P(page - 1)}>
          ←
        </button>
        {page + 1}
        <button disabled={list.length < 50} onClick={() => P(page + 1)}>
          →
        </button>
      </div>
      {name === "sbp_requests" && sbp && (
        <article key={sbp.id}>
          <h3>
            Заявка №{sbp.id} · Пользователь #{sbp.uid} ·{" "}
            {(sbp.amount / 100).toFixed(2)} ₽
          </h3>
          {sbp.status === "pending" ? (
            <form
              onSubmit={async (e) => {
                e.preventDefault();
                const approve =
                  (e.nativeEvent as SubmitEvent).submitter?.getAttribute(
                    "value",
                  ) === "approve";
                const data = Object.fromEntries(new FormData(e.currentTarget));
                if (approve && String(data.bank_ref).trim().length < 4)
                  return alert("Введите номер операции из выписки");
                if (
                  !confirm(
                    (approve ? "Зачислить" : "Отклонить") +
                      " " +
                      (sbp.amount / 100).toFixed(2) +
                      " ₽ по заявке №" +
                      sbp.id +
                      "?",
                  )
                )
                  return;
                await api(
                  "admin/action/" + (approve ? "approve_sbp" : "reject_sbp"),
                  { id: sbp.id, data },
                );
                selectSbp(null);
                await load();
                await dashboard();
              }}
            >
              <p>
                Проверьте поступление в выписке банка. Номер операции
                используется для исключения повторов.
              </p>
              <input
                name="bank_ref"
                placeholder="Номер операции, без реквизитов карты"
              />
              <input name="comment" placeholder="Комментарий пользователю" />
              <div className="row">
                <button value="approve">Подтвердить зачисление</button>
                <button value="reject">Отклонить</button>
              </div>
            </form>
          ) : (
            sbp.status
          )}
        </article>
      )}
      {ticket && (
        <Ticket key={ticket.id} staff i={ticket.id} closed={ticket.closed} />
      )}
      {stats?.resources?.length > 1 && (
        <article>
          <h3>Операция</h3>
          <div className="row">
            {[
              "content",
              "referral",
              "rates",
              "provider",
              "image",
              "broadcast",
            ].map((k) => (
              <button
                key={k}
                onClick={async () => {
                  if (["content", "referral", "rates"].includes(k)) {
                    const items = await api("admin/settings");
                    const item = items.find((x) => x.key === k);
                    choose(k, item?.id || 0, {
                      ...actions[k][1],
                      ...item?.value,
                    });
                  } else choose(k);
                }}
              >
                {String(actions[k][0])}
              </button>
            ))}
          </div>
          <select value={op} onChange={(e) => choose(e.target.value)}>
            {Object.entries(actions).map(([k, v]) => (
              <option key={k} value={k}>
                {String(v[0])}
              </option>
            ))}
          </select>
          <label>
            ID объекта · 0 для создания
            <input
              type="number"
              value={id}
              onChange={(e) => I(+e.target.value)}
            />
          </label>
          <Fields
            data={data}
            onChange={(value) => {
              D(value);
              V(null);
            }}
            op={op}
            files={stats.files}
          />
          <details open={op === "rates"}>
            <summary>JSON · дополнительные параметры</summary>
            <textarea
              rows={11}
              className="font-mono"
              value={data}
              onChange={(e) => {
                D(e.target.value);
                V(null);
              }}
            />
          </details>
          {op === "broadcast" && !preview ? (
            <button onClick={() => V(JSON.parse(data))}>Предпросмотр</button>
          ) : (
            <>
              {preview && (
                <section>
                  {preview.image && <img src={"/assets/" + preview.image} />}
                  <p>{preview.body}</p>
                  {preview.button}
                </section>
              )}
              <button
                onClick={async () => {
                  if (confirm(String(actions[op][0]) + " · ID " + id + "?")) {
                    await api("admin/action/" + op, {
                      id,
                      data: JSON.parse(data),
                    });
                    await load();
                    await dashboard();
                    alert("Выполнено");
                  }
                }}
              >
                Выполнить
              </button>
            </>
          )}
        </article>
      )}
    </>
  );
}
const fieldNames = {
  name: "Название",
  description: "Описание",
  plan: "UUID поставщика",
  days: "Дней",
  devices: "Устройств",
  traffic: "Трафик в байтах",
  cost: "Себестоимость, центы USD",
  prices: "Розничные цены в минимальных единицах",
  position: "Порядок",
  trial: "Пробный",
  enabled: "Включено",
  discount: "Скидка, %",
  code: "Код",
  public: "Показывать в профиле",
  percent: "Процент",
  fixed: "Фиксированная сумма",
  currency: "Валюта",
  extra: "Бонусные дни",
  quota: "Лимит",
  expires: "Истекает, Unix",
  uid: "ID пользователя",
  tid: "ID тарифа",
  first: "За первую оплату",
  renew: "Продление",
  hold: "Удержание, дней",
  minimum: "Минимум для заявки",
  limit: "Максимум начислений",
  segment: "Сегмент",
  body: "Текст",
  send_at: "Время отправки, Unix",
  button: "Подпись кнопки",
  url: "Ссылка HTTPS",
  image: "Баннер",
  amount: "Сумма",
  file: "Файл",
  section: "Раздел",
  role_id: "ID роли",
  terms: "Соглашение",
  privacy: "Конфиденциальность",
  refund: "Возвраты",
  contacts: "Контакты",
  news: "Новости",
};
function Fields({ data, onChange, op, files }) {
  let values;
  try {
    values = JSON.parse(data);
  } catch {
    return <p>Проверьте синтаксис JSON</p>;
  }
  if (!values || Array.isArray(values) || typeof values !== "object")
    return null;
  const set = (k, v) =>
    onChange(JSON.stringify({ ...values, [k]: v }, null, 2));
  const modes = ["stars", "wallet", "xrocket", "lave", "usdt", "ton"];
  return (
    <div className="fields">
      {Object.entries(values).map(([k, v]: any) => {
        const options = ["file", "image"].includes(k)
          ? ["", ...files]
          : op === "provider" && k === "name"
            ? modes
            : null;
        const optional =
          ["uid", "tid"].includes(k) || (k === "renew" && op === "grant");
        return (
          <label key={k}>
            {fieldNames[k] || k}
            {k === "prices" ? (
              <div className="row">
                {modes.map((m) => (
                  <label key={m}>
                    {labels[m]}
                    <input
                      type="number"
                      min="1"
                      value={v?.[m] ?? ""}
                      onChange={(e) => {
                        const prices = { ...v };
                        if (e.target.value) prices[m] = +e.target.value;
                        else delete prices[m];
                        set(k, prices);
                      }}
                    />
                  </label>
                ))}
              </div>
            ) : options ? (
              <select value={v} onChange={(e) => set(k, e.target.value)}>
                {options.map((x) => (
                  <option key={x} value={x}>
                    {op === "provider" ? labels[x] : x}
                  </option>
                ))}
              </select>
            ) : typeof v === "boolean" ? (
              <input
                type="checkbox"
                checked={v}
                onChange={(e) => set(k, e.target.checked)}
              />
            ) : op === "content" || ["body", "description"].includes(k) ? (
              <textarea
                rows={4}
                value={v}
                onChange={(e) => set(k, e.target.value)}
              />
            ) : typeof v === "number" || optional ? (
              <input
                type="number"
                value={v ?? ""}
                onChange={(e) =>
                  set(k, optional && !e.target.value ? null : +e.target.value)
                }
              />
            ) : (
              <input
                value={String(v)}
                onChange={(e) => set(k, e.target.value)}
              />
            )}
          </label>
        );
      })}
    </div>
  );
}

function DatabaseBackup({ backup, refresh }) {
  const [active, setActive] = useState(false);
  const [sending, setSending] = useState(false);
  const [error, setError] = useState("");
  const [state, setState] = useState(backup.state);
  useEffect(() => {
    setState(backup.state);
  }, [backup.state]);
  useEffect(() => {
    if (!["queued", "running"].includes(state)) return;
    const id = setInterval(() => refresh(), 6000);
    return () => clearInterval(id);
  }, [state]);
  if (!backup.enabled)
    return (
      <details>
        <summary>Резервная копия базы</summary>
        <p>
          Для отправки владелец сервера должен задать BACKUP_OWNER_ID и открытый
          ключ BACKUP_AGE_RECIPIENT. Инструкция находится в README.
        </p>
      </details>
    );
  return (
    <article>
      <small>POSTGRESQL · AGE</small>
      <h3>Резервная копия базы</h3>
      <p>
        Получатель — ваш личный чат с ботом · Telegram ID {backup.tg}. В файл
        войдут все таблицы, включая данные клиентов и вложения. Для
        восстановления нужен ваш закрытый ключ age.
      </p>
      {state && (
        <p role="status">
          {
            {
              queued: "Запрос в очереди",
              running: "Готовим и отправляем архив",
              sent: "Telegram принял все части архива",
              failed:
                "Выгрузка не завершена. Проверьте конфигурацию и доступность чата.",
            }[state]
          }{" "}
          {backup.time ? new Date(backup.time * 1000).toLocaleString("ru") : ""}
        </p>
      )}
      {!active ? (
        <button
          disabled={state === "queued" || sending}
          onClick={() => setActive(true)}
        >
          Отправить базу в Telegram
        </button>
      ) : (
        <form
          onSubmit={async (e) => {
            e.preventDefault();
            if (sending) return;
            const form = e.currentTarget;
            const otp = String(new FormData(form).get("otp"));
            form.reset();
            setError("");
            setSending(true);
            try {
              await api("admin/backup", { otp });
              setState("queued");
              setActive(false);
              await refresh();
            } catch (err) {
              setError(err.message);
            } finally {
              setSending(false);
            }
          }}
        >
          <label>
            Введите новый код TOTP после смены кода входа
            <input
              required
              type="password"
              autoComplete="off"
              name="otp"
              inputMode="numeric"
              pattern="[0-9]{6}"
              maxLength={6}
            />
          </label>
          {error && <p role="alert">{error}</p>}
          <div className="row">
            <button disabled={sending} className="primary">
              Подтвердить отправку
            </button>
            <button
              type="button"
              disabled={sending}
              onClick={() => {
                setActive(false);
                setError("");
              }}
            >
              Отмена
            </button>
          </div>
        </form>
      )}
    </article>
  );
}
