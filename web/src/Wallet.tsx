import React, { useEffect, useRef, useState } from "react";
import { ArrowRight, ChevronRight, RefreshCw, Plus } from "lucide-react";
import { api, dt, labels, mini, money, tg } from "./shared";
import { Silver } from "./mini";

export const rub = (kop: number) => (kop ? money(kop, "RUB") : "0 ₽");

type Request = {
  id: number;
  method: string;
  amount: number;
  status: string;
  created: number;
  url?: string;
  purchase?: { status: string; ref?: string; issued?: number };
};
type Offer = { intent: string; amount: number; rub: number; name: string };
type Profile = {
  wallet: { kopecks: number; minimum?: number };
  topups: Request[];
  funding?: string[];
  star_rate?: number;
  credits?: number;
  can_pay?: boolean;
  manual_crypto?: boolean;
  sbp_enabled?: boolean;
  sbp?: string;
};
type Actions = { me: Profile; reload: () => Promise<void> };
const requestStates = {
  approved: "Баланс пополнен",
  pending: "Ожидает проверки",
  rejected: "Заявка отклонена",
  cancelled: "Заявка отменена",
  expired: "Заявка истекла",
};
const names: Record<string, string> = {
  sbp_link: "СБП, вручную",
  crypto: "Криптовалюта",
  sbp: "СБП, вручную",
  ...labels,
};
const manual = (method: string) => method === "sbp_link" || method === "crypto";
const methodIcons = {
  sbp_link: "history",
  crypto: "wallet",
  xrocket: "bolt",
  ton: "layers",
  usdt: "wallet",
  lave: "history",
  stars: "plans",
};

// Only the API's verified order status can mark a purchase or top-up as successful.
export function payInvoice(url: string, method: string) {
  if (!URL.canParse(url))
    throw Error("Ссылка на счёт некорректна. Обратитесь в поддержку.");
  const link = new URL(url);
  if (link.protocol !== "https:" || link.username || link.password)
    throw Error("Ссылка на счёт некорректна. Обратитесь в поддержку.");
  const sdk = mini && tg();
  if (method === "stars" && sdk?.openInvoice) sdk.openInvoice(url);
  else if (link.host === "t.me" && sdk?.openTelegramLink)
    sdk.openTelegramLink(url);
  else if (sdk?.openLink) sdk.openLink(url);
  else window.open(url, "_blank", "noopener,noreferrer");
}

export function Wallet({
  me,
  reload,
  openFund,
}: Actions & { openFund: () => void }) {
  const [busy, setBusy] = useState(false);
  const [error, fail] = useState("");
  return (
    <section className="wallet balance-card">
      <div>
        <span>
          <Silver name="wallet" /> Мой баланс
        </span>
        <button
          aria-label="Обновить баланс"
          disabled={busy}
          onClick={async () => {
            setBusy(true);
            fail("");
            try {
              await reload();
            } catch {
              fail("Не удалось обновить баланс. Попробуйте ещё раз.");
            } finally {
              setBusy(false);
            }
          }}
        >
          <RefreshCw />
        </button>
      </div>
      <strong>{rub(me.wallet.kopecks)}</strong>
      {error && <p role="alert">{error}</p>}
      {!!me.credits && <p>Для покупок в боте · {me.credits} ед. SbaVPN</p>}
      <button className="primary" onClick={openFund}>
        <Plus /> Пополнить баланс
      </button>
    </section>
  );
}

export function PurchaseProgress({
  purchase,
  openOrder,
}: {
  purchase?: Request["purchase"];
  openOrder: (o: { ref: string }) => void;
}) {
  if (!purchase) return null;
  if (purchase.ref)
    return (
      <button
        className="primary"
        onClick={() => openOrder({ ref: purchase.ref })}
      >
        {purchase.issued ? "Открыть подписку" : "Перейти к заказу"}{" "}
        <ArrowRight />
      </button>
    );
  if (purchase.status === "skipped")
    return (
      <p role="status">
        Условия заказа изменились. Деньги остались на балансе. Выберите тариф
        заново.
      </p>
    );
  if (purchase.status === "ordered")
    return <a href="#history">Заказ в истории платежей</a>;
  return (
    <p role="status">
      Оформляем выбранную подписку. Повторно платить не нужно.
    </p>
  );
}

