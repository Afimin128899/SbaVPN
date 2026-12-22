/// <reference types="vite/client" />
import terms from "./legal/terms.txt?raw";
import offer from "./legal/offer.txt?raw";
import privacy from "./legal/privacy.txt?raw";

export const drafts = { terms, offer, privacy };

export function Legal({
  page,
  value,
}: {
  page: keyof typeof drafts;
  value?: string;
}) {
  const saved = value?.trim();
  const lines = (saved || drafts[page]).trim().split(/\r?\n/);
  const title = drafts[page].split("\n")[0];
  if (lines[0] === title) lines.shift();
  return (
    <article className="legal-doc">
      {(!saved || saved === drafts[page].trim() || /\[[^\]]+\]/.test(saved)) && (
        <strong>Проект для согласования · SbaVPN</strong>
      )}
      {lines.map((line, i) =>
        !line.trim() ? null : /^\d+\.\s/.test(line) ? (
          <h2 key={i}>{line}</h2>
        ) : (
          <p key={i}>{line}</p>
        ),
      )}
    </article>
  );
}
