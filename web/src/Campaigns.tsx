import { useEffect, useState } from "react";
import type { FormEvent } from "react";
import { analyticsMoney } from "./Analytics";
import { api, copy } from "./shared";

type Campaign = {
  id: number;
  name: string;
  source: string;
  enabled: boolean;
  link: string | null;
  starts: number;
  registrations: number;
  trials: number;
  buyers: number;
  trial_buyers: number;
  spend: number | null;
  budget_kopecks: number | null;
  cac_kopecks: number | null;
  roi_bp: number | null;
  revenue: Record<string, { gross_minor: number }>;
};
type Data = { campaigns: Campaign[]; from_date: string; to_date: string };
type Sort =
  | "newest"
  | "starts"
  | "registrations"
  | "buyers"
  | "spend"
  | "cac_kopecks"
  | "roi_bp";
const roi = (bp: number | null) =>
  bp === null ? "—" : (bp / 100).toLocaleString("ru-RU") + "%";
const csvField = (field: string | number | null) => {
  let value = String(field ?? "");
  if (typeof field === "string" && /^[\s]*[=+\-@\t\r\n]/.test(value))
    value = "'" + value;
  return '"' + value.replaceAll('"', '""') + '"';
};
const moneyColumn = (n: number | null) =>
  n === null ? "—" : analyticsMoney(n, "RUB");
const grossColumn = (c: Campaign) =>
  Object.entries(c.revenue)
    .map(([currency, value]) => analyticsMoney(value.gross_minor, currency))
    .join(" · ") || "—";
const rubToKopecks = (value: string) => {
  const match = value.trim().match(/^(\d{1,10})(?:[,.](\d{1,2}))?$/);
  if (!match) return null;
  const kopecks =
    Number(match[1]) * 100 + Number((match[2] || "").padEnd(2, "0"));
  return kopecks <= 10 ** 11 ? kopecks : null;
};
const utcToday = () => new Date().toISOString().slice(0, 10);

function exportRows(data: Data, rows: Campaign[]) {
  const csv = [
    [
      "С",
      "По",
      "Кампания",
      "Источник",
      "Статус",
      "Ссылка",
      "Уникальные запуски",
      "Новые аккаунты",
      "Пробные",
      "Покупатели",
      "Купили после пробной",
      "Выручка",
      "Бюджет (коп.)",
      "Расходы (коп.)",
      "CAC (коп.)",
      "ROI (б.п.)",
    ],
    ...rows.map((c) => [
      data.from_date,
      data.to_date,
      c.name,
      c.source,
      c.enabled ? "Активна" : "Выключена",
      c.link,
      c.starts,
      c.registrations,
      c.trials,
      c.buyers,
      c.trial_buyers,
      grossColumn(c),
      c.budget_kopecks,
      c.spend,
      c.cac_kopecks,
      c.roi_bp,
    ]),
  ]
    .map((row) => row.map(csvField).join(";"))
    .join("\r\n");
  const url = URL.createObjectURL(
    new Blob(["\uFEFF", csv], { type: "text/csv;charset=utf-8" }),
  );
  const anchor = Object.assign(document.createElement("a"), {
    href: url,
    download: "sbavpn-campaigns-" + data.from_date + ".csv",
  });
  document.body.appendChild(anchor);
  anchor.click();
  anchor.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}
