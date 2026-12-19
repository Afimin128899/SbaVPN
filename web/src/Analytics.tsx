import { useEffect, useState } from "react";
import type { FormEvent } from "react";
import { api, labels } from "./shared";
import "./analytics.css";

type Finance = {
  sales: number;
  gross_minor: number;
  fee_minor: number | null;
  cogs_usd_cent: number | null;
  cogs_known_usd_cent: number;
  fees_unknown: number;
  costs_unknown: number;
  margin_estimate_minor: number | null;
};
type Deposit = { count: number; amount_kopecks: number };
type Bucket = {
  registrations: number;
  visitors: number;
  purchases: number;
  renewals: number;
  trials: number;
  converted: number;
  traffic: number;
  upgrades: number;
  referrals: number;
  referral_commission: number;
  referral_bonus: number;
  referral_payout: number;
  revenue: Record<string, Finance>;
  topups: Record<string, Deposit>;
};
type Day = Bucket & { date: string };
type Report = {
  registered_users: number;
  from_date: string;
  to_date: string;
  total: Bucket;
  series: Day[];
  fx: { rate: string; date: string } | null;
  forecast: {
    balance_usd_cent: number | null;
    observed_days: number;
    observed_spend_usd_cent: number;
    estimated_days_left: number | null;
    additional_7d_usd_cent: number | null;
    additional_30d_usd_cent: number | null;
  };
};
type View = {
  title: string;
  value: (row: Bucket) => number | null;
  currency?: string;
};
const whole = (value: number) => value.toLocaleString("ru-RU");
const divisor: Record<string, number> = {
  RUB: 100,
  USD: 100,
  XTR: 1,
  USDT: 1e6,
  TON: 1e9,
};
export function analyticsMoney(value: number | null, currency: string) {
  if (value === null) return "нет данных";
  const places = divisor[currency] === 100 ? 2 : 0;
  return (
    (value / (divisor[currency] || 1)).toLocaleString("ru-RU", {
      minimumFractionDigits: places,
      maximumFractionDigits: 9,
    }) +
    " " +
    ({ RUB: "₽", USD: "$", XTR: "★" }[currency] || currency)
  );
}
const named = (method: string) =>
  ({ sbp: "СБП", crypto: "Крипта вручную", unknown: "Метод не записан" })[
    method
  ] ||
  labels[method] ||
  method;
const dateLabel = (iso: string) =>
  new Intl.DateTimeFormat("ru-RU", {
    day: "numeric",
    month: "short",
    timeZone: "UTC",
  }).format(new Date(iso + "T00:00:00Z"));

const countViews: Record<string, View> = {
  registrations: { title: "Новые аккаунты", value: (r) => r.registrations },
  visitors: { title: "Пользователи со входом", value: (r) => r.visitors },
  purchases: { title: "Выдано покупок", value: (r) => r.purchases },
  renewals: { title: "Выполнено продлений", value: (r) => r.renewals },
  trials: { title: "Первые пробные", value: (r) => r.trials },
  converted: { title: "Купили после пробной", value: (r) => r.converted },
  topups: {
    title: "Внесено на рублёвый баланс",
    currency: "RUB",
    value: (r) =>
      Object.values(r.topups).reduce((sum, d) => sum + d.amount_kopecks, 0),
  },
  referrals: { title: "Реферальные регистрации", value: (r) => r.referrals },
  referral_commission: {
    title: "Начислено реферальных комиссий",
    value: (r) => r.referral_commission,
    currency: "RUB",
  },
  referral_bonus: {
    title: "Реферальные бонусы за первое пополнение",
    value: (r) => r.referral_bonus,
    currency: "RUB",
  },
  referral_payout: {
    title: "Выплачено партнёрам",
    value: (r) => r.referral_payout,
    currency: "RUB",
  },
};

