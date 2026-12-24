import React, { useState } from "react";
import { Check } from "lucide-react";
import { api, currency, labels, money } from "./shared";

export const methodOrder = ["wallet", "xrocket", "usdt", "lave", "ton"];
export const siteMethods = (prices: Record<string, number>) =>
  methodOrder.filter((key) => prices[key] > 0);

export function SiteMethods({
  prices,
  discount,
  method,
  choose,
  disabled,
}: {
  prices: Record<string, number>;
  discount: number;
  method: string;
  choose: (method: string) => void;
  disabled: boolean;
}) {
  return (
    <fieldset className="site-methods" disabled={disabled}>
      <legend>Способ оплаты</legend>
      {siteMethods(prices).map((m) => (
        <button
          key={m}
          type="button"
          aria-pressed={method === m}
          onClick={() => choose(m)}
        >
          <span className="method-dot">{method === m && <Check />}</span>
          <span>{labels[m]}</span>
          <strong>
            {money(
              Math.floor((prices[m] * (100 - discount)) / 100),
              currency[m],
            )}
          </strong>
        </button>
      ))}
    </fieldset>
  );
}

type Status = {
  method: string;
  missing: string[];
  plans: number;
  enabled: boolean;
};
type Review = {
  quote: string;
  methods: string[];
  updated: number;
  plans: {
    id: number;
    name: string;
    days: number;
    devices: number;
    prices: Record<string, number>;
    new: Record<string, number>;
    discount: number;
  }[];
};
export function SitePaymentSetup({
  status,
  refresh,
}: {
  status: Status[];
  refresh: () => Promise<unknown>;
}) {
  const [selected, setSelected] = useState<string[]>([]),
    [markup, setMarkup] = useState("30"),
    [ratio, setRatio] = useState("1"),
    [rubRate, setRubRate] = useState(""),
    [review, setReview] = useState<Review>(),
    [pending, setPending] = useState(false),
    [result, setResult] = useState("");
  const convert = selected.some((m) => currency[m] === "USDT");
  const rubles = selected.includes("wallet");
  function reset() {
    setReview(undefined);
    setResult("");
  }
  async function submit(event: React.FormEvent) {
    event.preventDefault();
    if (pending || !selected.length) return;
    setPending(true);
    setResult("");
    try {
      const updated = await api("admin/site-prices?preview=" + !review, {
        methods: selected,
        markup: Number(markup),
        usdt_per_usd: convert ? ratio.replace(",", ".") : null,
        quote: review?.quote || "",
        ...(rubles ? { rub_per_usd: rubRate.replace(",", ".") } : {}),
      });
      if (!review) setReview(updated);
      else {
        setReview(undefined);
        setSelected([]);
        setResult(
          "Оплата включена. Тарифов с добавленными ценами — " +
            updated.updated +
            ".",
        );
        await refresh();
      }
    } catch (error) {
      setReview(undefined);
      setResult(error.message);
    } finally {
      setPending(false);
    }
  }
  return (
    <details className="site-pricing">
      <summary>Оплата на сайте · СБП, xRocket, Crypto Pay, Lave Pay</summary>
      <p>
        Проверьте доступы и адреса вебхуков в кабинетах провайдеров. Сервер
        показывает наличие настроек. Приём платежей проверяется отдельно.
      </p>
      <form onSubmit={submit}>
        <fieldset disabled={pending}>
          {status.map((row) => (
            <label key={row.method} className="site-provider">
              <input
                type="checkbox"
                checked={selected.includes(row.method)}
                disabled={row.missing.length > 0}
                onChange={(e) => {
                  reset();
                  setSelected(
                    e.target.checked
                      ? [...selected, row.method]
                      : selected.filter((m) => m !== row.method),
                  );
                }}
              />
              <span>
                <strong>{labels[row.method]}</strong>
                <span>
                  {row.enabled ? "Включён" : "Выключен"} · Тарифов с ценой{" "}
                  {row.plans}
                </span>
                {row.missing.length > 0 && (
                  <span>Проверьте в .env — {row.missing.join(", ")}</span>
                )}
                {row.method === "wallet" ? (
                  <span>
                    Пополнение СБП проверяет владелец, вебхук не нужен.
                  </span>
                ) : (
                  <code>
                    {location.origin}/api/hooks/
                    {row.method === "usdt" ? "crypto" : row.method}
                  </code>
                )}
              </span>
            </label>
          ))}
          <div className="fields">
            <label>
              Наценка к себестоимости, %
              <input
                type="number"
                step="1"
                min="0"
                max="1000"
                required
                value={markup}
                onChange={(e) => {
                  reset();
                  setMarkup(e.target.value);
                }}
              />
            </label>
            {rubles && (
              <label>
                ₽ за 1 USD · расчётный курс продавца
                <input
                  inputMode="decimal"
                  pattern="[0-9]+([.,][0-9]{1,4})?"
                  required
                  value={rubRate}
                  onChange={(e) => {
                    reset();
                    setRubRate(e.target.value);
                  }}
                />
              </label>
            )}
            {convert && (
              <label>
                USDT за 1 USD · коэффициент продавца
                <input
                  inputMode="decimal"
                  pattern="[0-9]+([.,][0-9]{1,6})?"
                  required
                  value={ratio}
                  onChange={(e) => {
                    reset();
                    setRatio(e.target.value);
                  }}
                />
              </label>
            )}
          </div>
        </fieldset>
        <p>
          Мастер добавит недостающие цены для активных платных тарифов без
          скидки. Существующие цены сохранятся. После подтверждения выбранные
          способы оплаты включатся и для ранее настроенных цен. Расчётные курсы
          задаются вручную; действующие цены не меняются.
        </p>
        {review && (
          <div className="site-preview">
            {review.plans.map((t) => (
              <div key={t.id}>
                <strong>
                  {t.name} · {t.days ? t.days + " дн." : "Навсегда"} ·{" "}
                  {t.devices} устр.
                </strong>
                {review.methods.map((m) => (
                  <div key={m}>
                    {labels[m]} ·{" "}
                    {t.new[m]
                      ? money(t.new[m], currency[m]) + " (добавить)"
                      : t.prices[m]
                        ? money(t.prices[m], currency[m]) + " (сохранить)"
                        : "Пропуск"}
                  </div>
                ))}
                {!!t.discount && (
                  <div>Скидка {t.discount}% применяется при продаже</div>
                )}
              </div>
            ))}
          </div>
        )}
        <button className="primary" disabled={pending || !selected.length}>
          {pending
            ? "Подождите…"
            : review
              ? "Опубликовать цены и включить оплату"
              : "Проверить цены"}
        </button>
        {result && <p role="status">{result}</p>}
      </form>
    </details>
  );
}

