import React, { useState } from "react";
import { api, file } from "./shared";

type Rule = { label: string; emoji: string; order: number; hide: boolean };
type Screen = {
  enabled: boolean;
  heading: string;
  body: string;
  intro: string;
  emoji: string;
  asset: string;
  upload: string;
  keep_photo: boolean;
  photo?: string;
  buttons: Record<string, Rule>;
};
type Meta = {
  section: string;
  default_asset: string;
  title_editable: boolean;
  body_editable: boolean;
  assets: string[];
  button_keys: string[];
};
type State = { version: string; screen: Partial<Screen> };

const titles: Record<string, string> = {
  home: "Главное меню",
  buy: "Купить VPN",
  plans: "Тарифы",
  subscriptions: "Подписки",
  profile: "Профиль",
  payment: "Платежи",
  sbp: "СБП",
  card: "Карта",
  crypto: "Криптовалюта",
  waiting: "Ожидание",
  success: "Успех",
  error: "Ошибка",
  active: "Доступ активен",
  renew: "Продление",
  expired: "Срок истёк",
  connect: "Подключение",
  devices: "Устройства",
  referral: "Приглашения",
  promo: "Промокод",
  support: "Поддержка",
  faq: "Инструкция",
  settings: "Настройки",
  news: "Новости",
  menu: "Баннер меню",
  about: "О сервисе",
  maintenance: "Технические работы",
};
const buttons: Record<string, string> = {
  "cb:buy": "Купить VPN",
  "cb:trial": "Пробный доступ",
  "cb:fund": "Пополнить баланс",
  "cb:subscriptions": "Мои подписки",
  "cb:balance": "Баланс и оплата",
  "cb:promo": "Промокод",
  "cb:referral": "Пригласить друзей",
  "cb:profile": "Мой профиль",
  "cb:support": "Помощь",
  "cb:menu": "Главное меню",
  "cb:help": "Подключение",
  "cb:news": "Новости",
  "cb:settings": "Настройки",
  "cb:login": "Вход на сайт",
  "web:home": "Открыть приложение",
  "web:support": "Создать обращение",
  "web:connect": "Инструкция в приложении",
  "cb:order": "Статус заказа",
  "cb:sub": "Карточка подписки",
  "cb:plan": "Карточка тарифа",
};
const emptyRule: Rule = { label: "", emoji: "", order: 0, hide: false };
const empty: Screen = {
  enabled: true,
  heading: "",
  body: "",
  intro: "",
  emoji: "",
  asset: "",
  upload: "",
  keep_photo: false,
  buttons: {},
};
function fromServer(state: State): Screen {
  return { ...empty, ...state.screen, keep_photo: Boolean(state.screen.photo) };
}
function payload(screen: Screen) {
  const { photo: _photo, ...rest } = screen;
  return rest;
}