export function Campaigns() {
  const [open, toggle] = useState(false);
  const [period, setPeriod] = useState("days=30");
  const [refresh, reload] = useState(0);
  const [data, setData] = useState<Data>();
  const [loaded, setLoaded] = useState("");
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [busy, setBusy] = useState(false);
  const [name, setName] = useState("");
  const [source, setSource] = useState("");
  const [budget, setBudget] = useState("");
  const [day, setDay] = useState(utcToday);
  const [spend, setSpend] = useState("");
  const [campaign, setCampaign] = useState<number>();
  const [from, setFrom] = useState("");
  const [until, setUntil] = useState("");
  const [query, setQuery] = useState("");
  const [filter, setFilter] = useState("");
  const [sort, setSort] = useState<Sort>("newest");
  useEffect(() => {
    if (!open) return;
    let active = true;
    setError("");
    api("admin/campaigns?" + period).then(
      (result) => {
        if (active) {
          setData(result);
          setLoaded(period);
        }
      },
      (err) => {
        if (active) setError(err.message);
      },
    );
    return () => {
      active = false;
    };
  }, [open, period, refresh]);
  const shown = loaded === period ? data : undefined;
  const needle = query.trim().toLocaleLowerCase("ru");
  const filtered = (shown?.campaigns || [])
    .filter(
      (c) =>
        (!filter || (filter === "active") === c.enabled) &&
        (c.name + " " + c.source).toLocaleLowerCase("ru").includes(needle),
    )
    .sort((a, b) => {
      if (sort === "newest") return b.id - a.id;
      const aVal = a[sort],
        bVal = b[sort];
      if (aVal === null) return bVal === null ? b.id - a.id : 1;
      if (bVal === null) return -1;
      return (
        (sort === "cac_kopecks" ? aVal - bVal : bVal - aVal) || b.id - a.id
      );
    });
  async function change(
    path: string,
    args: unknown,
    apply: (result: any) => void,
    message: string,
  ) {
    if (busy) return;
    setBusy(true);
    setError("");
    setNotice("");
    try {
      apply(await api("admin/campaigns" + path, args));
      reload((n) => n + 1);
      setNotice(message);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Не удалось сохранить");
    } finally {
      setBusy(false);
    }
  }
  function newCampaign(e: FormEvent) {
    e.preventDefault();
    const budget_kopecks = budget.trim() ? rubToKopecks(budget) : null;
    if (budget.trim() && budget_kopecks === null) {
      setError("Проверьте сумму бюджета в рублях");
      return;
    }
    void change(
      "",
      { name, source, budget_kopecks },
      (c) => {
        setName("");
        setSource("");
        setBudget("");
        setFilter("");
        setQuery("");
        setSort("newest");
        setCampaign(c.id);
      },
      "Ссылка создана",
    );
  }
  function saveSpend(e: FormEvent) {
    e.preventDefault();
    const kopecks = rubToKopecks(spend);
    if (kopecks === null) {
      setError(
        "Проверьте сумму расхода: рубли, не более двух знаков после запятой",
      );
      return;
    }
    void change(
      "/spend",
      { id: campaign, day, kopecks },
      () => setSpend(""),
      "Расход за день сохранён",
    );
  }
  return (
    <article className="analytics">
      <h3>Рекламные кампании</h3>
      <button type="button" aria-expanded={open} onClick={() => toggle(!open)}>
        {open ? "Свернуть кампании" : "Открыть кампании"}
      </button>
      {open && (
        <>
          <form className="row" onSubmit={newCampaign}>
            <label>
              Кампания{" "}
              <input
                required
                maxLength={80}
                value={name}
                onChange={(e) => setName(e.target.value)}
                placeholder="Декабрьская реклама"
              />
            </label>
            <label>
              Источник{" "}
              <input
                required
                maxLength={60}
                value={source}
                onChange={(e) => setSource(e.target.value)}
                placeholder="Канал Telegram"
              />
            </label>

            <label>
              Плановый бюджет, ₽
              <input
                inputMode="decimal"
                value={budget}
                onChange={(e) => setBudget(e.target.value)}
              />
            </label>
            <button disabled={busy}>Создать ссылку</button>
          </form>
          <p>
            Считаем первый запуск каждого аккаунта по этой ссылке Telegram.
            Клики, не дошедшие до бота, не видны. Кампания закрепляется только
            при первой регистрации и не заменяет личную реферальную ссылку.
          </p>
          <div className="row" aria-label="Период кампаний">
            {[7, 30, 90, 365].map((n) => (
              <button
                type="button"
                key={n}
                aria-pressed={period === "days=" + n}
                onClick={() => setPeriod("days=" + n)}
              >
                {n} дн.
              </button>
            ))}
          </div>
          <form
            className="row"
            onSubmit={(e) => {
              e.preventDefault();
              setPeriod(
                String(new URLSearchParams({ start: from, end: until })),
              );
            }}
          >
            <label>
              С{" "}
              <input
                type="date"
                required
                value={from}
                max={utcToday()}
                onChange={(e) => setFrom(e.target.value)}
              />
            </label>
            <label>
              По{" "}
              <input
                type="date"
                required
                value={until}
                min={from || undefined}
                max={utcToday()}
                onChange={(e) => setUntil(e.target.value)}
              />
            </label>
            <button>Показать период</button>
          </form>
          <div className="row">
            <label>
              Название или источник{" "}
              <input value={query} onChange={(e) => setQuery(e.target.value)} />
            </label>
            <label>
              Статус{" "}
              <select
                value={filter}
                onChange={(e) => setFilter(e.target.value)}
              >
                <option value="">Любой</option>
                <option value="active">Активные</option>
                <option value="archived">Выключенные</option>
              </select>
            </label>
            <label>
              Сортировка{" "}
              <select
                value={sort}
                onChange={(e) => setSort(e.target.value as Sort)}
              >
                <option value="newest">Сначала новые</option>
                <option value="starts">По запускам</option>
                <option value="registrations">По регистрациям</option>
                <option value="buyers">По покупателям</option>
                <option value="spend">По расходам</option>
                <option value="cac_kopecks">По минимальному CAC</option>
                <option value="roi_bp">По максимальному ROI</option>
              </select>
            </label>
            <button
              type="button"
              disabled={!shown || !filtered.length}
              onClick={() => shown && exportRows(shown, filtered)}
            >
              Скачать CSV
            </button>
          </div>
          {error && <p role="alert">{error}</p>}
          {notice && <p role="status">{notice}</p>}
          {!shown && !error && <p role="status">Загружаем кампании…</p>}
          {shown && (
            <>
              <p>
                Период: {shown.from_date} — {shown.to_date} · UTC
              </p>
              {filtered.length ? (
                <div className="analytics-table">
                  <table>
                    <thead>
                      <tr>
                        <th>Название / источник</th>
                        <th>Уникальные запуски</th>
                        <th>Регистрации</th>
                        <th>Пробные</th>
                        <th>Покупатели</th>
                        <th>Выручка</th>
                        <th>Бюджет</th>
                        <th>Расходы</th>
                        <th>CAC</th>
                        <th>ROI*</th>
                        <th>Действия</th>
                      </tr>
                    </thead>
                    <tbody>
                      {filtered.map((c) => (
                        <tr key={c.id}>
                          <td>
                            <strong>{c.name}</strong>
                            <br />
                            {c.source}
                            {!c.enabled && <small> · Выключена</small>}
                          </td>
                          <td>{c.starts}</td>
                          <td>{c.registrations}</td>
                          <td>{c.trials}</td>
                          <td>
                            {c.buyers}
                            {c.trial_buyers > 0 && (
                              <small> · после пробной: {c.trial_buyers}</small>
                            )}
                          </td>
                          <td>{grossColumn(c)}</td>
                          <td>{moneyColumn(c.budget_kopecks)}</td>
                          <td>{moneyColumn(c.spend)}</td>
                          <td>{moneyColumn(c.cac_kopecks)}</td>
                          <td>{roi(c.roi_bp)}</td>
                          <td>
                            {c.link && (
                              <button
                                type="button"
                                onClick={() => copy(c.link!)}
                              >
                                Копировать ссылку
                              </button>
                            )}
                            <button
                              type="button"
                              onClick={() => setCampaign(c.id)}
                            >
                              Расход
                            </button>
                            <button
                              type="button"
                              disabled={busy}
                              onClick={() =>
                                change(
                                  "/status",
                                  { id: c.id, enabled: !c.enabled },
                                  () => {},
                                  c.enabled
                                    ? "Кампания выключена"
                                    : "Кампания включена",
                                )
                              }
                            >
                              {c.enabled ? "Выключить" : "Включить"}
                            </button>
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              ) : (
                <p>Кампаний по этому фильтру нет.</p>
              )}
              {shown.campaigns.length > 0 && (
                <form className="row" onSubmit={saveSpend}>
                  <label>
                    Расход кампании{" "}
                    <select
                      required
                      value={campaign ?? ""}
                      onChange={(e) =>
                        setCampaign(Number(e.target.value) || undefined)
                      }
                    >
                      <option value="">Выберите кампанию</option>
                      {shown.campaigns.map((c) => (
                        <option value={c.id} key={c.id}>
                          {c.name}
                        </option>
                      ))}
                    </select>
                  </label>
                  <label>
                    Дата расхода{" "}
                    <input
                      required
                      type="date"
                      value={day}
                      max={utcToday()}
                      onChange={(e) => setDay(e.target.value)}
                    />
                  </label>
                  <label>
                    Сумма, ₽{" "}
                    <input
                      required
                      inputMode="decimal"
                      value={spend}
                      onChange={(e) => setSpend(e.target.value)}
                    />
                  </label>
                  <button disabled={busy}>Сохранить расход за день</button>
                </form>
              )}
              <p>
                Расходы вводятся вручную: новая сумма за тот же день заменяет
                прежнюю. CAC — расходы на одного нового платящего клиента.
                Покупка возможна без пробного периода.
              </p>
              <small>
                * ROI — оценка по марже рублёвых продаж новых пользователей
                кампании минус затраты на рекламу, делённые на эти затраты.
                Другие валюты, недостающие комиссии или себестоимость не
                подставляются. Реферальные выплаты, комиссии за ввод денег и
                накладные расходы не входят.
              </small>
            </>
          )}
        </>
      )}
    </article>
  );
}
