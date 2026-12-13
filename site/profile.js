const role = document.querySelector("#role");
role?.addEventListener("change", () => {
  role.form.elements.credential.value = "";
  document.querySelector("#credential-title").textContent =
    role.value === "teacher" ? "Пароль преподавателя" : "Личный ID от преподавателя";
});
document.querySelector("#filter")?.addEventListener("input", event => {
  for (const link of document.querySelectorAll(".person")) {
    link.hidden = !link.textContent.toLowerCase().includes(event.target.value.trim().toLowerCase());
  }
});
for (const form of document.querySelectorAll("form[data-confirm]")) {
  form.onsubmit = () => confirm(form.dataset.confirm);
}
for (const button of document.querySelectorAll("[data-copy]")) {
  button.onclick = async () => {
    const field = document.getElementById(button.dataset.copy);
    try {
      await navigator.clipboard.writeText(field.value);
      button.textContent = "Скопировано";
    } catch {
      field.hidden = false;
      field.select();
      button.textContent = "Скопируйте вручную";
    }
  };
}

function initChat(form) {
  const list = document.querySelector("#messages");
  const status = document.querySelector("#chat-status");
  const input = form.elements.text;
  const button = form.querySelector("button");
  let after = 0;
  async function update(send = false) {
    if (send) button.disabled = true;
    const text = input.value;
    try {
      const response = await fetch(`${form.action}?after=${after}`,
        send ? {method: "POST", body: new FormData(form)} : {});
      if (response.redirected || response.status === 403) {
        location.replace("/profile");
        return;
      }
      if (!response.ok) throw Error();
      const messages = await response.json();
      const atEnd = list.scrollHeight - list.scrollTop - list.clientHeight < 60;
      for (const message of messages) {
        if (message.id <= after) continue;
        const bubble = document.createElement("div");
        if (message.author === form.dataset.role) bubble.className = "mine";
        const stamp = document.createElement("small");
        stamp.textContent = message.sent;
        bubble.append(message.body, stamp);
        list.append(bubble);
        after = message.id;
      }
      if (send && input.value === text) input.value = "";
      if (send || atEnd) list.scrollTop = list.scrollHeight;
      status.textContent = after ? "" : "Здесь появится переписка об уроках.";
    } catch {
      status.textContent = send ? "Отправка не подтверждена. Проверьте соединение." : "Обновление чата временно недоступно.";
    } finally {
      if (send) button.disabled = false;
    }
  }
  form.onsubmit = event => {
    event.preventDefault();
    if (input.value.trim()) update(true);
  };
  update();
  setInterval(() => { if (!document.hidden) update(); }, 4000);
}
const chat = document.querySelector("#chat");
if (chat) initChat(chat);
