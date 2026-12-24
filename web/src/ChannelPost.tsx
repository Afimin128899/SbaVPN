import React, { useState } from "react";
import { api } from "./shared";

export function ChannelPost() {
  const [draft, setDraft] = useState<{
    channel: string;
    body: string;
    url: string;
    button: string;
    token: string;
    icon: string;
  }>();
  const [busy, setBusy] = useState(false);
  const [link, setLink] = useState("");
  const [error, setError] = useState("");
  return (
    <details
      id="channel"
      open={new URLSearchParams(location.search).get("section") === "channel"}
    >
      <summary>Пост в канал · @SbaVPNOfficial</summary>
      <form
        onChange={() => {
          setDraft(undefined);
          setError("");
          setLink("");
        }}
        onSubmit={async (event) => {
          event.preventDefault();
          if (busy || draft) return;
          const data = Object.fromEntries(new FormData(event.currentTarget));
          setBusy(true);
          setError("");
          setLink("");
          try {
            setDraft(await api("admin/channel/preview", data));
          } catch (e) {
            setError(e.message);
          } finally {
            setBusy(false);
          }
        }}
      >
        <label>
          Текст поста
          <textarea
            name="body"
            required
            rows={6}
            maxLength={4096}
            disabled={busy}
          />
        </label>
        <label>
          Текст кнопки
          <input
            name="button"
            required
            maxLength={64}
            placeholder="Открыть бота"
            disabled={busy}
          />
        </label>
        <label>
          Ссылка кнопки
          <input
            name="url"
            type="url"
            required
            pattern="https://.+"
            placeholder="https://t.me/…"
            disabled={busy}
          />
        </label>
        <label>
          Эмодзи кнопки · SbaGraphite
          <select name="icon" disabled={busy} defaultValue="bolt">
            <option value="bolt">⚡ Молния</option>
            <option value="check">✅ Галочка</option>
            <option value="gift">🎁 Подарок</option>
            <option value="crown">👑 Корона</option>
            <option value="key">🔑 Ключ</option>
            <option value="bell">🔔 Колокольчик</option>
            <option value="">Без эмодзи</option>
          </select>
        </label>
        {!draft && <button disabled={busy}>Предпросмотр поста</button>}
        {draft && (
          <article>
            <small>Предпросмотр · {draft.channel}</small>
            <p style={{ whiteSpace: "pre-wrap", overflowWrap: "anywhere" }}>
              {draft.body}
            </p>
            <a href={draft.url} target="_blank" rel="noopener noreferrer">
              {draft.icon && (
                <img
                  style={{ display: "inline-block", width: 22, height: 22 }}
                  alt=""
                  src={
                    "/assets/" +
                    {
                      bolt: "29",
                      check: "43",
                      gift: "40",
                      crown: "41",
                      key: "46",
                      bell: "48",
                    }[draft.icon] +
                    "_" +
                    draft.icon +
                    ".png"
                  }
                />
              )}{" "}
              {draft.button} ↗
            </a>
            <p style={{ overflowWrap: "anywhere" }}>{draft.url}</p>
            <button
              type="button"
              className="primary"
              disabled={busy}
              onClick={async (event) => {
                if (
                  busy ||
                  !confirm("Опубликовать пост в " + draft.channel + " сейчас?")
                )
                  return;
                const form = event.currentTarget.form;
                setBusy(true);
                try {
                  const result = await api(
                    "admin/channel/publish/" + draft.token,
                    {},
                  );
                  setLink(result.link);
                  form?.reset();
                } catch (e) {
                  setError(e.message + " Перед повтором проверьте канал.");
                } finally {
                  setBusy(false);
                  setDraft(undefined);
                }
              }}
            >
              Опубликовать в канале
            </button>
          </article>
        )}
        {link && (
          <a href={link} target="_blank" rel="noopener noreferrer">
            Открыть опубликованный пост ↗
          </a>
        )}
        {error && <p role="alert">{error}</p>}
      </form>
    </details>
  );
}
