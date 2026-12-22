import { drafts } from "./Legal";
import { TrafficPricing } from "./Traffic";
import { BotEditor } from "./BotEditor";
import { Operations } from "./Operations";
import { Activity } from "./Activity";
import { Analytics } from "./Analytics";
import { Campaigns } from "./Campaigns";
import {ChannelPost} from "./ChannelPost";
import React, { useEffect, useState } from "react";
import { api, dt, labels } from "./shared";
import { SitePaymentSetup, TelegramPaymentSetup } from "./sitePayments";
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
  funding: ["Пополнение баланса", { minimum_rub: 10, manual_crypto: true }],
  referral: [
    "Реферальные условия",
    {
      on_deposit: false,
      threshold_rub: 120,
      welcome_rub: 5,
      inviter_rub: 10,
      deposit_percent: 20,
      payout_rub: 500,
      percent: 0,
      currency: "RUB",
      fixed: 0,
      first: 0,
      renew: 0,
      hold: 0,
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
      offer: "",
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
  personal_offer: ["Персональная скидка · 24 часа", { percent: 10 }],
  offer_settings: ["Автоматические предложения", { enabled: true }],
  credit: ["Бонусы", { amount: 0 }],
  grant: ["Выдача по ID пользователя", { tid: 0, renew: null }],
  notify: ["Сообщение", { body: "" }],
  freeze: ["Заморозить", {}],
  unfreeze: ["Разморозить", {}],
  sync: ["Синхронизация", {}],
  admin: ["Администратор", { role_id: 1, enabled: false }],
  retry: ["Повтор задачи", {}],
};
const columnLabels: Record<string, string> = {
  id: "ID",
  uid: "Пользователь",
  tg: "Telegram ID",
  name: "Имя",
  username: "Username",
  created: "Создан",
  end: "Действует до",
  expires: "Истекает",
  reviewed: "Проверено",
  settled: "Зачислено",
  status: "Статус",
  method: "Способ",
  amount: "Сумма",
  currency: "Валюта",
  blocked: "Заблокирован",
  enabled: "Включено",
  percent: "Процент",
  code: "Код",
  tid: "Тариф",
  plan: "План",
  days: "Дней",
  devices: "Устройств",
  traffic: "Трафик",
  cost: "Себестоимость",
  discount: "Скидка",
  position: "Порядок",
  trial: "Пробный",
  public: "Публичный",
  key: "Ключ",
  value: "Значение",
  bank_ref: "Номер операции",
  comment: "Комментарий",
  invoice_ready: "Счёт готов",
  role: "Роль",
  action: "Действие",
  target: "Цель",
  category: "Категория",
};
const timestampKeys = new Set(["created", "end", "expires", "reviewed", "settled", "updated", "due"]);
function columnLabel(key: string) {
  return columnLabels[key] || key.replace(/_/g, " ");
}
function formatCell(key: string, value: unknown) {
  if (typeof value === "boolean") return value ? "Да" : "Нет";
  if (value === null || value === undefined || value === "") return "—";
  if (timestampKeys.has(key) && typeof value === "number" && value > 0) {
    return dt(value);
  }
  return String(value);
}
export function Panel({ Ticket, content }) {
  const [published, setPublished] = useState(content);
  const [sbp, selectSbp] = useState<any>();
  const [payout, selectPayout] = useState<any>();
  const [payoutBusy, setPayoutBusy] = useState(false);
  const [stats, S] = useState<any>(),
    [name, N] = useState("support_tickets"),
    [q, Q] = useState(""),
    [page, P] = useState(0),
    [list, L] = useState<any[]>([]),
    [sort, R] = useState("id"),
    [asc, H] = useState(false),
    [op, O] = useState("import"),
    [id, I] = useState(0),
    [data, D] = useState("{}"),
    [ticket, T] = useState<any>(),
    [status, F] = useState(""),
    [uid, U] = useState(""),
    [preview, V] = useState<any>();
  const [listLoading, setListLoading] = useState(false);
  const [listError, setListError] = useState("");
  const load = async () => {
    setListLoading(true);
    setListError("");
    try {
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
    } catch (e) {
      L([]);
      setListError(e.message || "Не удалось загрузить список");
    } finally {
      setListLoading(false);
    }
  };
  const dashboard = () =>
    api("admin/dashboard")
      .then(S)
      .catch(() => S({ resources: ["support_tickets"] }));
  useEffect(() => {
    dashboard();
  }, []);
  useEffect(() => {
    const section = new URLSearchParams(location.search).get("section");
    if (!section || !stats?.resources) return;
    if (stats.resources.includes(section)) {
      N(section);
      if (section === "sbp_requests") F("pending");
    }
    const target = document.getElementById(section === "channel" || section === "backup" ? section : "records");
    if (section === "backup") target?.querySelector("details")?.setAttribute("open", "");
    target?.scrollIntoView();
  }, [!!stats]);
  useEffect(() => {
    load();
  }, [name, page, sort, asc, status]);
  function choose(k, i = 0, v = actions[k][1]) {
    if (k === "content") v = { ...actions.content[1] as Record<string, string>, ...published, ...(i ? v : {}) };
    O(k);
    I(i);
    D(
      JSON.stringify(
        ["referral", "funding", "offer_settings"].includes(k) ? { ...v, ...stats?.[k] } : v,
        null,
        2,
      ),
    );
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
    <section className="admin-panel">
      <div className="admin-intro">
        <div>
          <p className="admin-eyebrow">SBAVPN / УПРАВЛЕНИЕ СЕРВИСОМ</p>
          <h1>Панель управления</h1>
          <p>Пользователи, подписки и финансы — в одном месте.</p>
        </div>
        <img src="/assets/37_server.png?v=graphite" alt="" width="80" height="80" />
      </div>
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
      {stats?.resources?.includes("tariffs") && (
        <>
          <Operations />
          <Analytics />
          <Campaigns />
          <Activity />
        </>
      )}
      {stats?.resources?.includes("tariffs") && <TrafficPricing />}
      {stats?.resources?.includes("tariffs") && <BotEditor />}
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
          Заявки СБП и крипта · {stats.pending_sbp}
        </button>
      )}
      {stats?.resources?.includes("tariffs") && (
        <RubEditor
          refresh={async () => {
            await dashboard();
            await load();
          }}
        />
      )}
      {stats?.telegram_payments && (
        <TelegramPaymentSetup
          status={stats.telegram_payments}
          refresh={dashboard}
        />
      )}
      {stats?.site_payments && (
        <SitePaymentSetup
          status={stats.site_payments}
          refresh={async () => {
            await dashboard();
            await load();
          }}
        />
      )}
      {stats?.backup && (
        <div id="backup"><DatabaseBackup backup={stats.backup} refresh={dashboard} /></div>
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
                "today",
                "site_payments",
                "telegram_payments",
                "referral",
                "funding",
                "offer_settings",
              ].includes(k),
          )
          .map(([k, v]) => (
            <article key={k}>
              <small>
                {{
                  balance: "Депозит HexPartners",
                  usd_rub: "USD / RUB · ЦБ РФ",
                  pending_sbp: "Проверка пополнений",
                  users: "Всего пользователей",
                  new24h: "Новые за 24 часа",
                  active: "Активные подписки",
                  expired: "Истёкшие подписки",
                  conversion_bp: "Конверсия в покупку",
                  errors: "Ошибки за 24 часа",
                  pending: "Фоновые задачи",
                  worker: "Обработчик задач",
                  scheduler: "Планировщик",
                }[k] || k}
              </small>
              <h3>{k === "conversion_bp" && typeof v === "number"
                ? (v / 100).toLocaleString("ru-RU") + "%"
                : ["worker", "scheduler"].includes(k)
                  ? v ? "На связи" : "Нет сигнала"
                  : String(v ?? "—")}</h3>
            </article>
          ))}
      </div>
      <h2 id="records" className="admin-section-title">Данные сервиса</h2>
      <div className="row admin-filters">
        <select
          aria-label="Раздел данных"
          value={name}
          onChange={(e) => {
            N(e.target.value);
            R("id");
            P(0);
            Q("");
            F("");
            U("");
            T(null);
            selectPayout(null);
          }}
        >
          {stats?.resources?.map((k) => (
            <option key={k} value={k}>
              {{
                referral_payouts: "Реферальные выплаты",
                fund_rewards: "Доход с пополнений",
                sbp_requests: "СБП и крипта",
                tariffs: "Тарифы",
                users: "Пользователи",
                subscriptions: "Подписки",
                orders: "Заказы",
                payments: "Платежи",
                promo_codes: "Промокоды и скидки",
                support_tickets: "Обращения поддержки",
                settings: "Настройки",
              }[k] || k}
            </option>
          ))}
        </select>
        <input
          aria-label="Поиск по таблице"
          placeholder="Имя, код, ID или текст"
          value={q}
          onChange={(e) => Q(e.target.value)}
        />
        <input
          aria-label="Фильтр по статусу"
          placeholder="Статус"
          value={status}
          onChange={(e) => F(e.target.value)}
        />
        <input
          aria-label="ID пользователя"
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
        <button type="button" onClick={exportData}>
          Экспорт JSON
        </button>
      </div>
      {listError && <p role="alert" className="admin-list-state">{listError}</p>}
      <div className="overflow-auto admin-data-table" aria-busy={listLoading}>
        <table>
          <thead>
            <tr>
              {Object.keys(list[0] || {}).map((k) => (
                <th
                  key={k}
                  scope="col"
                  aria-sort={sort === k ? (asc ? "ascending" : "descending") : "none"}
                >
                  <button
                    type="button"
                    className="admin-sort"
                    onClick={() => {
                      R(k);
                      H(sort === k ? !asc : false);
                    }}
                  >
                    {columnLabel(k)}
                    <span aria-hidden="true">
                      {sort === k ? (asc ? " ↑" : " ↓") : " ↕"}
                    </span>
                  </button>
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {listLoading && !list.length && (
              <tr>
                <td colSpan={Object.keys(list[0] || {}).length || 1}>
                  <p role="status">Загружаем данные…</p>
                </td>
              </tr>
            )}
            {!listLoading && !list.length && (
              <tr>
                <td colSpan={Object.keys(list[0] || {}).length || 1}>
                  <p>Нет записей. Измените запрос или сбросьте фильтры.</p>
                </td>
              </tr>
            )}
            {list.map((x) => (
              <tr
                key={x.id ?? x.key}
                tabIndex={0}
                className="admin-row"
                onClick={() => {
                  if (name === "sbp_requests") selectSbp(x);
                  else if (name === "support_tickets") T(x);
                  else if (name === "referral_payouts") selectPayout(x);
                  else if (["tariffs", "promo_codes"].includes(name)) {
                    const { id, created, ...rest } = x;
                    choose(name, id, rest);
                  } else if (name === "settings") choose(x.key, x.id, x.value);
                  else I(x.id);
                }}
                onKeyDown={(e) => {
                  if (e.key === "Enter" || e.key === " ") {
                    e.preventDefault();
                    (e.currentTarget as HTMLElement).click();
                  }
                }}
              >
                {Object.entries(x).map(([k, v]) => (
                  <td key={k}>
                    {typeof v === "object" ? JSON.stringify(v) : formatCell(k, v)}
                  </td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <div className="row admin-pagination" aria-label="Страницы таблицы">
        <button
          disabled={!page || listLoading}
          aria-label="Предыдущая страница"
          onClick={() => P(page - 1)}
        >
          ← Назад
        </button>
        <span>Страница {page + 1}</span>
        <button
          disabled={list.length < (name === "users" ? 100 : 50) || listLoading}
          aria-label="Следующая страница"
          onClick={() => P(page + 1)}
        >
          Далее →
        </button>
      </div>
      {name === "users" && id > 0 && (
        <button onClick={() => choose("personal_offer", id)}>
          Выдать скидку пользователю #{id}
        </button>
      )}
      {name === "sbp_requests" && sbp && (
        <article key={sbp.id}>
          <h3>
            {sbp.method === "crypto" ? "Крипта" : "СБП"} · Заявка №{sbp.id} ·
            Пользователь #{sbp.uid} · {(sbp.amount / 100).toFixed(2)} ₽
          </h3>
          {sbp.status === "pending" &&
            sbp.method !== "sbp" &&
            sbp.invoice_ready && (
              <p>Счёт уже выдан. Дождитесь перевода и проверьте его сумму.</p>
            )}
          {sbp.status === "pending" &&
            sbp.method !== "sbp" &&
            !sbp.invoice_ready && (
              <form
                onSubmit={async (e) => {
                  e.preventDefault();
                  const url = String(
                    new FormData(e.currentTarget).get("url"),
                  ).trim();
                  try {
                    await api("admin/action/issue_invoice", {
                      id: sbp.id,
                      data: { url },
                    });
                    alert("Счёт выдан");
                    selectSbp(null);
                    await load();
                  } catch (e) {
                    alert(e.message);
                  }
                }}
              >
                <label>
                  Ссылка на счёт
                  <input
                    required
                    type="url"
                    name="url"
                    placeholder="https://"
                  />
                </label>
                <button>Выдать счёт</button>
              </form>
            )}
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
                try {
                  await api(
                    "admin/action/" + (approve ? "approve_sbp" : "reject_sbp"),
                    { id: sbp.id, data },
                  );
                  selectSbp(null);
                  await load();
                  await dashboard();
                } catch (e) {
                  alert(e.message);
                }
              }}
            >
              <p>
                Проверьте сумму и поступление в банке или криптокошельке. Номер
                операции используется для исключения повторов.
              </p>
              <input
                name="bank_ref"
                placeholder="Номер операции или хеш транзакции"
              />
              <input name="comment" placeholder="Комментарий пользователю" />
              <div className="row">
                <button
                  disabled={sbp.method !== "sbp" && !sbp.invoice_ready}
                  value="approve"
                >
                  Подтвердить зачисление
                </button>
                <button value="reject">Отклонить</button>
              </div>
            </form>
          ) : (
            sbp.status
          )}
        </article>
      )}
      {name === "referral_payouts" && payout && (
        <article key={payout.id}>
          <h3>
            Заявка №{payout.ticket} ·{" "}
            {payout.method === "sbp" ? "СБП" : "Криптовалюта"} ·{" "}
            {(payout.amount / 100).toLocaleString("ru")} ₽
          </h3>
          <p>
            {
              {
                pending: "На проверке",
                paid: "Отмечена выплаченной",
                rejected: "Отклонена",
              }[payout.status]
            }
          </p>
          <p>
            Эти кнопки не отправляют деньги. Отмечайте выплату только после
            фактического перевода.
          </p>
          {payout.status === "pending" && (
            <div className="row">
              {["paid", "reject"].map((action) => (
                <button
                  key={action}
                  disabled={payoutBusy}
                  onClick={async () => {
                    const paid = action === "paid";
                    if (
                      !confirm(
                        paid
                          ? "Подтвердить, что перевод уже выполнен?"
                          : "Отклонить заявку и снять резерв?",
                      )
                    )
                      return;
                    setPayoutBusy(true);
                    try {
                      await api("admin/action/payout_" + action, {
                        id: payout.ticket,
                      });
                      selectPayout(null);
                      await load();
                      await dashboard();
                    } catch (e) {
                      alert(e.message);
                    } finally {
                      setPayoutBusy(false);
                    }
                  }}
                >
                  {action === "paid"
                    ? "Отметить выплаченной"
                    : "Отклонить заявку"}
                </button>
              ))}
            </div>
          )}
          <Ticket
            key={payout.ticket}
            staff
            i={payout.ticket}
            closed={payout.status !== "pending"}
          />
        </article>
      )}
      {ticket && (
        <Ticket key={ticket.id} staff i={ticket.id} closed={ticket.closed} />
      )}
      {stats?.resources?.length > 1 && (
        <article>
          <h3>Управление и настройки</h3>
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
          {op === "content" && (
            <p>Пустые поля документов показывают проекты. Перед публикацией заполните реквизиты и проверьте условия.</p>
          )}
          <Fields
            data={data}
            onChange={(value) => {
              D(value);
              V(null);
            }}
            op={op}
            files={stats.files}
          />
          {op === "personal_offer" && (
            <p>Укажите ID пользователя. Скидка действует 24 часа на одну рублёвую покупку.
              Действующая скидка сохраняется, с промокодом не складывается.
              Сообщение отправляется только при согласии на рассылку.</p>
          )}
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
                    try {
                      await api("admin/action/" + op, {
                        id,
                        data: JSON.parse(data),
                      });
                      if (op === "content") setPublished(JSON.parse(data));
                      await load();
                      await dashboard();
                      alert("Выполнено");
                    } catch (error) {
                      alert(error.message);
                    }
                  }
                }}
              >
                Выполнить
              </button>
            </>
          )}
        </article>
      )}
    </section>
  );
}
const fieldNames = {
  minimum_rub: "Минимум пополнения, ₽",
  manual_crypto: "Крипта через администратора",
  on_deposit: "Начислять за пополнения вместо покупок с баланса",
  threshold_rub: "Первое пополнение для бонусов, ₽",
  welcome_rub: "Бонус другу на баланс, ₽",
  inviter_rub: "Бонус пригласившему, ₽",
  deposit_percent: "С каждого пополнения, %",
  payout_rub: "Вывод от, ₽ (минимум 500)",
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
  offer: "Публичная оферта",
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
            {op === "referral"
              ? {
                  percent: "С прямых покупок, %",
                  first: "Первая покупка, баллы",
                  fixed: "За покупку, баллы",
                  renew: "За продление, баллы",
                }[k] ||
                fieldNames[k] ||
                k
              : fieldNames[k] || k}
            {op === "personal_offer" && k === "percent" ? (
              <select value={v ?? "random"} onChange={(e) => set(k, e.target.value === "random" ? null : Number(e.target.value))}>
                <option value="random">Случайно: 10% или 15%</option>
                <option value="10">10%</option>
                <option value="15">15%</option>
              </select>
            ) : k === "prices" ? (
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
              <>
                <textarea
                  rows={Object.hasOwn(drafts, k) ? 10 : 4}
                  value={v}
                  onChange={(e) => set(k, e.target.value)}
                />
                {op === "content" && Object.hasOwn(drafts, k) && !String(v).trim() && (
                  <button type="button" onClick={() => set(k, drafts[k])}>
                    Загрузить проект для редактирования
                  </button>
                )}
              </>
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

function RubEditor({ refresh }) {
  const [items, setItems] = useState<any[]>([]),
    [chosen, pick] = useState(0),
    [raw, setRaw] = useState(""),
    [busy, setBusy] = useState(false),
    [message, status] = useState("");
  const t = items.find((x) => x.id === chosen);
  const load = async () => {
    let all: any[] = [];
    for (let page = 0; ; page++) {
      const batch = await api("admin/tariffs?sort=days&asc=true&page=" + page);
      all.push(...batch.filter((x) => !x.trial));
      if (batch.length < 50) break;
    }
    setItems(all);
  };
  const value = raw.trim().replace(",", ".");
  const [whole, fraction = ""] = value.split(".");
  const cents = /^\d{1,7}(\.\d{1,2})?$/.test(value)
    ? Number(whole) * 100 + Number(fraction.padEnd(2, "0"))
    : 0;
  const final = t ? Math.floor((cents * (100 - t.discount)) / 100) : 0;
  return (
    <details
      className="rub-editor"
      onToggle={(e) => {
        if (e.currentTarget.open) load().catch((e) => status(e.message));
      }}
    >
      <summary>Цены тарифов в рублях</summary>
      <p>
        Общая цена для рублёвого баланса на сайте, в боте и Mini App. Другие
        валюты сохранятся.
      </p>
      <form
        onSubmit={async (e) => {
          e.preventDefault();
          if (!t || busy || !final) return;
          setBusy(true);
          try {
            await api("admin/action/rub_price", {
              id: t.id,
              data: {
                kopecks: cents,
                previous: t.prices.wallet ?? null,
                discount: t.discount,
              },
            });
            status(
              "Сохранено · " +
                t.name +
                " · " +
                (final / 100).toFixed(2) +
                " ₽ со скидкой",
            );
            await load();
            await refresh();
          } catch (err) {
            status(err.message);
          } finally {
            setBusy(false);
          }
        }}
      >
        <label>
          Тариф
          <select
            disabled={busy}
            value={chosen}
            onChange={(e) => {
              const id = Number(e.target.value);
              pick(id);
              status("");
              const old = items.find((x) => x.id === id)?.prices.wallet;
              setRaw(old ? (old / 100).toFixed(2) : "");
            }}
          >
            <option value={0}>Выберите тариф</option>
            {items.map((x) => (
              <option key={x.id} value={x.id}>
                {x.name} · {x.days ? x.days + " дн." : "Навсегда"} · {x.devices}{" "}
                устр. {x.enabled ? "" : "· скрыт"} · №{x.id}
              </option>
            ))}
          </select>
        </label>
        {t && (
          <>
            <label>
              Цена до скидки, ₽
              <input
                disabled={busy}
                inputMode="decimal"
                value={raw}
                onChange={(e) => {
                  status("");
                  setRaw(e.target.value);
                }}
              />
            </label>
            <p>
              Себестоимость ${(t.cost / 100).toFixed(2)} · Скидка {t.discount}%
            </p>
            <h3>Итого {(final / 100).toFixed(2)} ₽</h3>
            <button
              className="primary"
              disabled={
                !final || busy || cents > 100000000 || cents === t.prices.wallet
              }
            >
              Сохранить цену
            </button>
          </>
        )}
      </form>
      <p role="status">{message}</p>
    </details>
  );
}
