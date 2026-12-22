import React, { useEffect, useRef, useState } from "react";
import { ArrowRight, ChevronLeft, ChevronRight } from "lucide-react";
import { dt, money, tg, deadline } from "./shared";

export type Plan = {
  id: number;
  name: string;
  description: string;
  trial: boolean;
  days: number;
  devices: number;
  traffic: number;
  prices: { stars?: number; wallet?: number };
  discount: number;
};

type Access = Pick<
  Plan,
  "id" | "name" | "trial" | "days" | "devices" | "traffic"
> & {
  tid: number;
  created: number;
  end: number;
  used: number;
  transition: boolean;
  link?: string;
  access_notice?: string;
};

type Account = {
  user: { name: string; tg: number; bonus: number; created: number };
  wallet: { kopecks: number };
  can_pay?: boolean;
  invited: number;
  subscriptions: Access[];
  used_trials?: number[];
};

const silver: Record<string, string> = {
  home: "33_home",
  server: "37_server",
  fund: "39_wallet",
  login: "35_profile",
  contacts: "42_support",
  privacy: "46_key",
  terms: "30_layers",
  offer: "38_card",
  refund: "34_arrows",
  about: "28_logo",
  faq: "42_support",
  success: "43_check",
  error: "44_cross",
  subscriptions: "46_key",
  connect: "31_signal",
  profile: "35_profile",
  plans: "41_crown",
  history: "38_card",
  promo: "49_promo",
  referral: "40_gift",
  support: "42_support",
  settings: "36_settings",
  news: "48_bell",
  wallet: "39_wallet",
  layers: "30_layers",
  bolt: "29_bolt",
  infinity: "32_infinity",
  clock: "45_clock",
  devices: "47_devices",
};
export const Artwork = React.createContext<Record<string, string>>({});
export function Cover({ page, title }: { page: string; title: string }) {
  const images = React.useContext(Artwork);
  return (
    <div
      className="screen-cover"
      style={{
        backgroundImage:
          'linear-gradient(95deg,#111e,#0004),url("/assets/' +
          (images.wave || "50_wave.png") +
          '")',
      }}
    >
      <strong>{title}</strong>
      <Silver name={page} />
    </div>
  );
}
export function Silver({ name }: { name: string }) {
  const images = React.useContext(Artwork);
  const asset = silver[name] || silver.about;
  const file = images["icon_" + asset.slice(3)] || asset + ".png";
  return (
    <img
      className="silverIcon"
      src={"/assets/" + file + "?v=graphite"}
      alt=""
      width={32}
      height={32}
    />
  );
}

export function eligiblePlans(plans: Plan[], me: Account) {
  const claimed = new Set(me.used_trials ?? me.subscriptions.map((s) => s.tid));
  return plans.filter((t) =>
    t.trial ? !claimed.has(t.id) : (t.prices.wallet ?? t.prices.stars ?? 0) > 0,
  );
}

const period = (days: number) =>
  ({ 0: "Навсегда", 30: "1 мес.", 90: "3 мес.", 180: "6 мес." })[days] ??
  days + " дн.";
const price = (t: Plan) =>
  Math.floor(
    ((t.prices.wallet || t.prices.stars || 0) * (100 - t.discount)) / 100,
  );
const planIcon = (t: Plan) => {
  if (t.trial) return "referral";
  if (!t.days) return "infinity";
  if (/премиум|premium/i.test(t.name)) return "plans";
  if (/(^|\s)(про|pro)(\s|$)/i.test(t.name)) return "bolt";
  return "layers";
};

function count(n: number, labels: string[]) {
  const unit =
    n % 100 >= 11 && n % 100 <= 14
      ? 2
      : n % 10 === 1
        ? 0
        : n % 10 >= 2 && n % 10 <= 4
          ? 1
          : 2;
  return n + " " + labels[unit];
}
export const devicesText = (n: number) =>
  count(n, ["устройство", "устройства", "устройств"]);
export const daysText = (n: number) => count(n, ["день", "дня", "дней"]);
export const trafficText = (n: number) =>
  (n / 2 ** 30).toLocaleString("ru", { maximumFractionDigits: 2 }) + " ГБ";
const selectFeedback = () => tg()?.HapticFeedback?.selectionChanged();

const tabs = {
  home: "Главная",
  subscriptions: "Подписки",
  connect: "Подключение",
  profile: "Профиль",
};

