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
  previous_total?: Bucket;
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
  ({
    sbp: "СБП",
    sbp_link: "СБП, вручную",
    crypto: "Крипта, вручную",
    wallet: "Рубли · с баланса",
    unknown: "Метод не записан",
  })[method] ||
  labels[method] ||
  method;
const dateLabel = (iso: string) =>
  new Intl.DateTimeFormat("ru-RU", {
    day: "numeric",
    month: "short",
    timeZone: "UTC",
  }).format(new Date(iso + "T00:00:00Z"));
const topupAmount = (bucket?: Bucket) =>
  Object.values(bucket?.topups || {}).reduce(
    (sum, item) => sum + item.amount_kopecks,
    0,
  );
const topupCount = (bucket?: Bucket) =>
  Object.values(bucket?.topups || {}).reduce(
    (sum, item) => sum + item.count,
    0,
  );
const conversion = (bucket?: Bucket) =>
  bucket?.trials ? (100 * bucket.converted) / bucket.trials : null;
const changeText = (current: number, previous?: number) => {
  if (previous === undefined) return "";
  if (!previous) return current ? "новое значение" : "без изменений";
  const value = ((current - previous) * 100) / previous;
  return `${value > 0 ? "+" : ""}${value.toLocaleString("ru-RU", {
    maximumFractionDigits: 1,
  })}%`;
};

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
    value: topupAmount,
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
    rows.length === 1 ? 320 : 42 + (566 * n) / (rows.length - 1);
  const y = (n: number) => 148 - (118 * (n - low)) / (high - low || 1);
  const [picked, pick] = useState(rows.length - 1);
  const cursor = Math.min(picked, rows.length - 1);
  const format = (n: number | null) =>
    view.currency
      ? analyticsMoney(n, view.currency)
      : n === null
        ? "нет данных"
        : whole(n);
  const paths: string[] = [];
  const areas: string[] = [];
  let open = false;
  let start = 0;
  values.forEach((value, i) => {
    if (value === null) {
      open = false;
      return;
    }
    if (!open) {
      paths.push("M" + x(i) + " " + y(value));
      start = i;
      open = true;
    } else {
      paths.push("L" + x(i) + " " + y(value));
    }
    if (i === values.length - 1 || values[i + 1] === null) {
      areas.push(
        `M${x(start)} ${y(low)} L${x(start)} ${y(value)} ` +
          paths.slice(-(i - start + 1)).join(" ").replace(/^M/, "L") +
          ` L${x(i)} ${y(low)} Z`,
      );
    }
  });
  const grid = [0, 0.5, 1].map((fraction) => low + (high - low) * fraction);
  if (!rows.length) return <p>Нет данных за период.</p>;
  return (
    <div className="analytics-chart">
      <div className="analytics-chart-head">
        <strong>{view.title}</strong>
        <span>Наведите на график или выберите день ползунком</span>
      </div>
      <svg
        viewBox="0 0 640 164"
        role="img"
        aria-label={view.title}
        onPointerMove={(event) => {
          if (event.pointerType === "touch") return;
          const box = event.currentTarget.getBoundingClientRect();
          const fraction =
            (((event.clientX - box.left) * 640) / box.width - 42) / 566;
          pick(
            Math.round(Math.min(1, Math.max(0, fraction)) * (rows.length - 1)),
          );
        }}
      >
        {grid.map((value, index) => (
          <g key={index}>
            <line
              x1="42"
              x2="608"
              y1={y(value)}
              y2={y(value)}
              className="analytics-gridline"
            />
            <text x="0" y={y(value) + 4} className="analytics-axis-label">
              {view.currency ? analyticsMoney(value, view.currency) : whole(value)}
            </text>
          </g>
        ))}
        {areas.map((d, index) => (
          <path key={"area" + index} d={d} className="analytics-area" />
        ))}
        <path d={paths.join(" ")} className="analytics-line" />
        {values.map(
          (v, i) =>
            v !== null && (
              <circle
                key={rows[i].date}
                cx={x(i)}
                cy={y(v)}
                r={i === cursor ? 5 : 2}
                className={i === cursor ? "analytics-point-active" : ""}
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
                <th scope="col">Дата (UTC)</th>
                <th scope="col">{view.title}</th>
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

function Metric({
  label,
  value,
  previous,
  currentNumber,
  previousNumber,
}: {
  label: string;
  value: string;
  previous?: string;
  currentNumber?: number;
  previousNumber?: number;
}) {
  const change =
    currentNumber !== undefined ? changeText(currentNumber, previousNumber) : "";
  return (
    <div className="analytics-metric">
      <small>{label}</small>
      <strong>{value}</strong>
      {previous && (
        <span>
          {change && <b>{change}</b>}
          {change && " · "}было {previous}
        </span>
      )}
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
  const [show, setShow] = useState(true);
  const [loading, setLoading] = useState(false);
  useEffect(() => {
    if (!show) return;
    let live = true;
    setError("");
    setLoading(true);
    api("admin/analytics?" + period)
      .then(
        (result) => {
          if (live) setReport(result);
        },
        (err) => {
          if (live) setError(err.message);
        },
      )
      .finally(() => {
        if (live) setLoading(false);
      });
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
  const previous = report?.previous_total;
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
  const rubRevenue = total?.revenue?.RUB?.gross_minor ?? 0;
  const prevRubRevenue = previous?.revenue?.RUB?.gross_minor;
  const funnel = total
    ? [
        ["Регистрации", total.registrations],
        ["Заходили", total.visitors],
        ["Пробники", total.trials],
        ["Купили после пробника", total.converted],
      ]
    : [];
  const funnelMax = Math.max(1, ...funnel.map(([, value]) => Number(value)));
  return (
    <article className="analytics" aria-busy={loading}>
      <header className="analytics-head">
        <div>
          <p className="analytics-eyebrow">SBAVPN / АНАЛИТИКА</p>
          <h3>Аналитика бизнеса</h3>
          <p>Регистрации, пробники, продажи и пополнения за выбранный период.</p>
        </div>
        <div className="analytics-actions">
          <a
            className="analytics-export"
            href={"/api/admin/analytics.csv?" + period}
            download
          >
            Скачать CSV
          </a>
          <button type="button" aria-expanded={show} onClick={() => setShow(!show)}>
            {show ? "Свернуть отчёт" : "Открыть отчёт"}
          </button>
        </div>
      </header>
      {show && (
        <>
          <div className="analytics-toolbar">
            <div className="row" role="group" aria-label="Быстрый выбор периода">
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
            <form className="analytics-dates" onSubmit={dateRange}>
              <label>
                С
                <input
                  type="date"
                  required
                  value={customStart}
                  onChange={(e) => setStart(e.target.value)}
                />
              </label>
              <label>
                По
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
          </div>
          {error && <p role="alert" className="analytics-error">{error}</p>}
          {loading && <p role="status">Обновляем отчёт…</p>}
          {!report && !error && !loading && <p>Нет данных за выбранный период.</p>}
          {report && total && (
            <>
              <p className="analytics-period">
                Период: {report.from_date} — {report.to_date} · UTC · всего
                зарегистрировано сейчас: {whole(report.registered_users)}
              </p>
              <div className="analytics-metrics">
                <Metric
                  label="Новые аккаунты"
                  value={whole(total.registrations)}
                  previous={previous ? whole(previous.registrations) : undefined}
                  currentNumber={total.registrations}
                  previousNumber={previous?.registrations}
                />
                <Metric
                  label="Уникальные со входом"
                  value={whole(total.visitors)}
                  previous={previous ? whole(previous.visitors) : undefined}
                  currentNumber={total.visitors}
                  previousNumber={previous?.visitors}
                />
                <Metric
                  label="Пробники"
                  value={whole(total.trials)}
                  previous={previous ? whole(previous.trials) : undefined}
                  currentNumber={total.trials}
                  previousNumber={previous?.trials}
                />
                <Metric
                  label="Покупки и продления"
                  value={`${whole(total.purchases)} / ${whole(total.renewals)}`}
                  previous={
                    previous
                      ? `${whole(previous.purchases)} / ${whole(previous.renewals)}`
                      : undefined
                  }
                  currentNumber={total.purchases + total.renewals}
                  previousNumber={
                    previous ? previous.purchases + previous.renewals : undefined
                  }
                />
                <Metric
                  label="Пополнения"
                  value={`${whole(topupCount(total))} · ${analyticsMoney(topupAmount(total), "RUB")}`}
                  previous={
                    previous
                      ? `${whole(topupCount(previous))} · ${analyticsMoney(topupAmount(previous), "RUB")}`
                      : undefined
                  }
                  currentNumber={topupAmount(total)}
                  previousNumber={previous ? topupAmount(previous) : undefined}
                />
                <Metric
                  label="Выручка RUB"
                  value={analyticsMoney(rubRevenue, "RUB")}
                  previous={
                    previous ? analyticsMoney(prevRubRevenue ?? 0, "RUB") : undefined
                  }
                  currentNumber={rubRevenue}
                  previousNumber={prevRubRevenue}
                />
                <Metric
                  label="Конверсия после пробника"
                  value={
                    conversion(total) === null
                      ? "—"
                      : `${total.converted} / ${total.trials} · ${conversion(total)!.toLocaleString("ru-RU", { maximumFractionDigits: 1 })}%`
                  }
                  previous={
                    previous && conversion(previous) !== null
                      ? `${previous.converted} / ${previous.trials} · ${conversion(previous)!.toLocaleString("ru-RU", { maximumFractionDigits: 1 })}%`
                      : undefined
                  }
                />
              </div>
              <section className="analytics-section" aria-label="Воронка клиентов">
                <div className="analytics-section-head">
                  <h4>Воронка клиентов</h4>
                  <small>От регистрации до первой покупки после пробника</small>
                </div>
                <div className="analytics-funnel">
                  {funnel.map(([label, value], index) => {
                    const current = Number(value);
                    const prior = index ? Number(funnel[index - 1][1]) : current;
                    const share = prior ? Math.round((100 * current) / prior) : 0;
                    return (
                      <div className="analytics-funnel-row" key={label}>
                        <span>{label}</span>
                        <div className="analytics-funnel-track" aria-hidden="true">
                          <i style={{ width: `${Math.max(2, (100 * current) / funnelMax)}%` }} />
                        </div>
                        <strong>{whole(current)}</strong>
                        <small>{index ? `${share}% от прошлого шага` : "старт"}</small>
                      </div>
                    );
                  })}
                </div>
              </section>
              <div className="analytics-select-row">
                <label>
                  Показатель на графике
                  <select value={active} onChange={(e) => select(e.target.value)}>
                    {Object.entries(views).map(([key, item]) => (
                      <option key={key} value={key}>
                        {item.title}
                      </option>
                    ))}
                  </select>
                </label>
              </div>
              <Line key={period + active} view={view} rows={report.series} />
              <p className="analytics-note">
                Входы считаются по уникальным аккаунтам за период, не по
                VPN-соединениям. До запуска журнала входов история может быть
                неполной. Конверсия: первая платная выдача после первой пробной,
                до конца выбранного периода. Сравнение — с равным предыдущим
                периодом.
              </p>
              <div className="analytics-grid">
                <section className="analytics-section">
                  <div className="analytics-section-head">
                    <h4>Зачисленные пополнения</h4>
                    <small>Отдельно от продаж подписок</small>
                  </div>
                  {Object.keys(total.topups).length ? (
                    <div className="analytics-table">
                      <table>
                        <thead>
                          <tr>
                            <th scope="col">Способ</th>
                            <th scope="col">Операций</th>
                            <th scope="col">Зачислено</th>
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
                </section>
                <section className="analytics-section">
                  <div className="analytics-section-head">
                    <h4>Реферальная программа</h4>
                    <small>Начисления и выплаты не складываются</small>
                  </div>
                  <div className="analytics-facts">
                    <div><small>Новые рефералы</small><strong>{whole(total.referrals)}</strong></div>
                    <div><small>Комиссии</small><strong>{analyticsMoney(total.referral_commission, "RUB")}</strong></div>
                    <div><small>Бонусы</small><strong>{analyticsMoney(total.referral_bonus, "RUB")}</strong></div>
                    <div><small>Выплачено</small><strong>{analyticsMoney(total.referral_payout, "RUB")}</strong></div>
                  </div>
                </section>
              </div>
              <section className="analytics-section">
                <div className="analytics-section-head">
                  <h4>Выручка и себестоимость выданных продаж</h4>
                  <small>Маржа — оценка после комиссий и подтверждённой себестоимости</small>
                </div>
                {Object.keys(total.revenue).length ? (
                  <div className="analytics-table">
                    <table>
                      <thead>
                        <tr>
                          <th scope="col">Валюта</th>
                          <th scope="col">Продаж</th>
                          <th scope="col">Выручка</th>
                          <th scope="col">Комиссии</th>
                          <th scope="col">Себестоимость</th>
                          <th scope="col">Маржа продаж*</th>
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
                                  {" "}· подтверждено{" "}
                                  {analyticsMoney(f.cogs_known_usd_cent, "USD")};
                                  без данных: {f.costs_unknown}
                                </small>
                              )}
                            </td>
                            <td>{analyticsMoney(f.margin_estimate_minor, currency)}</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                ) : (
                  <p>Нет выданных платных продаж за период.</p>
                )}
              </section>
              <p className="analytics-note">
                Пополнения не входят в выручку. Белые списки и смена тарифа:{" "}
                {total.traffic} / {total.upgrades}. * Маржа — после прямых
                комиссий и подтверждённого списания поставщика, не чистая
                прибыль. Не включает комиссии за ввод денег на баланс,
                реферальные выплаты, рекламу и прочие расходы. Для RUB
                используется текущий курс
                {report.fx
                  ? " " + report.fx.rate + " ₽/$ · " + report.fx.date
                  : " (свежий курс недоступен)"}
                . Без исходных данных маржа не выводится.
              </p>
              {forecast && (
                <section className="analytics-section">
                  <div className="analytics-section-head">
                    <h4>Депозит HexPartners · оценка от сегодня</h4>
                    <small>Модель учитывает только зафиксированные списания</small>
                  </div>
                  <p>
                    Доступно: {analyticsMoney(forecast.balance_usd_cent, "USD")}.
                    Наблюдаемые списания:{" "}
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
                </section>
              )}
            </>
          )}
        </>
      )}
    </article>
  );
}
