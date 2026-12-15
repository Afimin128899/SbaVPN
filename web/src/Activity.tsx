import { Customer } from "./Operations";
import React, { useEffect, useState } from "react";
import { api, money } from "./shared";

const types = {
  registration: "Регистрация",
  visit: "Вход",
  trial: "Активация пробного периода",
  purchase: "Покупка",
  renew: "Продление",
  deposit: "Пополнение",
  traffic: "Белые списки",
};
const channels = {
  site: "Сайт",
  mini: "Mini App",
  bot: "Бот",
  sbp: "СБП",
  crypto: "Крипта вручную",
  xrocket: "xRocket",
  usdt: "Crypto Pay · USDT",
  ton: "Crypto Pay · TON",
  stars: "Telegram Stars",
  lave: "Lave Pay",
};

export function Activity() {
  const [filter, set] = useState({ days: 7, kind: "", q: "", page: 0 });
  const [result, save] = useState<any>(),
    [error, fail] = useState("");
  const [search, write] = useState("");
  const { days, kind, q, page } = filter;
  useEffect(() => {
    let current = true;
    save(undefined);
    fail("");
    api(
      "admin/activity?" +
        new URLSearchParams({
          days: String(days),
          kind,
          q,
          page: String(page),
        }),
    )
      .then((x) => {
        if (current) save(x);
      })
      .catch((e) => {
        if (current) fail(e.message);
      });
    return () => {
      current = false;
    };
  }, [filter]);
  const s = result?.summary;
  return (
    <article className="activity">
      <div className="row">
        <h3>Активность клиентов</h3>
        <select
          aria-label="Период"
          value={days}
          onChange={(e) =>
            set({ ...filter, days: Number(e.target.value), page: 0 })
          }
        >
          {[1, 7, 30, 90].map((n) => (
            <option key={n} value={n}>
              {n === 1 ? "Сегодня" : n + " дней"}
            </option>
          ))}
        </select>
        <button onClick={() => set({ ...filter })}>Обновить</button>
      </div>
      <form
        className="row"
        onSubmit={(e) => {
          e.preventDefault();
          set({ ...filter, page: 0, q: search.trim() });
        }}
      >
        <input
          aria-label="Клиент"
          value={search}
          maxLength={80}
          onChange={(e) => write(e.target.value)}
          placeholder="Имя, @username или Telegram ID"
        />
        <button>Найти</button>
        {q && (
          <button
            type="button"
            onClick={() => {
              write("");
              set({ ...filter, q: "", page: 0 });
            }}
          >
            Сбросить
          </button>
        )}
      </form>
      {error && <p role="alert">{error}</p>}
      {!error && !result && <p>Загружаем активность…</p>}
      {s && (
        <div className="activity-totals">
          {[
            ["Регистрации", s.registrations],
            ["Заходили", s.visitors],
            ["Пробники", s.trials],
            [
              "После пробника купили",
              result.conversion?.started
                ? result.conversion.converted +
                  " из " +
                  result.conversion.started +
                  " · " +
                  (
                    (100 * result.conversion.converted) /
                    result.conversion.started
                  ).toFixed(1) +
                  "%"
                : "—",
            ],
            ["Покупки", s.purchases],
            ["Продления", s.renewals],
            [
              "Пополнения · " + s.deposits,
              s.kopecks ? money(s.kopecks, "RUB") : "0 ₽",
            ],
          ].map(([label, value]) => (
            <div key={label}>
              <small>{label}</small>
              <strong>{value}</strong>
            </div>
          ))}
        </div>
      )}
      <div className="row">
        <select
          aria-label="Тип события"
          value={kind}
          onChange={(e) => set({ ...filter, kind: e.target.value, page: 0 })}
        >
          <option value="">Все события</option>
          {Object.entries(types).map(([k, label]) => (
            <option key={k} value={k}>
              {label}
            </option>
          ))}
        </select>
      </div>
      {result?.items.map((x) => (
        <div className="activity-event" key={x.kind + x.seq}>
          <div>
            <strong>{x.name || "Пользователь"}</strong>
            {x.uid && <Customer uid={x.uid} />}
            <small>
              {x.username ? "@" + x.username + " · " : ""}ID {x.tg}
            </small>
          </div>
          <div>
            {types[x.kind]}
            <small>
              {["deposit", "visit"].includes(x.kind)
                ? channels[x.detail] || x.detail
                : x.detail}
              {x.hits > 1 ? " × " + x.hits : ""}
            </small>
          </div>
          <div>
            {x.amount > 0 && <strong>{money(x.amount, x.currency)}</strong>}
            <small>
              {new Date(x.ts * 1000).toLocaleString("ru", {
                timeZone: "UTC",
                day: "2-digit",
                month: "2-digit",
                hour: "2-digit",
                minute: "2-digit",
              })}
            </small>
          </div>
        </div>
      ))}
      {result && !result.items.length && <p>Нет событий за этот период.</p>}
      <div className="row">
        {page > 0 && (
          <button onClick={() => set({ ...filter, page: page - 1 })}>
            Назад
          </button>
        )}
        {result?.more && (
          <button onClick={() => set({ ...filter, page: page + 1 })}>
            Далее
          </button>
        )}
      </div>
      <small>
        Даты и время в UTC. Входы сгруппированы за сутки по каждому каналу. Для
        бота учитываются команды запуска и меню. В сумме пополнений учтены
        только зачисленные рубли.
      </small>
    </article>
  );
}
