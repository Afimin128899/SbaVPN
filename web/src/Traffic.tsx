import { confirmAction } from "./confirmAction";
import React, { useState } from "react";
import { api, money } from "./shared";

export function Traffic({ sid, reload }) {
  const [packs, set] = useState<any[]>([]),
    [busy, wait] = useState(false),
    [note, message] = useState("");
  async function run(p?) {
    if (busy) return;
    if (
      p &&
      !(await confirmAction(
        "Списать " +
          money(p.amount, "RUB") +
          " с баланса за " +
          p.gb +
          " ГБ для белых списков?",
      ))
    )
      return;
    wait(true);
    message("");
    try {
      if (!p) {
        const list = await api("traffic/" + sid);
        set(list);
        if (!list.length) message("Нет доступных пакетов. Попробуйте позже.");
      } else {
        const result = await api("traffic/" + p.quote, {});
        set([]);
        message(
          {
            pending: "Подключаем пакет. Бот сообщит о результате.",
            issued: "Пакет подключён.",
            refunded: "Сумма возвращена на баланс.",
          }[result.status],
        );
        await reload();
      }
    } catch (e) {
      message(e.message);
    } finally {
      wait(false);
    }
  }
  return (
    <div>
      <button disabled={busy} onClick={() => (packs.length ? set([]) : run())}>
        {busy
          ? "Загрузка…"
          : packs.length
            ? "Скрыть пакеты"
            : "Докупить ГБ · Белые списки"}
      </button>
      {packs.length > 0 && (
        <div className="row">
          {packs.map((p) => (
            <button key={p.quote} disabled={busy} onClick={() => run(p)}>
              {p.gb} ГБ · {money(p.amount, "RUB")}
            </button>
          ))}
        </div>
      )}
      {note && <p role="status">{note}</p>}
    </div>
  );
}

export function TrafficPricing() {
  const [list, set] = useState<any[]>([]),
    [busy, wait] = useState(false),
    [note, message] = useState("");
  async function load(data?) {
    wait(true);
    message("");
    try {
      if (data) {
        await api("admin/action/traffic_prices", { data });
        message("Цены сохранены");
      }
      const items = await api("admin/traffic-prices");
      set(items);
      if (!items.length) message("Поставщик не вернул пакеты");
    } catch (e) {
      message(e.message);
    } finally {
      wait(false);
    }
  }
  return (
    <article>
      <h3>Белые списки</h3>
      <button disabled={busy} onClick={() => load()}>
        {busy ? "Загрузка…" : "Загрузить цены пакетов"}
      </button>
      {list.length > 0 && (
        <form
          onSubmit={(e) => {
            e.preventDefault();
            const data = {};
            for (const [k, v] of new FormData(e.currentTarget).entries())
              if (v !== "") data[k] = Number(v);
            load(data);
          }}
        >
          <p>
            Цена указана в рублях за весь пакет. Укажите 0, чтобы скрыть пакет.
          </p>
          {list.map((p) => (
            <label key={p.key + "-" + p.fixed}>
              {p.group === "term" ? "На срок" : "Навсегда"} · {p.gb} ГБ ·
              закупка ${(p.cost / 100).toFixed(2)} ·{" "}
              {p.amount ? money(p.amount, "RUB") : "Недоступно"}
              <input
                name={p.key}
                required
                type="number"
                step="1"
                min="0"
                max="100000"
                defaultValue={p.fixed ?? ""}
                placeholder="Своя цена, ₽"
              />
            </label>
          ))}
          <button disabled={busy}>Сохранить цены</button>
        </form>
      )}
      {note && <p role="status">{note}</p>}
    </article>
  );
}
