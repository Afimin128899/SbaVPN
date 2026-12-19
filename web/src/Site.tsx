import React from "react";
import { ArrowUpRight, ArrowRight, ChevronRight, Send } from "lucide-react";
import { currency, money } from "./shared";
import { Silver, daysText, devicesText, trafficText } from "./mini";
import { siteMethods } from "./sitePayments";

type Offer = {
  id: number;
  name: string;
  description: string;
  days: number;
  devices: number;
  trial: boolean;
  traffic: number;
  discount: number;
  prices: Record<string, number>;
};
const term = (days: number) =>
  ({ 30: "1 месяц", 90: "3 месяца", 180: "6 месяцев", 0: "Навсегда" })[days] ??
  daysText(days);
const symbol = (t: Offer) =>
  !t.days
    ? "infinity"
    : t.devices >= 10
      ? "plans"
      : t.devices >= 5
        ? "bolt"
        : "layers";
export function SiteHero({
  bot,
  trial,
  pick,
  img,
  active,
}: {
  bot: string;
  trial?: Offer;
  pick: (t: Offer) => void;
  img: (k: string) => string;
  active: boolean;
}) {
  const telegram = /^[a-z0-9_]{3,32}$/i.test(bot) && "https://t.me/" + bot;
  return (
    <section className="hero">
      <div className="hero-copy">
        {trial ? (
          <button className="trial-link" onClick={() => pick(trial)}>
            <Silver name="referral" /> {daysText(trial.days)} бесплатно
            <ChevronRight />
          </button>
        ) : (
          <a
            className="trial-link"
            href={active ? "#subscriptions" : "#connect"}
          >
            <Silver name={active ? "subscriptions" : "devices"} />
            {active ? "Мои подписки" : "Как подключиться"} <ChevronRight />
          </a>
        )}
        <h1>
          Один VPN для
          <br />
          <span>ваших устройств</span>
        </h1>
        <p>
          Подключайте телефон, компьютер и телевизор по одной ссылке. Управляйте
          подпиской на сайте и в Telegram.
        </p>
        <div className="row">
          <a className="primary" href={active ? "#connect" : "#plans"}>
            {active ? "Подключить VPN" : "Выбрать тариф"} <ArrowRight />
          </a>
          {telegram ? (
            <a
              className="hero-telegram"
              href={telegram}
              target="_blank"
              rel="noreferrer"
            >
              <Send />
              Открыть в Telegram
            </a>
          ) : (
            <a href="#about">
              Возможности <ArrowUpRight />
            </a>
          )}
        </div>
      </div>
      <div className="metal" aria-hidden="true">
        <img alt="" src={img("orbit")} fetchPriority="high" />
        <img alt="" src={img("logo")} fetchPriority="high" />
      </div>
    </section>
  );
}

export function SitePlans({
  plans,
  trial,
  pick,
  duration,
  setDuration,
  seats,
  setSeats,
  landing,
}: {
  plans: Offer[];
  trial?: Offer;
  pick: (t: Offer) => void;
  duration: number | null;
  setDuration: (n: number) => void;
  seats: number;
  setSeats: (n: number) => void;
  landing: boolean;
}) {
  const paid = plans.filter((t) => !t.trial && siteMethods(t.prices).length);
  const periods = Array.from(new Set(paid.map((t) => t.days))).sort(
    (a, b) => (a || Infinity) - (b || Infinity),
  );
  const selected =
    duration !== null && periods.includes(duration)
      ? duration
      : periods.includes(30)
        ? 30
        : periods[0];
  const options = paid
    .filter((t) => t.days === selected)
    .sort((a, b) => a.devices - b.devices);
  const counts = Array.from(new Set(options.map((t) => t.devices)));
  const count = counts.includes(seats) ? seats : 0;
  const filtered = options.filter((t) => !count || t.devices === count);
  return (
    <section className="site-plans" aria-label="Тарифы">
      <div className="catalog-header">
        <h2>{landing ? "Тарифы" : "Выберите тариф"}</h2>
        {periods.length > 1 && (
          <div className="term-options" role="group" aria-label="Срок подписки">
            {periods.map((n) => (
              <button
                key={n}
                onClick={() => {
                  setDuration(n);
                  setSeats(0);
                }}
                aria-pressed={selected === n}
              >
                {term(n)}
              </button>
            ))}
          </div>
        )}
        {counts.length > 1 && (
          <div
            className="choice-row seat-picker"
            role="group"
            aria-label="Количество устройств"
          >
            {[0, ...counts].map((n) => (
              <button
                type="button"
                aria-label={n ? devicesText(n) : "Все устройства"}
                key={n}
                aria-pressed={count === n}
                onClick={() => setSeats(n)}
              >
                {n || "Все устройства"}
              </button>
            ))}
          </div>
        )}
      </div>
      <div className="cards price-grid" key={selected} aria-live="polite">
        {filtered.map((t) => {
          const m = siteMethods(t.prices)[0];
          const total = Math.floor((t.prices[m] * (100 - t.discount)) / 100);
          return (
            <article key={t.id} className="offer">
              <div className="offer-head">
                <Silver name={symbol(t)} />
                <h3>{t.name}</h3>
                {t.discount > 0 && <span>−{t.discount}%</span>}
              </div>
              <div className="offer-price">
                <strong>{money(total, currency[m])}</strong>
                <span>{t.days ? "за " + daysText(t.days) : "один платёж"}</span>
              </div>
              {t.description && <p>{t.description}</p>}
              <div className="included">
                <span>
                  <Silver name="devices" />
                  {devicesText(t.devices)}
                </span>
                {!!t.traffic && (
                  <span>
                    <Silver name="bolt" />
                    Белые списки · {trafficText(t.traffic)}
                  </span>
                )}
              </div>
              <button className="primary" onClick={() => pick(t)}>
                Выбрать <ArrowUpRight />
              </button>
            </article>
          );
        })}
      </div>
      {trial && (
        <button className="trial-offer" onClick={() => pick(trial)}>
          <Silver name="referral" />
          <span>
            <b>Пробный период</b>
            <span>
              {daysText(trial.days)} бесплатно · {devicesText(trial.devices)}
              {trial.traffic > 0 && " · " + trafficText(trial.traffic)}
            </span>
          </span>
          <ArrowRight />
        </button>
      )}
      {!paid.length && !trial && (
        <article className="mini-empty">
          <h3>Пока нет доступных тарифов</h3>
          <a href="#support">
            Написать в поддержку <ArrowRight />
          </a>
        </article>
      )}
    </section>
  );
}

export function SiteFeatures() {
  return (
    <section className="site-features">
      {[
        [
          "devices",
          "Как подключиться",
          "Настройка Happ, INCY и v2RayTun для вашего устройства.",
          "connect",
        ],
        [
          "clock",
          "Контроль срока",
          "Выберите, когда получать напоминания о подписке и остатке ГБ.",
          "settings",
        ],
        [
          "support",
          "Поддержка",
          "Задайте вопрос и следите за ответом в своём кабинете.",
          "support",
        ],
        [
          "server",
          "Состояние сети",
          "Проверьте доступность серверов перед подключением.",
          "server",
        ],
      ].map(([icon, title, description, page]) => (
        <a href={"#" + page} key={page}>
          <Silver name={icon} />
          <span>
            <b>{title}</b>
            <span>{description}</span>
          </span>
          <ArrowUpRight />
        </a>
      ))}
    </section>
  );
}
