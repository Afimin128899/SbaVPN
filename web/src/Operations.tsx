import React, { useState } from "react";
import { api, dt, money } from "./shared";
const states = {
  pending: "В обработке",
  issued: "Выдано",
  active: "Активна",
  approved: "Подтверждено",
  rejected: "Отклонено",
  paid: "Оплачено",
  expired: "Истекло",
  credited: "Зачислено",
  cancelled: "Отменено",
  refunded: "Возвращено",
};
export function Customer({ uid }: { uid: number }) {
  const [x, set] = useState<any>(),
    [error, fail] = useState("");
  return (
    <details
      onToggle={async (e) => {
        if (e.currentTarget.open) {
          try {
            set(await api("admin/customer/" + uid));
            fail("");
          } catch (e) {
            fail(e.message);
          }
        }
      }}
    >
      <summary>Клиент №{uid}</summary>
      {error ||
        (!x ? (
          "Загрузка…"
        ) : (
          <>
            <p>
              {x.name} · ID {x.tg} · {x.blocked ? "Заблокирован" : "Активен"}
            </p>
            <strong>Баланс · {(x.balance / 100).toLocaleString("ru")} ₽</strong>
            {[
              ["subscriptions", "Подписки"],
              ["devices", "Устройства"],
              ["orders", "Заказы"],
              ["topups", "Ручные пополнения"],
              ["tickets", "Поддержка"],
            ].map(([key, title]) => (
              <details key={key}>
                <summary>
                  {title} · {x[key].length}
                </summary>
                {x[key].map((r, i) => (
                  <p key={i}>
                    {key === "devices" ? (
                      "№" + r.sid + " · " + r.name
                    ) : (
                      <>
                        №{r.id} · {dt(r.created)} ·{" "}
                        {states[r.status] || r.status || r.category}{" "}
                        {r.end ? "до " + dt(r.end) : ""}{" "}
                        {r.amount ? money(r.amount, r.currency || "RUB") : ""}{" "}
                        {r.method}
                      </>
                    )}
                  </p>
                ))}
              </details>
            ))}
          </>
        ))}
    </details>
  );
}
export function Operations() {
  const [list, save] = useState<any[]>(),
    [msg, set] = useState(""),
    [busy, lock] = useState(false);
  async function run(x?: any, action?: string) {
    if (busy) return;
    let reference = "";
    if (
      action === "hold" &&
      !confirm("Остановить выдачу для ручного возврата через кассу?")
    )
      return;
    if (action === "refund") {
      if (!["prepaid", "wallet"].includes(x.method) && x.kind === "order") {
        reference =
          prompt(
            "После фактического возврата через кассу введите номер операции",
          )?.trim() || "";
        if (!reference) return;
      } else if (!confirm("Вернуть средства на баланс клиента?")) return;
    }
    lock(true);
    set("");
    try {
      if (x) {
        const r = await api("admin/action/resolve", {
          id: x.id,
          data: { kind: x.kind, action, reference },
        });
        set(
          "№" +
            x.id +
            " · " +
            ({
              failed: "Поставщик подтвердил отказ",
              queued: "В очереди",
              done: "Выполнено",
              unknown: "Нужна ручная сверка",
              refunded: "Возврат зарегистрирован",
              hold: "Выдача остановлена",
              not_found: "Операция не найдена",
              in_progress: "В обработке",
            }[r.status] || r.status) +
            " " +
            (r.ref || ""),
        );
      }
      save(await api("admin/problems"));
    } catch (e) {
      set(e.message);
    } finally {
      lock(false);
    }
  }
  return (
    <article>
      <h3>Задержанные заказы</h3>
      <button disabled={busy} onClick={() => run()}>
        Проверить очередь
      </button>
      <p role="status" style={{ overflowWrap: "anywhere" }}>
        {msg}
      </p>
      {list?.length === 0 && <p>Задержек нет</p>}
      {list?.map((x) => (
        <section key={x.kind + x.id}>
          <h4>
            №{x.id} · {money(x.amount, x.currency)} · {x.method}
          </h4>
          <Customer uid={x.uid} />
          <p>
            {dt(x.created)} · Попыток {x.attempts || 0} · {x.error}
          </p>
          <div className="row">
            {[
              ["check", "Сверить"],
              ...(x.error === "refund_hold" ? [] : [["retry", "Повторить"]]),
              ...(x.amount > 0
                ? x.kind === "traffic" ||
                  ["prepaid", "wallet"].includes(x.method)
                  ? [["refund", "Вернуть на баланс"]]
                  : x.error === "refund_hold"
                    ? [["refund", "Записать возврат"]]
                    : [["hold", "Остановить для возврата"]]
                : []),
            ].map(([a, label]) => (
              <button key={a} disabled={busy} onClick={() => run(x, a)}>
                {label}
              </button>
            ))}
          </div>
        </section>
      ))}
    </article>
  );
}
