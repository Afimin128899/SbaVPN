import { adminApproval } from "./adminApproval";

export const mini = location.pathname.startsWith("/mini"),
  admin = location.pathname.startsWith("/admin"),
  channel = admin ? "admin" : mini ? "mini" : "site";
export const tg = () => (window as any).Telegram?.WebApp;
export async function api(path: string, body?: unknown) {
  const payload = JSON.stringify(body);
  const send = (otp = "") =>
    fetch("/api/" + path, {
      method: body === undefined ? "GET" : "POST",
      headers: {
        "X-Sba": channel,
        "Content-Type": "application/json",
        ...(otp ? { "X-Sba-OTP": otp } : {}),
      },
      body: payload,
    });
  let r = await send();
  // Only retry a known rejection before execution, never an ambiguous response.
  if (
    admin &&
    body !== undefined &&
    path.startsWith("admin/") &&
    r.status === 403 &&
    r.headers.get("X-Sba-Step-Up") === "required"
  ) {
    r = await send(await adminApproval());
  }
  const x = await r.json().catch(() => ({}));
  if (!r.ok)
    throw Error(
      typeof x.detail === "string"
        ? x.detail
        : r.status === 422
          ? "Проверьте введённые данные"
          : "Сервис временно недоступен",
    );
  return x;
}
const moscow = new Intl.DateTimeFormat("ru", {
  timeZone: "Europe/Moscow",
  year: "numeric",
  month: "2-digit",
  day: "2-digit",
  hour: "2-digit",
  minute: "2-digit",
});
export const deadline = (n: number) => "До " + moscow.format(n * 1000) + " МСК";
export const dt = (n: number) => new Date(n * 1000).toLocaleDateString("ru");
export const money = (n: number, c: string) =>
  c === "FREE" || !n
    ? "Бесплатно"
    : (
        n / ({ XTR: 1, RUB: 100, USD: 100, USDT: 1e6, TON: 1e9 }[c] || 1)
      ).toLocaleString("ru", { maximumFractionDigits: 9 }) +
      " " +
      ({ RUB: "₽", XTR: "★" }[c] || c);
export const currency = {
  stars: "XTR",
  wallet: "RUB",
  xrocket: "USDT",
  lave: "USD",
  ton: "TON",
  usdt: "USDT",
};
export const labels = {
  stars: "Telegram Stars",
  refunded: "Возврат оформлен",
  wallet: "Рубли · с баланса",
  credited: "Баланс пополнен",
  prepaid: "Баланс SbaVPN",
  xrocket: "xRocket · USDT",
  lave: "Lave Pay · USD",
  review: "Ручная проверка",
  ton: "Crypto Pay · TON",
  usdt: "Crypto Pay · USDT",
  pending: "Ожидает оплаты",
  issued: "Выдано",
  gift: "Подарок оплачен · ссылка в /gift в боте",
  gift_sent: "Подарок принят",
  paid: "Выдаём подписку",
  expired: "Срок истёк",
  cancelled: "Отменено",
  frozen: "Заморожена",
  active: "Активна",
};
export function copy(text: string) {
  navigator.clipboard.writeText(text).then(
    () => alert("Скопировано"),
    () => prompt("Скопируйте", text),
  );
}
export function file(f: File): Promise<string> {
  return new Promise((ok, no) => {
    if (!f?.size) return ok("");
    if (f.size > 2000000) return no(Error("Файл больше 2 МБ"));
    const reader = new FileReader();
    reader.onload = () => ok(String(reader.result));
    reader.onerror = no;
    reader.readAsDataURL(f);
  });
}