export function MiniFrame({
  page,
  title,
  banner,
  me,
  children,
  go,
}: {
  page: string;
  title: string;
  banner?: string;
  me: Account;
  children: React.ReactNode;
  go: (target: string) => void;
}) {
  const trail = useRef<string[]>([]);
  useEffect(() => {
    const stack = trail.current;
    const existing = stack.indexOf(page);
    if (page === "home") stack.length = 0;
    else if (existing !== -1) stack.splice(existing);
    // A completed checkout must never be reached via Back from a payment.
    if (page === "order") {
      while (["buy", "fund", "order"].includes(stack.at(-1))) stack.pop();
    }
    stack.push(page);
  }, [page]);

  const back = () =>
    go(trail.current.at(-2) ?? (page === "buy" ? "plans" : "home"));
  useEffect(() => {
    const button = tg()?.BackButton;
    if (!button) return;
    if (page === "home") {
      button.hide();
      return;
    }
    button.onClick(back);
    button.show();
    return () => {
      button.offClick(back);
      button.hide();
    };
  }, [page]);
  return (
    <>
      <main>
        <div className="mini-bar">
          {page === "home" ? (
            <>
              <button className="mini-identity" onClick={() => go("profile")}>
                <Silver name="profile" />
                <span>{me.user.name}</span>
              </button>
              <button
                className="mini-funds"
                onClick={() => go("fund")}
                aria-label="Пополнить баланс"
              >
                <Silver name="wallet" />
                {(me.wallet.kopecks / 100).toLocaleString("ru")} ₽{" "}
                <span aria-hidden="true">+</span>
              </button>
            </>
          ) : (
            <>
              <button aria-label="Назад" className="mini-round" onClick={back}>
                <ChevronLeft />
              </button>
              <h1>{title}</h1>
            </>
          )}
          {page === "support" ? (
            <button
              className="mini-round"
              aria-label="Главная"
              onClick={() => go("home")}
            >
              <Silver name="home" />
            </button>
          ) : (
            <button
              className="mini-round"
              aria-label="Поддержка"
              onClick={() => go("support")}
            >
              <Silver name="support" />
            </button>
          )}
        </div>
        <div key={page} className="enter mini-page">
          {banner ? (
            <img
              className="mini-banner"
              alt=""
              src={banner}
              fetchPriority="high"
            />
          ) : (
            <Cover page={page} title={title} />
          )}
          {children}
        </div>
        <footer className="legal-links" aria-label="Документы SbaVPN">
          <a href="#terms">Пользовательское соглашение</a>
          <a href="#offer">Публичная оферта</a>
          <a href="#privacy">Политика конфиденциальности</a>
        </footer>
      </main>
      <nav className="bottom" aria-label="Навигация">
        {Object.entries(tabs).map(([k, label]) => (
          <button
            key={k}
            className={page === k ? "on" : ""}
            aria-current={page === k ? "page" : undefined}
            onClick={() => go(k)}
          >
            <Silver name={k} />
            {label}
          </button>
        ))}
      </nav>
    </>
  );
}

type PickPlan = (plan: Plan) => void;

function Shortcuts({ items }: { items: [string, string][] }) {
  return (
    <div className="mini-links">
      {items.map(([page, label]) => (
        <a key={page} href={"#" + page}>
          <Silver name={page} />
          <span>{label}</span>
          <ChevronRight />
        </a>
      ))}
    </div>
  );
}

