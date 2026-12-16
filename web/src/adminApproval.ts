let open = false;

// Keep the authentication code out of the screen, URL and persistent storage.
export function adminApproval(): Promise<string> {
  if (open) return Promise.reject(Error("Подтвердите уже открытое действие"));
  open = true;
  return new Promise((resolve, reject) => {
    const dialog = document.createElement("dialog");
    dialog.className = "admin-approval";
    const form = document.createElement("form");
    const title = document.createElement("h2");
    title.id = "admin-approval-title";
    title.textContent = "Подтвердите действие";
    dialog.setAttribute("aria-labelledby", title.id);

    const label = document.createElement("label");
    label.textContent = "Новый шестизначный код из приложения 2FA";
    const code = document.createElement("input");
    code.type = "password";
    code.inputMode = "numeric";
    code.autocomplete = "one-time-code";
    code.pattern = "[0-9]{6}";
    code.maxLength = 6;
    code.required = true;
    label.append(code);

    const row = document.createElement("div");
    row.className = "row";
    const confirm = document.createElement("button");
    confirm.type = "submit";
    confirm.textContent = "Подтвердить";
    const cancel = document.createElement("button");
    cancel.type = "button";
    cancel.textContent = "Отмена";
    cancel.addEventListener("click", () => dialog.close());
    row.append(confirm, cancel);

    form.append(title, label, row);
    dialog.append(form);
    document.body.append(dialog);
    let value = "";
    form.addEventListener("submit", (event) => {
      event.preventDefault();
      value = code.value;
      dialog.close();
    });
    dialog.addEventListener(
      "close",
      () => {
        code.value = "";
        dialog.remove();
        open = false;
        if (value) resolve(value);
        else reject(Error("Действие отменено"));
        value = "";
      },
      { once: true },
    );
    try {
      dialog.showModal();
      code.focus();
    } catch {
      dialog.remove();
      open = false;
      reject(Error("Обновите браузер для подтверждения 2FA"));
    }
  });
}