function ManualRequest({
  onArt,
  item,
  me,
  reload,
  openOrder,
  close,
}: Actions & {
  onArt: (name: string) => void;
  item: Request;
  openOrder: (o: { ref: string }) => void;
  close: () => void;
}) {
  const [current, update] = useState(item);
  const [error, fail] = useState("");
  const [busy, sending] = useState(false);
  const [confirm, ask] = useState(false);
  const [revision, retry] = useState(0);
  const pending = current.status === "pending";
  useEffect(() => {
    onArt(
      pending ? "waiting" : current.status === "approved" ? "success" : "error",
    );
  }, [current.status, pending, onArt]);
  useEffect(() => {
    let alive = true;
    let timer: number;
    let failures = 0;
    async function poll() {
      if (!alive) return;
      if (document.visibilityState === "hidden") {
        timer = window.setTimeout(poll, 12000);
        return;
      }
      try {
        const next: Request = await api("topups/" + item.id);
        if (!alive) return;
        update(next);
        if (failures) fail("");
        failures = 0;
        if (next.status !== "pending" && next.purchase?.status !== "queued") {
          await reload();
          return;
        }
      } catch {
        if (!alive) return;
        fail("Не удалось проверить заявку. Не переводите деньги повторно.");
        if (++failures >= 5) return;
      }
      if (alive) timer = window.setTimeout(poll, failures ? 15000 : 6000);
    }
    const resume = () => {
      if (document.visibilityState === "visible") retry((v) => v + 1);
    };
    void poll();
    document.addEventListener("visibilitychange", resume);
    return () => {
      alive = false;
      clearTimeout(timer);
      document.removeEventListener("visibilitychange", resume);
    };
  }, [item.id, revision, reload]);
  return (
    <article className="fund-request">
      <small>
        {names[current.method]} · Заявка №{current.id}
      </small>
      <h2>{rub(current.amount)}</h2>
      <div role="status">
        {pending
          ? current.url
            ? "Счёт готов. После перевода дождитесь проверки поступления."
            : current.method === "sbp" && me.sbp
              ? me.sbp
              : "Администратор готовит ссылку для оплаты. Счёт появится здесь автоматически."
          : requestStates[current.status] || "Проверяем результат"}
      </div>
      {pending && current.url && (
        <button
          className="primary"
          onClick={() => {
            try {
              payInvoice(current.url, current.method);
            } catch (e) {
              fail(e.message);
            }
          }}
        >
          Оплатить счёт <ArrowRight />
        </button>
      )}
      {error && <p role="alert">{error}</p>}
      {(pending || error) && (
        <button
          onClick={() => {
            fail("");
            retry((v) => v + 1);
          }}
        >
          <RefreshCw /> Проверить заявку
        </button>
      )}
      {pending &&
        (confirm ? (
          <>
            <p>
              Если уже перевели деньги, дождитесь проверки. Отмена заявки не
              отменяет банковский перевод.
            </p>
            <button
              disabled={busy}
              onClick={async () => {
                if (busy) return;
                sending(true);
                try {
                  await api("topups/" + item.id + "/cancel", {});
                  update({ ...current, url: "", status: "cancelled" });
                  retry((v) => v + 1);
                } catch (e) {
                  fail(e.message);
                } finally {
                  sending(false);
                  ask(false);
                }
              }}
            >
              Перевода не было, отменить
            </button>
            <button disabled={busy} onClick={() => ask(false)}>
              Оставить заявку
            </button>
          </>
        ) : (
          <button onClick={() => ask(true)}>Отменить заявку</button>
        ))}
      <PurchaseProgress purchase={current.purchase} openOrder={openOrder} />
      {!pending && <button onClick={close}>К способам пополнения</button>}
      <a href="#support">
        Помощь с оплатой <ChevronRight />
      </a>
    </article>
  );
}