export function MiniHome({
  active,
  now,
  me,
  plans,
  pick,
  connect,
}: {
  active: Access[];
  now: number;
  me: Account;
  plans: Plan[];
  pick: PickPlan;
  connect: (sid: number) => void;
}) {
  const [selected, select] = useState(0);
  const current = active.find((x) => x.id === selected) || active[0];
  const trial = plans.find((t) => t.trial);
  const expired = me.subscriptions.length > 0;
  return (
    <>
      <section className="mini-status">
        {current ? (
          <>
            <a href="#subscriptions" className="mini-status-line">
              <i />
              Подписка активна
              <ChevronRight />
            </a>
            {active.length > 1 && (
              <div className="row">
                {active.map((x) => (
                  <button
                    key={x.id}
                    aria-pressed={x.id === current.id}
                    onClick={() => select(x.id)}
                  >
                    №{x.id}
                  </button>
                ))}
              </div>
            )}
            <h2>{current.name}</h2>
            <div className="mini-stats">
              <div>
                <span>Срок действия</span>
                <strong>
                  {current.days
                    ? deadline(current.end).split(",")[0]
                    : "Навсегда"}
                </strong>
              </div>
              <div>
                <span>Устройства</span>
                <strong>{current.devices}</strong>
              </div>
              {!!current.traffic && (
                <div>
                  <span>Белые списки</span>
                  <strong>
                    {trafficText(Math.max(0, current.traffic - current.used))}{" "}
                    из {trafficText(current.traffic)}
                  </strong>
                </div>
              )}
            </div>
            {!!current.days && (
              <div className="time-left">
                <span>
                  Осталось{" "}
                  {daysText(
                    Math.max(0, Math.ceil((current.end - now) / 86400)),
                  )}
                </span>
                <progress
                  aria-label="Оставшийся срок"
                  max={Math.max(1, current.end - current.created)}
                  value={Math.max(0, current.end - now)}
                />
              </div>
            )}
            {current.access_notice && (
              <div className="access-notice" role="status">
                {current.access_notice}
              </div>
            )}
            {current.transition || current.link ? (
              <button className="primary" onClick={() => connect(current.id)}>
                <Silver name="connect" />
                {current.transition ? "Завершить переход" : "Подключить VPN"}
                <ArrowRight />
              </button>
            ) : (
              <a className="primary" href="#subscriptions">
                Проверить подписку <ArrowRight />
              </a>
            )}
          </>
        ) : (
          <>
            <div className="mini-status-line off">
              <i />
              Нет активной подписки
            </div>
            <h2>
              {trial
                ? daysText(trial.days) + " бесплатно"
                : expired
                  ? "Возобновить доступ"
                  : "Подключить VPN"}
            </h2>
            <p>
              {trial
                ? devicesText(trial.devices) +
                  (trial.traffic
                    ? " · " + trafficText(trial.traffic) + " для белых списков"
                    : "")
                : expired
                  ? "Откройте свои подписки для продления или выберите новый тариф."
                  : "Выберите срок и количество устройств. Ссылка для подключения появится после активации."}
            </p>
            {trial ? (
              <button className="primary" onClick={() => pick(trial)}>
                <Silver name="referral" />
                Попробовать бесплатно
                <ArrowRight />
              </button>
            ) : (
              <a
                className="primary"
                href={expired ? "#subscriptions" : "#plans"}
              >
                <Silver name={expired ? "subscriptions" : "plans"} />
                {expired ? "Мои подписки" : "Выбрать тариф"}
                <ArrowRight />
              </a>
            )}
          </>
        )}
        {current && !current.transition && (
          <a className="mini-browse" href="#subscriptions">
            <Silver name="devices" />
            Устройства
            <ChevronRight />
          </a>
        )}
        {(current || trial || expired) && (
          <a className="mini-browse" href="#plans">
            <Silver name="plans" />
            Все тарифы
            <ChevronRight />
          </a>
        )}
      </section>
      <a className="fund-quick" href="#fund">
        <Silver name="wallet" />
        <span>Пополнить баланс</span>
        <b>{(me.wallet.kopecks / 100).toLocaleString("ru")} ₽</b>
        <ChevronRight />
      </a>
      <div className="mini-shortcuts">
        <a href="#promo">
          <Silver name="promo" />
          <span>Промокод</span>
          <ChevronRight />
        </a>
        <a href="#referral">
          <Silver name="referral" />
          <span>Пригласить друга</span>
          <ChevronRight />
        </a>
      </div>
      <Shortcuts
        items={[
          ["history", "История платежей"],
          ["news", "Новости"],
          ["settings", "Настройки"],
        ]}
      />
    </>
  );
}

