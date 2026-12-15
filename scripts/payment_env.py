"""Host-side wizard. Only the selected method names go to stdout."""

import argparse
import getpass
import re
import sys
import warnings
from decimal import Decimal
from pathlib import Path


def configure(raw, methods, ask):
    lines = raw.splitlines(keepends=True)
    if lines and not raw.endswith("\n"):
        lines[-1] += "\n"

    def update(key, label, default="", optional=False):
        pattern = re.compile(r"^\s*(?:export\s+)?" + key + r"\s*=")
        indices = [i for i, line in enumerate(lines) if pattern.match(line)]
        if len(indices) > 1:
            raise SystemExit("Повтор параметра " + key)
        old = lines[indices[0]].split("=", 1)[1].strip() if indices else ""
        keep = old not in ("", "''", '""') and not old.startswith("#")
        hint = (
            "сохранить"
            if keep
            else default or ("пропустить" if optional else "обязательно")
        )
        value = ask(f"{label} [Enter — {hint}]: ").strip()
        if not value and keep:
            return True
        value = value or default
        if not value and optional:
            return False
        if not value or not value.isprintable() or any(c in value for c in ("'", "\\")):
            raise SystemExit("Недопустимое значение " + key)
        if key.startswith("TOPUP_"):
            value = value.replace(",", ".")
            if (
                not re.fullmatch(r"[0-9]+(?:\.[0-9]+)?", value)
                or not Decimal("0.000001") <= Decimal(value) <= 1000
            ):
                raise SystemExit("Проверьте коэффициент " + key)
        elif key == "SBP_INSTRUCTIONS":
            if len(value) > 350:
                raise SystemExit("Реквизиты должны занимать до 350 символов")
        elif any(c.isspace() for c in value):
            raise SystemExit("Пробел в ключе " + key)
        entry = f"{key}='{value}'\n"
        if indices:
            lines[indices[0]] = entry
        else:
            lines.append(entry)
        return True

    selected = list(dict.fromkeys(methods))
    if "sbp" in selected:
        update(
            "SBP_INSTRUCTIONS",
            "Реквизиты для старых заявок (новые получают ссылку через /bill)",
            optional=True,
        )
    if "xrocket" in selected:
        update("XROCKET_TOKEN", "xRocket Pay API Current — токен")
        update("XROCKET_WEBHOOK_SECRET", "xRocket — секрет подписи вебхука")
    if "usdt" in selected:
        update("CRYPTO_TOKEN", "@send → Crypto Pay → токен приложения")
    if {"usdt", "xrocket"}.intersection(selected):
        update("TOPUP_USDT_PER_USD", "Сколько USDT за 1 USD (фиксировано)", "1")
    if "usdt" in selected and update(
        "TOPUP_TON_PER_USD",
        "Резервный курс TON за 1 USD при недоступности CoinGecko",
        optional=True,
    ):
        selected.append("ton")
    return "".join(lines), selected


def main():
    parser = argparse.ArgumentParser()
    for flag, method in [
        ("xrocket", "xrocket"),
        ("crypto-pay", "usdt"),
        ("sbp", "sbp"),
    ]:
        parser.add_argument(
            "--" + flag, dest="methods", action="append_const", const=method
        )
    args = parser.parse_args()
    if not args.methods or not sys.stdin.isatty():
        parser.error("Запустите мастер в терминале и выберите способ")
    warnings.simplefilter("error", getpass.GetPassWarning)
    print("Ввод скрыт. Для отмены Ctrl+C.", file=sys.stderr)
    data, selected = configure(Path(".env").read_text(), args.methods, getpass.getpass)
    with Path(".env.payments-new").open("x") as f:
        f.write(data)
    print(*selected)


if __name__ == "__main__":
    main()