export function TelegramPaymentSetup({
  status,
  refresh,
}: {
  status: {
    enabled: boolean;
    rub_catalog: boolean;
    wallet: boolean;
    plans: number;
    methods: string[];
    minimum: number;
    star_rate: number;
  };
  refresh: () => Promise<unknown>;
}) {
  const [busy, setBusy] = useState(false);
  const [error, fail] = useState("");
  const names = {
    ...labels,
    sbp_link: "СБП, вручную",
    crypto: "Криптовалюта через администратора",
  };
  const ready = status.wallet && status.plans > 0;
  async function change() {
    if (busy) return;
    if (
      !confirm(
        status.enabled
          ? "Отключить новые пополнения и покупки с рублёвого баланса в боте и Mini App? Балансы сохранятся."
          : "Включить рублёвые операции в боте и Mini App? Убедитесь, что для вашего сервиса это разрешено правилами Telegram.",
      )
    )
      return;
    setBusy(true);
    fail("");
    try {
      await api("admin/action/telegram_rub", {
        data: { previous: status.enabled, enabled: !status.enabled },
      });
      await refresh();
    } catch (e) {
      fail(e.message);
    } finally {
      setBusy(false);
    }
  }
  return (
    <details className="site-pricing">
      <summary>
        Оплата в боте и Mini App ·{" "}
        {status.enabled && ready ? "Включена" : "Требует настройки"}
      </summary>
      <p>
        Каталог · {status.rub_catalog ? "рубли" : "Telegram Stars"} · Тарифов с
        рублёвой ценой · {status.plans}
      </p>
      <p>
        Минимум пополнения · {status.minimum} ₽. За 1 звезду зачисляется{" "}
        {money(status.star_rate, "RUB")}.
      </p>
      {!ready && (
        <p>
          В разделе «Оплата на сайте» включите рублёвый баланс. Проверьте цены в
          разделе «Тарифы».
        </p>
      )}
      <p>
        {status.methods.length
          ? "Способы для клиентов · " +
            status.methods.map((k) => names[k]).join(", ")
          : "Нет доступных способов. Проверьте настройки касс, курс и наличие активного владельца."}
      </p>
      <p>
        СБП и ручная криптооплата требуют другого активного владельца для
        проверки перевода. Кнопка ниже сохраняет цены и настройки касс.
      </p>
      <button disabled={busy || (!ready && !status.enabled)} onClick={change}>
        {status.enabled
          ? "Отключить рублёвые операции"
          : "Включить рублёвые операции"}
      </button>
      {error && <p role="alert">{error}</p>}
    </details>
  );
}