export function MiniPlans({
  plans,
  pick,
  selected,
  change,
  category,
  showAll,
  starRate,
}: {
  starRate?: number;
  plans: Plan[];
  pick: PickPlan;
  selected: number | null;
  category: number | null;
  showAll: () => void;
  change: (n: number) => void;
}) {
  const displayPrice = (t: Plan, amount = price(t)) =>
    t.prices.wallet
      ? money(amount, "RUB")
      : starRate
        ? "≈ " + money(amount * starRate, "RUB")
        : money(amount, "XTR");
  const paid = plans.filter((t) => !t.trial);
  const trials = plans.filter((t) => t.trial);
  const focus = paid.find((t) => t.days > 0 && t.id === category);
  const normalize = (value: string) =>
    value.toLowerCase().trim().replace(/\s+/g, " ");
  const terms = Array.from(
    new Set(paid.map((t) => t.days).filter(Boolean)),
  ).sort((a, b) => a - b);
  const lifetime = paid.some((t) => t.days === 0);
  const preferred = terms.includes(30) ? 30 : (terms[0] ?? 0);
  const [lastTerm, remember] = useState(
    selected && terms.includes(selected) ? selected : preferred,
  );
  const days =
    selected !== null && paid.some((t) => t.days === selected)
      ? selected
      : preferred;
  const options = paid
    .filter((t) => t.days === days)
    .sort((a, b) => a.devices - b.devices || price(a) - price(b));
  function select(n: number) {
    if (n) remember(n);
    selectFeedback();
    change(n);
  }
  if (focus) {
    const periods = paid
      .filter((t) => t.days > 0 && normalize(t.name) === normalize(focus.name))
      .sort(
        (a, b) =>
          a.days - b.days || a.devices - b.devices || price(a) - price(b),
      );
    return (
      <div className="mini-catalog">
        <div className="mini-label">
          <h3>{focus.name}</h3>
          <span>Цена за весь срок</span>
        </div>
        {periods.map((t) => (
          <button key={t.id} className="mini-option" onClick={() => pick(t)}>
            <Silver name={planIcon(t)} />
            <span className="mini-name">
              <strong>{daysText(t.days)}</strong>
              <span>
                {devicesText(t.devices)}
                {t.traffic > 0 && " · " + trafficText(t.traffic)}
              </span>
            </span>
            <span className="mini-price">{displayPrice(t)}</span>
            <ChevronRight />
          </button>
        ))}
        <p className="mini-note">ГБ — пакет трафика для белых списков.</p>
        <button onClick={showAll}>
          Все тарифы <ChevronRight />
        </button>
      </div>
    );
  }
  if (!plans.length)
    return (
      <article className="mini-empty">
        <Silver name="plans" />
        <h2>Пока нет доступных тарифов</h2>
        <p>Если заказ уже оплачен, проверьте его статус в истории.</p>
        <a className="primary" href="#history">
          История платежей
        </a>
        <a href="#support">
          Написать в поддержку <ChevronRight />
        </a>
      </article>
    );
  return (
    <div className="mini-catalog">
      {terms.length > 0 && lifetime && (
        <div className="mini-segment" role="group" aria-label="Тип подписки">
          <button aria-pressed={days > 0} onClick={() => select(lastTerm)}>
            <Silver name="clock" />
            На срок
          </button>
          <button aria-pressed={days === 0} onClick={() => select(0)}>
            <Silver name="infinity" />
            Навсегда
          </button>
        </div>
      )}
      {days > 0 && (
        <>
          <div className="mini-label">
            <h3>Срок подписки</h3>
            <span>{daysText(days)}</span>
          </div>
          <div className="mini-terms" role="group" aria-label="Срок подписки">
            {terms.map((n) => (
              <button
                key={n}
                aria-pressed={days === n}
                onClick={() => select(n)}
              >
                {period(n)}
              </button>
            ))}
          </div>
        </>
      )}
      {options.length > 0 && (
        <>
          <div className="mini-label">
            <h3>Тариф</h3>
            <span>{days ? "Цена за весь срок" : "Разовый платёж"}</span>
          </div>
          <div key={days} className="mini-options enter">
            {options.map((t) => (
              <button
                key={t.id}
                className={
                  "mini-option " +
                  (planIcon(t) === "plans" || !days ? "featured" : "")
                }
                onClick={() => pick(t)}
              >
                <Silver name={planIcon(t)} />
                <span className="mini-name">
                  <strong>{t.name}</strong>
                  <span>
                    {devicesText(t.devices)}
                    {t.traffic > 0 && " · " + trafficText(t.traffic)}
                  </span>
                </span>
                <span className="mini-price">
                  {t.discount > 0 && (
                    <del>
                      {displayPrice(t, t.prices.wallet || t.prices.stars)}
                    </del>
                  )}
                  {displayPrice(t)}
                </span>
                <ChevronRight />
              </button>
            ))}
          </div>
          <p className="mini-note">
            {days
              ? "Обычные серверы безлимитны. "
              : "Платите один раз. Подписку продлевать не нужно. "}
            {options.some((t) => t.traffic > 0) &&
              (days
                ? "ГБ — пакет трафика для белых списков."
                : "У пакета трафика для белых списков нет срока действия.")}
          </p>
        </>
      )}
      {trials.map((t) => (
        <button
          key={t.id}
          className="mini-option mini-trial"
          onClick={() => pick(t)}
        >
          <Silver name="referral" />
          <span className="mini-name">
            <strong>Попробовать бесплатно</strong>
            <span>
              {daysText(t.days)} · {devicesText(t.devices)}
              {t.traffic > 0 && " · " + trafficText(t.traffic)}
            </span>
          </span>
          <ChevronRight />
        </button>
      ))}
      {paid.length > 0 && (
        <a className="mini-foot-link" href="#promo">
          <Silver name="promo" />У меня есть промокод
          <ChevronRight />
        </a>
      )}
    </div>
  );
}