function Line({ rows, view }: { rows: Day[]; view: View }) {
  const values = rows.map(view.value);
  const known = values.filter((x): x is number => x !== null);
  const low = Math.min(0, ...known);
  const high = Math.max(0, ...known);
  const x = (n: number) =>
    rows.length === 1 ? 320 : 18 + (604 * n) / (rows.length - 1);
  const y = (n: number) => 148 - (128 * (n - low)) / (high - low || 1);
  const [picked, pick] = useState(rows.length - 1);
  const cursor = Math.min(picked, rows.length - 1);
  const format = (n: number | null) =>
    view.currency
      ? analyticsMoney(n, view.currency)
      : n === null
        ? "нет данных"
        : whole(n);
  const paths: string[] = [];
  let open = false;
  values.forEach((value, i) => {
    if (value === null) {
      open = false;
      return;
    }
    paths.push((open ? "L" : "M") + x(i) + " " + y(value));
    open = true;
  });
  return (
    <div className="analytics-chart">
      <svg
        viewBox="0 0 640 164"
        role="img"
        aria-label={view.title}
        onPointerMove={(event) => {
          if (event.pointerType === "touch") return;
          const box = event.currentTarget.getBoundingClientRect();
          const fraction =
            (((event.clientX - box.left) * 640) / box.width - 18) / 604;
          pick(
            Math.round(Math.min(1, Math.max(0, fraction)) * (rows.length - 1)),
          );
        }}
      >
        <line
          x1="18"
          x2="622"
          y1={y(0)}
          y2={y(0)}
          className="analytics-gridline"
        />
        <path d={paths.join(" ")} className="analytics-line" />
        {values.map(
          (v, i) =>
            v !== null &&
            (values[i - 1] == null || i === cursor) && (
              <circle
                key={rows[i].date}
                cx={x(i)}
                cy={y(v)}
                r={i === cursor ? 5 : 2}
              />
            ),
        )}
        <line
          x1={x(cursor)}
          x2={x(cursor)}
          y1="12"
          y2="151"
          className="analytics-cursor"
        />
      </svg>
      <div className="analytics-edge">
        <small>{dateLabel(rows[0].date)}</small>
        <small>{dateLabel(rows.at(-1)!.date)}</small>
      </div>
      {rows.length > 1 && (
        <input
          type="range"
          min={0}
          max={rows.length - 1}
          value={cursor}
          aria-label="День на графике"
          onChange={(e) => pick(Number(e.target.value))}
        />
      )}
      <output>
        {dateLabel(rows[cursor].date)} · {format(values[cursor])}
      </output>
      <details>
        <summary>Значения по дням</summary>
        <div className="analytics-table">
          <table>
            <thead>
              <tr>
                <th>Дата (UTC)</th>
                <th>{view.title}</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((r, i) => (
                <tr key={r.date}>
                  <td>{r.date}</td>
                  <td>{format(values[i])}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </details>
    </div>
  );
}

export function Analytics() {
  const [period, setPeriod] = useState("days=30");
  const [report, setReport] = useState<Report>();
  const [error, setError] = useState("");
  const [updated, setUpdated] = useState(0);
  const [selected, select] = useState("registrations");
  const [customStart, setStart] = useState("");
  const [customEnd, setEnd] = useState("");
  const [show, setShow] = useState(false);
  useEffect(() => {
    if (!show) return;
    let live = true;
    setError("");
    setReport(undefined);
    api("admin/analytics?" + period).then(
      (result) => {
        if (live) setReport(result);
      },
      (err) => {
        if (live) setError(err.message);
      },
    );
    return () => {
      live = false;
    };
  }, [period, show, updated]);
  function dateRange(event: FormEvent) {
    event.preventDefault();
    setPeriod(
      String(new URLSearchParams({ start: customStart, end: customEnd })),
    );
  }
  const total = report?.total;
  const views = { ...countViews };
  Object.keys(total?.topups || {}).forEach((method) => {
    views["deposit:" + method] = {
      title: "Пополнения · " + named(method),
      currency: "RUB",
      value: (r) => r.topups[method]?.amount_kopecks ?? 0,
    };
  });
  Object.keys(total?.revenue || {}).forEach((currency) => {
    const options = {
      gross_minor: ["Выручка", currency],
      fee_minor: ["Комиссии платежей", currency],
      cogs_usd_cent: ["Себестоимость", "USD"],
      margin_estimate_minor: ["Маржа продаж (оценка)", currency],
    } as const;
    Object.entries(options).forEach(([key, [title, unit]]) => {
      views[currency + ":" + key] = {
        title: title + " · " + currency,
        currency: unit,
        value: (r) =>
          r.revenue[currency]
            ? r.revenue[currency][key as keyof typeof options]
            : 0,
      };
    });
  });
  const active = selected in views ? selected : "registrations";
  const view = views[active];
  const forecast = report?.forecast;
  return (
    <article className="analytics">
      <h3>Аналитика бизнеса</h3>
      <button type="button" aria-expanded={show} onClick={() => setShow(!show)}>
        {show ? "Свернуть отчёт" : "Открыть отчёт"}
      </button>
      {show && (
        <>
          <div className="row" aria-label="Быстрый выбор периода">
            {[1, 7, 30, 90, 365].map((n) => (
              <button
                type="button"
                key={n}
                aria-pressed={period === "days=" + n}
                onClick={() => setPeriod("days=" + n)}
              >
                {n === 1 ? "Сегодня" : n + " дн."}
              </button>
            ))}
            <button type="button" onClick={() => setUpdated(updated + 1)}>
              Обновить
            </button>
          </div>
          <form className="row" onSubmit={dateRange}>
            <label>
              С{" "}
              <input
                type="date"
                required
                value={customStart}
                onChange={(e) => setStart(e.target.value)}
              />
            </label>
            <label>
              По{" "}
              <input
                type="date"
                required
                min={customStart || undefined}
                value={customEnd}
                onChange={(e) => setEnd(e.target.value)}
              />
            </label>
            <button>Показать период</button>
          </form>
          {error && <p role="alert">{error}</p>}
          {!report && !error && <p role="status">Загружаем отчёт…</p>}
          {report && total && (
            <>
              <p>
                Период: {report.from_date} — {report.to_date} · UTC
              </p>
              <div className="analytics-totals">
                <div>
                  <small>Всего зарегистрировано · сейчас</small>
                  <strong>{whole(report.registered_users)}</strong>
                </div>
                <div>
                  <small>Новые аккаунты</small>
                  <strong>{whole(total.registrations)}</strong>
                </div>
                <div>
                  <small>Уникальные со входом</small>
                  <strong>{whole(total.visitors)}</strong>
                </div>
                <div>
                  <small>Выдано / продлено</small>
                  <strong>
                    {whole(total.purchases)} / {whole(total.renewals)}
                  </strong>
                </div>
                <div>
                  <small>Конверсия пробного периода</small>
                  <strong>
                    {total.converted} / {total.trials}
                    {total.trials
                      ? " · " +
                        ((100 * total.converted) / total.trials).toLocaleString(
                          "ru-RU",
                          { maximumFractionDigits: 1 },
                        ) +
                        "%"
                      : ""}
                  </strong>
                </div>
                <div>
                  <small>Выдано первых пробников за период</small>
                  <strong>{whole(total.trials)}</strong>
                </div>
                <div>
                  <small>Пополнений за период</small>
                  <strong>{whole(Object.values(total.topups).reduce((sum, item) => sum + item.count, 0))}</strong>
                </div>
                <div>
                  <small>Пополнено за период · отдельно от продаж</small>
                  <strong>{analyticsMoney(Object.values(total.topups).reduce((sum, item) => sum + item.amount_kopecks, 0), "RUB")}</strong>
                </div>
              </div>
              <label>
                Показатель{" "}
                <select value={active} onChange={(e) => select(e.target.value)}>
                  {Object.entries(views).map(([key, item]) => (
                    <option key={key} value={key}>
                      {item.title}
                    </option>
                  ))}
                </select>
              </label>
              <Line key={period + active} view={view} rows={report.series} />
              <p>
                Входы считаются по уникальным аккаунтам за период, не по
                VPN-соединениям. До запуска журнала входов история может быть
                неполной. Конверсия: первая платная выдача после первой пробной,
                до конца выбранного периода.
              </p>
              <h4>Зачисленные пополнения</h4>
              {Object.keys(total.topups).length ? (
                <div className="analytics-table">
                  <table>
                    <thead>
                      <tr>
                        <th>Способ</th>
                        <th>Операций</th>
                        <th>Зачислено</th>
                      </tr>
                    </thead>
                    <tbody>
                      {Object.entries(total.topups).map(([method, d]) => (
                        <tr key={method}>
                          <td>{named(method)}</td>
                          <td>{d.count}</td>
                          <td>{analyticsMoney(d.amount_kopecks, "RUB")}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              ) : (
                <p>Нет зачислений за период.</p>
              )}
              <h4>Выручка и себестоимость выданных продаж</h4>
              {Object.keys(total.revenue).length ? (
                <div className="analytics-table">
                  <table>
                    <thead>
                      <tr>
                        <th>Валюта</th>
                        <th>Продаж</th>
                        <th>Выручка</th>
                        <th>Комиссии</th>
                        <th>Себестоимость</th>
                        <th>Маржа продаж*</th>
                      </tr>
                    </thead>
                    <tbody>
                      {Object.entries(total.revenue).map(([currency, f]) => (
                        <tr key={currency}>
                          <td>{currency}</td>
                          <td>{f.sales}</td>
                          <td>{analyticsMoney(f.gross_minor, currency)}</td>
                          <td>
                            {analyticsMoney(f.fee_minor, currency)}
                            {f.fees_unknown > 0 && (
                              <small> · пропущено: {f.fees_unknown}</small>
                            )}
                          </td>
                          <td>
                            {analyticsMoney(f.cogs_usd_cent, "USD")}
                            {f.costs_unknown > 0 && (
                              <small>
                                {" "}
                                · подтверждено{" "}
                                {analyticsMoney(f.cogs_known_usd_cent, "USD")};
                                без данных: {f.costs_unknown}
                              </small>
                            )}
                          </td>
                          <td>
                            {analyticsMoney(f.margin_estimate_minor, currency)}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              ) : (
                <p>Нет выданных платных продаж за период.</p>
              )}
              <p>
                Пополнения не входят в выручку. Белые списки и смена тарифа:{" "}
                {total.traffic} / {total.upgrades}.
              </p>
              <p>
                * Маржа — после прямых комиссий и подтверждённого списания
                поставщика, не чистая прибыль. Не включает комиссии за ввод
                денег на баланс, реферальные выплаты, рекламу и прочие расходы.
                Для RUB используется текущий курс
                {report.fx
                  ? " " + report.fx.rate + " ₽/$ · " + report.fx.date
                  : " (свежий курс недоступен)"}
                . Без исходных данных маржа не выводится.
              </p>
              <h4>Реферальная программа</h4>
              <p>
                {total.referrals} новых рефералов. Начислено комиссий{" "}
                {analyticsMoney(total.referral_commission, "RUB")} и бонусов{" "}
                {analyticsMoney(total.referral_bonus, "RUB")}. Выплачено{" "}
                {analyticsMoney(total.referral_payout, "RUB")}. Начисления и
                выплаты не складываются.
              </p>
              {forecast && (
                <>
                  <h4>Депозит HexPartners · оценка от сегодня</h4>
                  <p>
                    Доступно: {analyticsMoney(forecast.balance_usd_cent, "USD")}
                    . Наблюдаемые списания:{" "}
                    {analyticsMoney(forecast.observed_spend_usd_cent, "USD")} за{" "}
                    {forecast.observed_days} дн.
                  </p>
                  {forecast.estimated_days_left === null ? (
                    <p>Недостаточно данных для прогноза.</p>
                  ) : (
                    <p>
                      При таком темпе хватит примерно на{" "}
                      {forecast.estimated_days_left} дн. Дополнительно к
                      остатку: на 7 дней{" "}
                      {analyticsMoney(forecast.additional_7d_usd_cent, "USD")},
                      на 30 дней{" "}
                      {analyticsMoney(forecast.additional_30d_usd_cent, "USD")}.
                    </p>
                  )}
                  <small>
                    Модель учитывает только зафиксированные списания по выданным
                    операциям за последние полные дни с данными, максимум 30.
                    Внешние списания могут изменить результат.
                  </small>
                </>
              )}
            </>
          )}
        </>
      )}
    </article>
  );
}