export function Funding({
  onArt,
  me,
  reload,
  finish,
  cancelFinish,
  suggested,
  openOrder,
}: Actions & {
  onArt: (name: string) => void;
  finish?: Offer;
  cancelFinish: () => void;
  suggested?: number;
  openOrder: (o: { ref: string }) => void;
}) {
  const min = me.wallet.minimum || 10;
  const [amount, setAmount] = useState(String(finish?.rub || suggested || min));
  const [provider, select] = useState("");
  const [bill, setBill] = useState<{
    quote: string;
    amount: number;
    currency: string;
    deposit?: number;
  }>();
  const [error, fail] = useState("");
  const [busy, sending] = useState(false);
  const [request, show] = useState<Request>();
  const pending = me.topups.find((t) => t.status === "pending");
  const inFlight = useRef(false);
  const online = ["xrocket", "usdt", "ton", "lave", "stars"].filter((m) =>
    me.funding?.includes(m),
  );
  const methods =
    (me.can_pay ?? !mini)
      ? [
          "sbp_link",
          ...online,
          ...(me.manual_crypto && !pending ? ["crypto"] : []),
        ]
      : [];
  const sbpUnavailable = pending
    ? "Сначала дождитесь проверки текущей заявки или отмените её, если не платили."
    : !me.sbp_enabled
      ? "Нет доступного администратора для проверки СБП. Свой платёж подтверждать нельзя. Обратитесь в поддержку или выберите другой способ."
      : "";
  const selected =
    methods.includes(provider) && !(provider === "sbp_link" && sbpUnavailable);
  useEffect(() => {
    if (!request)
      onArt(
        !selected
          ? "payment"
          : provider === "sbp_link" || provider === "sbp"
            ? "sbp"
            : ["crypto", "ton", "usdt", "xrocket"].includes(provider)
              ? "crypto"
              : "payment",
      );
  }, [request, selected, provider, onArt]);
  useEffect(() => () => onArt("payment"), [onArt]);
  const manualSelected = selected && manual(provider);
  const [whole, fraction = ""] = amount.split(/[.,]/);
  const kopecks = Number(whole) * 100 + Number(fraction.padEnd(2, "0"));
  const n = Number(whole);
  const format = manualSelected ? /^\d{1,6}([.,]\d{1,2})?$/ : /^\d{1,6}$/;
  const max =
    selected && provider === "stars" && me.star_rate
      ? Math.floor((Math.floor(10000000 / me.star_rate) * me.star_rate) / 100)
      : 100000;
  const valid =
    format.test(amount) && kopecks >= min * 100 && kopecks <= max * 100;
  const form = useRef<HTMLFormElement>(null);
  function chooseMethod(next: string) {
    select(next);
    reset();
    window.requestAnimationFrame(() =>
      form.current?.scrollIntoView({ block: "nearest" }),
    );
  }
  function reset() {
    setBill(undefined);
    fail("");
  }
  async function submit(e: React.FormEvent) {
    e.preventDefault();
    if (inFlight.current || !selected || !valid) return;
    inFlight.current = true;
    sending(true);
    fail("");
    const intent = finish?.intent || "";
    try {
      if (manual(provider)) {
        const result = await api("topups", {
          method: provider,
          amount: kopecks,
          intent,
        });
        show({
          id: result.id,
          method: provider,
          status: "pending",
          amount: kopecks,
          created: Date.now() / 1000,
        });
        cancelFinish();
        await reload();
      } else {
        const result = await api("funding", {
          rub: n,
          method: provider,
          quote: bill?.quote || "",
          intent,
        });
        if (result.ref) openOrder(result);
        else if (result.quote) setBill(result);
        else throw Error("Счёт пока недоступен.");
      }
    } catch (e) {
      setBill(undefined);
      fail(e.message);
      if (manual(provider)) void reload().catch(() => undefined);
    } finally {
      inFlight.current = false;
      sending(false);
    }
  }
  if (request)
    return (
      <ManualRequest
        onArt={onArt}
        item={request}
        me={me}
        reload={reload}
        openOrder={openOrder}
        close={() => {
          show(undefined);
          select("");
          reset();
        }}
      />
    );
  return (
    <div className="fund-view">
      <div className="fund-heading">
        <Silver name="wallet" />
        <span>На балансе</span>
        <strong>{rub(me.wallet.kopecks)}</strong>
      </div>
      {pending && (
        <button className="fund-pending" onClick={() => show(pending)}>
          {names[pending.method]} · Заявка №{pending.id} · {rub(pending.amount)}
          <ChevronRight />
        </button>
      )}
      {finish && (
        <article className="fund-consent">
          <b>
            {finish.name} · {rub(finish.amount)}
          </b>
          <p>
            После зачисления спишем {rub(finish.amount)} за выбранную подписку.
            Остаток сохранится на балансе.
          </p>
          <button
            disabled={busy}
            onClick={() => {
              cancelFinish();
              reset();
            }}
          >
            Только пополнить
          </button>
        </article>
      )}
      {methods.length ? (
        <form className="wallet fund-form" onSubmit={submit} ref={form}>
          <fieldset disabled={busy}>
            <legend>Способ оплаты</legend>
            {selected ? (
              <button
                className="fund-chosen"
                type="button"
                onClick={() => chooseMethod("")}
              >
                <Silver name={methodIcons[provider]} />
                <b>{names[provider]}</b>
                <span>Изменить</span>
              </button>
            ) : (
              <div className="fund-methods">
                {methods.map((m) => (
                  <button
                    key={m}
                    type="button"
                    disabled={m === "sbp_link" && !!sbpUnavailable}
                    aria-describedby={
                      m === "sbp_link" && sbpUnavailable
                        ? "sbp-unavailable"
                        : undefined
                    }
                    onClick={() => chooseMethod(m)}
                  >
                    <Silver name={methodIcons[m]} />
                    <span>
                      {names[m]}
                      {manual(m) && <small>Счёт от администратора</small>}
                    </span>
                    <ChevronRight />
                  </button>
                ))}
              </div>
            )}
            {!selected && sbpUnavailable && (
              <p id="sbp-unavailable">{sbpUnavailable}</p>
            )}
          </fieldset>
          {selected && (
            <>
              <label className="fund-input">
                Сумма пополнения, ₽
                <input
                  required
                  inputMode={manualSelected ? "decimal" : "numeric"}
                  min={min}
                  max={max}
                  type={manualSelected ? "text" : "number"}
                  step={1}
                  value={amount}
                  disabled={busy}
                  readOnly={!!finish}
                  onChange={(e) => {
                    setAmount(e.target.value);
                    reset();
                  }}
                />
              </label>
              {!finish && (
                <div className="fund-presets">
                  {[...new Set([min, 100, 300, 500])]
                    .filter((x) => x >= min)
                    .map((x) => (
                      <button
                        type="button"
                        disabled={busy}
                        key={x}
                        aria-pressed={amount === String(x)}
                        onClick={() => {
                          setAmount(String(x));
                          reset();
                        }}
                      >
                        {x} ₽
                      </button>
                    ))}
                </div>
              )}
              {!valid && (
                <p role="alert">
                  Введите {manualSelected ? "сумму" : "целую сумму"} от{" "}
                  {min.toLocaleString("ru")} до {max.toLocaleString("ru")} ₽.
                </p>
              )}
              {provider === "stars" && !!me.star_rate && (
                <p>
                  1 звезда = {rub(me.star_rate)}. Округляем вверх до целой
                  звезды и зачисляем всю сумму.
                </p>
              )}
              {manual(provider) && (
                <p>
                  Администратор пришлёт ссылку на счёт. Зачисление после
                  проверки перевода.
                </p>
              )}
              {bill && selected && (
                <div className="fund-bill" role="status">
                  <span>К оплате {money(bill.amount, bill.currency)}</span>
                  <b>На баланс {rub(bill.deposit || kopecks)}</b>
                </div>
              )}
              {error && <p role="alert">{error}</p>}
              <button
                className="primary"
                type="submit"
                disabled={busy || !selected || !valid}
              >
                {busy
                  ? "Подождите…"
                  : manual(provider)
                    ? "Оставить заявку"
                    : bill
                      ? "Перейти к оплате"
                      : "Рассчитать сумму"}{" "}
                <ArrowRight />
              </button>
            </>
          )}
        </form>
      ) : (
        <article className="fund-request">
          <h3>
            {pending
              ? "У вас есть открытая заявка"
              : "Пополнение пока недоступно"}
          </h3>
          <p>
            {pending
              ? "Проверьте её статус перед новым переводом."
              : me.can_pay === false
                ? "Рублёвые операции в этом приложении отключены. Посмотрите доступные варианты в тарифах."
                : "Сейчас нет доступных способов оплаты. Обновите данные или напишите в поддержку."}
          </p>
          <button onClick={reload}>
            <RefreshCw /> Обновить данные
          </button>
          <a href="#plans">
            Тарифы <ChevronRight />
          </a>
        </article>
      )}
      <div className="fund-nav">
        <a href="#history">История платежей</a>
        <a href="#support">Поддержка</a>
      </div>
      {me.topups.length > 0 && (
        <details>
          <summary>История заявок</summary>
          {me.topups.map((t) => (
            <p key={t.id}>
              №{t.id} · {names[t.method] || t.method} · {dt(t.created)} ·{" "}
              {rub(t.amount)} ·{" "}
              {requestStates[t.status]}
            </p>
          ))}
        </details>
      )}
    </div>
  );
}