export function MiniCheckout({
  balance,
  canPay,
  fund,
  choice,
  quote,
  code,
  setCode,
  sending,
}: {
  choice: Plan & { renew?: number };
  balance: number;
  canPay: boolean;
  fund: () => void;
  quote?: {
    amount: number;
    currency: string;
    extra: number;
    intent?: string;
    rub?: number;
  };
  code: string;
  setCode: (v: string) => void;
  sending: boolean;
}) {
  const wallet = !!choice.prices.wallet && !choice.trial;
  const insufficient = wallet && (quote?.intent || quote?.amount > balance);
  return (
    <>
      <div className="mini-item">
        <Silver name={planIcon(choice)} />
        <div>
          <small>
            {choice.renew
              ? "Продление №" + choice.renew
              : choice.trial
                ? "Пробный доступ"
                : "Подписка"}
          </small>
          <h2>{choice.name}</h2>
        </div>
      </div>
      {choice.description && <p>{choice.description}</p>}
      <dl className="mini-receipt">
        <div>
          <dt>Срок</dt>
          <dd>{choice.days ? daysText(choice.days) : "Навсегда"}</dd>
        </div>
        <div>
          <dt>Устройств</dt>
          <dd>{choice.devices}</dd>
        </div>
        {!!choice.traffic && (
          <div>
            <dt>Белые списки</dt>
            <dd>{trafficText(choice.traffic)}</dd>
          </div>
        )}
        {!choice.trial && (
          <div>
            <dt>Оплата</dt>
            <dd>
              {choice.prices.wallet ? "Рублёвый баланс" : "Telegram Stars"}
            </dd>
          </div>
        )}
        {wallet && (
          <div>
            <dt>На балансе</dt>
            <dd>{balance ? money(balance, "RUB") : "0 ₽"}</dd>
          </div>
        )}
        {quote?.extra > 0 && (
          <div>
            <dt>Дополнительные дни</dt>
            <dd>+{daysText(quote.extra)}</dd>
          </div>
        )}
      </dl>
      {!choice.trial && (
        <label className="mini-code">
          <Silver name="promo" />
          <input
            placeholder="Промокод"
            aria-label="Промокод"
            maxLength={64}
            value={code}
            disabled={sending}
            onChange={(e) => setCode(e.target.value)}
          />
        </label>
      )}
      <div className="mini-total" aria-live="polite">
        <span>{quote ? "Итого" : "Стоимость"}</span>
        <strong>
          {quote
            ? money(quote.amount, quote.currency)
            : money(price(choice), choice.prices.wallet ? "RUB" : "XTR")}
        </strong>
      </div>
      {wallet && !canPay ? (
        <p role="status">Покупка с рублёвого баланса в Mini App отключена.</p>
      ) : insufficient ? (
        <button
          className="primary"
          type="button"
          disabled={sending}
          onClick={fund}
        >
          {quote.intent
            ? "Пополнить на " + quote.rub + " ₽ и купить"
            : "Пополнить баланс"}
          <ArrowRight />
        </button>
      ) : (
        <button className="primary" disabled={sending}>
          {sending
            ? "Подождите…"
            : !quote
              ? !choice.trial && code.trim()
                ? "Применить промокод"
                : "Проверить заказ"
              : quote.amount
                ? "Оформить заказ"
                : "Активировать"}
          <ArrowRight />
        </button>
      )}
      {wallet && (
        <button
          type="button"
          onClick={() => {
            location.hash = "plans";
          }}
        >
          Вернуться к тарифам
        </button>
      )}

    </>
  );
}

export function MiniProfile({
  me,
  children,
}: {
  me: Account;
  children: React.ReactNode;
}) {
  return (
    <>
      <div className="mini-profile">
        <h2>{me.user.name}</h2>
        <p>
          ID {me.user.tg} · С нами с {dt(me.user.created)}
        </p>
      </div>
      {children}
      <div className="mini-shortcuts">
        <a href="#referral">
          <Silver name="referral" />
          <span>Приглашено · {me.invited}</span>
          <ChevronRight />
        </a>
        <a href="#promo">
          <Silver name="promo" />
          <span>Промокоды</span>
          <ChevronRight />
        </a>
      </div>
      <Shortcuts
        items={[
          ["subscriptions", "Мои подписки"],
          ["plans", "Тарифы"],
          ["history", "История платежей"],
          ["settings", "Настройки"],
          ["news", "Новости"],
          ["support", "Поддержка"],
        ]}
      />
    </>
  );
}