export function BotEditor() {
  const [meta, setMeta] = useState<Meta[]>([]);
  const [section, setSection] = useState("");
  const [version, setVersion] = useState("");
  const [form, setForm] = useState<Screen>(empty);
  const [preview, setPreview] = useState<Partial<Screen>>();
  const [key, setKey] = useState("");
  const [result, setResult] = useState("");
  const [loading, setLoading] = useState(false);
  const item = meta.find((x) => x.section === section);
  const endpoint = "admin/bot-editor/";

  async function load(name: string) {
    setSection(name);
    setPreview(undefined);
    setResult("");
    setVersion("");
    setKey("");
    setLoading(true);
    try {
      const current: State = await api(endpoint + name);
      setForm(fromServer(current));
      setVersion(current.version);
    } catch (e) {
      setResult(e.message);
    } finally {
      setLoading(false);
    }
  }

  async function begin() {
    if (meta.length || loading) return;
    try {
      const listing: Meta[] = await api("admin/bot-editor");
      setMeta(listing);
      if (listing.length)
        await load(
          listing.find((x) => x.section === "home")?.section ||
            listing[0].section,
        );
    } catch (e) {
      setResult(e.message);
    }
  }

  function change(delta: Partial<Screen>) {
    setForm({ ...form, ...delta });
    setPreview(undefined);
    setResult("");
  }

  function rule(name: string, delta: Partial<Rule>) {
    change({
      buttons: {
        ...form.buttons,
        [name]: { ...(form.buttons[name] || emptyRule), ...delta },
      },
    });
  }

  async function write(mode: "preview" | "save" | "reset") {
    if (loading || !version) return;
    if (
      mode === "reset" &&
      !confirm("Вернуть стандартное оформление этого раздела?")
    )
      return;
    setLoading(true);
    setResult("");
    try {
      const saved: State = await api(
        endpoint + section + (mode === "preview" ? "?preview=true" : ""),
        {
          version,
          screen: payload(form),
          reset: mode === "reset",
        },
      );
      if (mode === "preview") setPreview(saved.screen);
      else {
        setVersion(saved.version);
        setForm(fromServer(saved));
        setPreview(undefined);
        setResult(
          mode === "reset"
            ? "Стандартное оформление восстановлено"
            : "Сохранено. Откройте раздел в боте заново.",
        );
      }
    } catch (e) {
      setResult(e.message);
    } finally {
      setLoading(false);
    }
  }

  return (
    <details
      className="bot-editor"
      onToggle={(e) => {
        if (e.currentTarget.open) void begin();
      }}
    >
      <summary>Оформление Telegram-бота</summary>
      <p>
        Меняйте тексты, изображения и кнопки без перезапуска. Действия кнопок,
        статус и суммы заказов не изменяются.
      </p>
      <label>
        Раздел
        <select
          value={section}
          disabled={loading}
          onChange={(e) => void load(e.target.value)}
        >
          {meta.map((x) => (
            <option key={x.section} value={x.section}>
              {titles[x.section] || x.section}
            </option>
          ))}
        </select>
      </label>
      {item && version && (
        <fieldset disabled={loading}>
          <label>
            <input
              type="checkbox"
              checked={form.enabled}
              onChange={(e) => change({ enabled: e.target.checked })}
            />{" "}
            Применять оформление
          </label>
          {item.title_editable && (
            <label>
              Заголовок{" "}
              <input
                maxLength={80}
                value={form.heading}
                onChange={(e) => change({ heading: e.target.value })}
              />
            </label>
          )}
          <label>
            Вводный текст{" "}
            <textarea
              rows={2}
              maxLength={180}
              value={form.intro}
              onChange={(e) => change({ intro: e.target.value })}
            />
          </label>
          {item.body_editable && (
            <label>
              Основной текст{" "}
              <textarea
                rows={4}
                maxLength={850}
                value={form.body}
                onChange={(e) => change({ body: e.target.value })}
              />
            </label>
          )}
          <label>
            ID эмодзи заголовка{" "}
            <input
              inputMode="numeric"
              maxLength={25}
              value={form.emoji}
              onChange={(e) => change({ emoji: e.target.value })}
            />
          </label>
          <label>
            Баннер из комплекта
            <select
              value={form.asset}
              onChange={(e) =>
                change({
                  asset: e.target.value,
                  upload: "",
                  keep_photo: false,
                  photo: undefined,
                })
              }
            >
              <option value="">Стандартный</option>
              {item.assets.map((name) => (
                <option key={name}>{name}</option>
              ))}
            </select>
          </label>
          <label>
            Своё изображение (JPG, PNG или WebP до 500 КБ)
            <input
              type="file"
              key={version}
              accept="image/png,image/jpeg,image/webp"
              onChange={async (e) => {
                const selected = e.target.files?.[0];
                if (!selected) return;
                try {
                  if (selected.size > 512000)
                    throw Error("Изображение больше 500 КБ");
                  const upload = await file(selected);
                  change({
                    upload,
                    keep_photo: false,
                    asset: "",
                    photo: undefined,
                  });
                } catch (err) {
                  setResult(err.message);
                }
              }}
            />
          </label>
          {(form.keep_photo || form.upload) && (
            <button
              type="button"
              onClick={() =>
                change({ upload: "", keep_photo: false, photo: undefined })
              }
            >
              Убрать своё изображение
            </button>
          )}
          <h3>Кнопки</h3>
          <p>
            Меньшее число поднимает кнопку. Для названий с номером тарифа, ценой
            или статусом используйте {"{label}"}.
          </p>
          <div className="row">
            <select
              aria-label="Действие кнопки"
              value={key}
              onChange={(e) => setKey(e.target.value)}
            >
              <option value="">Выберите кнопку</option>
              {item.button_keys
                .filter((k) => !(k in form.buttons))
                .map((k) => (
                  <option key={k} value={k}>
                    {buttons[k] || k}
                  </option>
                ))}
            </select>
            <button
              type="button"
              disabled={!key}
              onClick={() => {
                rule(key, {});
                setKey("");
              }}
            >
              Добавить настройку
            </button>
          </div>
          {Object.entries(form.buttons).map(([k, r]) => (
            <div className="bot-editor-rule" key={k}>
              <strong>{buttons[k] || k}</strong>
              <label>
                Название{" "}
                <input
                  maxLength={64}
                  value={r.label}
                  onChange={(e) => rule(k, { label: e.target.value })}
                />
              </label>
              <label>
                ID эмодзи{" "}
                <input
                  inputMode="numeric"
                  maxLength={25}
                  value={r.emoji}
                  onChange={(e) => rule(k, { emoji: e.target.value })}
                />
              </label>
              <label>
                Порядок{" "}
                <input
                  type="number"
                  min={-200}
                  max={200}
                  value={r.order}
                  onChange={(e) => rule(k, { order: Number(e.target.value) })}
                />
              </label>
              {["home", "profile"].includes(section) &&
                ["cb:news", "cb:referral", "cb:promo", "web:home"].includes(
                  k,
                ) && (
                  <label>
                    <input
                      type="checkbox"
                      checked={r.hide}
                      onChange={(e) => rule(k, { hide: e.target.checked })}
                    />{" "}
                    Скрыть
                  </label>
                )}
              <button
                type="button"
                onClick={() => {
                  const next = { ...form.buttons };
                  delete next[k];
                  change({ buttons: next });
                }}
              >
                Вернуть кнопку
              </button>
            </div>
          ))}
          <div className="row">
            <button type="button" onClick={() => void write("preview")}>
              Предпросмотр
            </button>
            <button
              type="button"
              disabled={!preview}
              onClick={() => void write("save")}
            >
              Сохранить с 2FA
            </button>
            <button type="button" onClick={() => void write("reset")}>
              Сбросить раздел
            </button>
          </div>
        </fieldset>
      )}
      {result && <p role="status">{result}</p>}
      {preview && item && (
        <section
          className="bot-editor-preview"
          aria-label="Предпросмотр оформления"
        >
          <h3>Предпросмотр оформления</h3>
          {preview.enabled === false && (
            <p>Оформление выключено. Бот показывает стандартный экран.</p>
          )}
          <img
            alt="Баннер раздела"
            src={
              preview.enabled !== false && preview.photo
                ? "data:image/jpeg;base64," + preview.photo
                : "/assets/" +
                  ((preview.enabled !== false && preview.asset) ||
                    item.default_asset)
            }
          />
          {preview.enabled !== false && (
            <>
              <p>{preview.intro}</p>
              <strong>
                {preview.emoji && "✨ "}
                {preview.heading || titles[item.section] || item.section}
              </strong>
              <p>{preview.body}</p>
              <small>
                Данные заказа и подписки появятся в самом боте. Telegram
                проверяет пользовательские эмодзи при отображении.
              </small>
              <div className="row">
                {Object.entries(preview.buttons || {})
                  .filter(([, r]) => !r.hide)
                  .sort((a, b) => a[1].order - b[1].order)
                  .map(([k, r]) => (
                    <span key={k}>
                      {r.emoji && "✨ "}
                      {r.label?.replace("{label}", buttons[k] || k) ||
                        buttons[k] ||
                        k}
                    </span>
                  ))}
              </div>
            </>
          )}
        </section>
      )}
    </details>
  );
}
