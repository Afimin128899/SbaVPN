// The same modal works inside a Telegram WebView and in a standalone browser.
export function confirmAction(question: string): Promise<boolean> {
  return new Promise((resolve) => {
    const dialog = document.createElement("dialog");
    dialog.className = "action-sheet";
    const text = document.createElement("p");
    text.textContent = question;
    text.id = "action-question";
    dialog.setAttribute("aria-labelledby", text.id);
    dialog.append(text);
    for (const label of ["Подтвердить", "Отмена"]) {
      const button = document.createElement("button");
      button.type = "button";
      button.textContent = label;
      button.autofocus = label === "Отмена";
      button.onclick = () => dialog.close(label);
      dialog.append(button);
    }
    const cancel = () => dialog.close();
    window.addEventListener("hashchange", cancel);
    dialog.onclose = () => {
      window.removeEventListener("hashchange", cancel);
      dialog.remove();
      resolve(dialog.returnValue === "Подтвердить");
    };
    document.body.append(dialog);
    dialog.showModal();
  });
}
