import {openVault, snapshot} from "./vault.js";

const $ = id => document.getElementById(id);
const base = new URL(location.pathname, location.origin);
const video = "https://meet.jit.si/";
const excalidraw = "https://excalidraw.com/#room=";
const validRoom = room => /^[a-zA-Z0-9_-]{1,160}$/.test(room);
const validBoard = board => !board || /^[a-zA-Z0-9_-]+,[a-zA-Z0-9_-]+$/.test(board);
const normalize = code => code.trim().toLowerCase();
let vault, editing, pendingRestore;
const server = document.body.dataset.portal === "enabled";
if (server) {
  for (const link of document.querySelectorAll("[data-profile]")) link.href = "/profile";
}

function message(text = "") {
  $("error").textContent = text;
  $("error").hidden = !text;
  if (text) $("error").scrollIntoView({block: "nearest"});
}

function on(id, event, task) {
  $(id).addEventListener(event, async e => {
    e.preventDefault();
    message();
    const button = e.submitter;
    if (button) button.disabled = true;
    try {
      await task(e);
    } catch (error) {
      message(error.message);
    } finally {
      if (button) button.disabled = false;
    }
  });
}

function readLesson(form) {
  const fields = new FormData(form);
  const boardUrl = fields.get("board").trim();
  const board = boardUrl.slice(excalidraw.length);
  if (boardUrl && (!boardUrl.startsWith(excalidraw) || !board || !validBoard(board))) {
    throw Error("Нужна ссылка на совместную сессию вида https://excalidraw.com/#room=ID,ключ.");
  }
  const call = fields.get("call")?.trim();
  const room = call ? call.slice(video.length) : `uok1-school-${crypto.randomUUID().replaceAll("-", "")}`;
  if (call && (!call.startsWith(video) || !validRoom(room))) {
    throw Error("Укажите ссылку https://meet.jit.si/ИмяКомнаты с латиницей, цифрами, дефисом или подчёркиванием.");
  }
  return {room, board};
}

function invitation({room, board}) {
  const params = new URLSearchParams({room});
  if (board) params.set("board", board);
  return `${base.href}#${params}`;
}

function parseInvite(hash) {
  const params = new URLSearchParams(hash.slice(1));
  const room = params.get("room") || "";
  const board = params.get("board") || "";
  if (!validRoom(room) || !validBoard(board)) throw Error("Проверьте ссылку на урок.");
  return {room, board};
}

function route() {
  message();
  let page = location.hash.slice(1) || "home";
  if (page === "materials") page = "profile";
  if (page === "profile" && server) {
    location.replace("/profile");
    return;
  }
  if (!["home", "admin", "create", "join", "profile"].includes(page)) {
    try {
      const record = parseInvite(location.hash);
      page = "lesson";
      $("call").href = video + record.room;
      $("board").hidden = !record.board;
      $("board").href = excalidraw + record.board;
      $("invite").value = invitation(record);
      $("copied").textContent = "";
    } catch (error) {
      page = "join";
      message(error.message);
    }
  }
  for (const section of document.querySelectorAll("main > section")) section.hidden = section.id !== page;
  for (const link of document.querySelectorAll("nav a")) {
    if (link.hash === `#${page}`) link.setAttribute("aria-current", "page");
    else link.removeAttribute("aria-current");
  }
  if (page === "admin") {
    try { renderAdmin(); } catch { message("Для кабинета разрешите локальное хранилище браузера."); }
  }
  window.scrollTo(0, 0);
}

on("quick", "submit", () => {
  location.href = invitation(readLesson($("quick")));
});
on("join-form", "submit", () => {
  const link = new URL($("join-form").elements.invitation.value);
  if (link.origin !== base.origin || link.pathname !== base.pathname) throw Error("Укажите ссылку с этого сайта.");
  location.href = invitation(parseInvite(link.hash));
});
on("copy", "click", async () => {
  try {
    await navigator.clipboard.writeText($("invite").value);
    $("copied").textContent = "Ссылка скопирована.";
  } catch {
    $("invite").select();
    $("copied").textContent = "Скопируйте выделенную ссылку вручную.";
  }
});

function renderAdmin() {
  $("desk").hidden = !vault;
  $("gate").hidden = !!vault;
  if (vault) return renderRecords();
  const creating = !pendingRestore && snapshot() === null;
  $("login").hidden = creating;
  $("gate-info").textContent = pendingRestore
    ? "Введите пароль от копии. Восстановление заменит текущий список уроков."
    : creating
      ? "В этом браузере нет сохранённых уроков. Если у вас есть копия из старой версии, загрузите её ниже."
      : "Введите пароль от локального архива в этом браузере.";
  $("login").reset();
  $("repeat").hidden = !creating;
  $("login").elements.repeat.required = creating;
  $("login").elements.password.autocomplete = creating ? "new-password" : "current-password";
  $("unlock").textContent = pendingRestore ? "Восстановить" : creating ? "Создать кабинет" : "Войти";
  $("cancel-restore").hidden = !pendingRestore;
}

function validRecord(item) {
  return (!item.schedule || validSchedule(item.schedule)) &&
    typeof item.code === "string" && item.code.trim() && item.code.length <= 64 &&
    typeof item.room === "string" && validRoom(item.room) &&
    typeof item.board === "string" && validBoard(item.board);
}

function validSchedule({student, studentId, date, time}) {
  return [student, studentId].every(value => typeof value === "string" && value.trim() &&
    value.length <= 64 && !/[|\r\n]/.test(value)) &&
    /^\d{4}-\d{2}-\d{2}$/.test(date) && /^\d{2}:\d{2}$/.test(time);
}

function clearCommand() {
  $("bot-status").textContent = "";
  $("command").hidden = true;
  $("command").value = "";
}

async function copyCommand(item) {
  const {student, studentId, date, time} = item.schedule;
  const command = `урок ${date} ${time} | ${student} | ${studentId} | ${new URL(invitation(item)).hash}`;
  clearCommand();
  try {
    await navigator.clipboard.writeText(command);
    $("bot-status").textContent = "Команда скопирована. Отправьте её в личный диалог с ботом ВК и дождитесь подтверждения.";
  } catch {
    $("command").value = command;
    $("command").hidden = false;
    $("command").select();
    $("bot-status").textContent = "Скопируйте команду и отправьте её в личный диалог с ботом ВК.";
  }
  $("bot-status").scrollIntoView({block: "nearest"});
}

on("login", "submit", async () => {
  const form = $("login");
  const password = form.elements.password.value;
  const source = pendingRestore ?? snapshot();
  if (source === null) throw Error("Сначала выберите копию архива.");
  const opened = await openVault(password, source, validRecord);
  if (pendingRestore && snapshot() && !confirm("Заменить текущие уроки данными из копии?")) return;
  if (pendingRestore || source === null) await opened.save(opened.records);
  vault = opened;
  pendingRestore = null;
  $("restore").value = "";
  form.reset();
  renderAdmin();
});

on("restore", "change", async () => {
  const file = $("restore").files[0];
  if (!file) return;
  if (!file.size || file.size > 5_000_000) throw Error("Выберите непустую копию до 5 МБ.");
  pendingRestore = await file.text();
  renderAdmin();
});
on("cancel-restore", "click", () => {
  pendingRestore = null;
  $("restore").value = "";
  renderAdmin();
});
on("backup", "click", () => {
  const link = document.createElement("a");
  link.href = URL.createObjectURL(new Blob([snapshot()], {type: "application/json"}));
  link.download = `uok1-${new Date().toISOString().slice(0,10)}.json`;
  link.click();
  setTimeout(() => URL.revokeObjectURL(link.href), 5000);
});
on("lock", "click", () => {
  vault = null;
  clearCommand();
  $("editor").reset();
  $("invite").value = "";
  $("call").removeAttribute("href");
  $("board").removeAttribute("href");
  $("search").value = "";
  $("records").replaceChildren();
  renderAdmin();
});

$("editor").addEventListener("reset", () => {
  editing = null;
  $("editor-title").textContent = "Добавить урок";
});
on("editor", "submit", async () => {
  const form = $("editor");
  const code = form.elements.code.value.trim();
  if (!code) throw Error("Укажите ID урока.");
  if (vault.records.some(item => item !== editing && normalize(item.code) === normalize(code))) {
    throw Error("Этот ID занят. Выберите «Изменить» у существующей записи.");
  }
  const record = {code, ...readLesson(form)};
  const fields = ["student", "studentId", "date", "time"];
  const schedule = Object.fromEntries(fields.map(key => [key, form.elements[key].value.trim()]));
  if (Object.values(schedule).some(Boolean)) {
    if (!validSchedule(schedule)) {
      $("schedule").open = true;
      throw Error("Укажите имя, ID ученика, дату и время. Не используйте символ | в имени и ID.");
    }
    record.schedule = schedule;
  }
  await vault.save([record, ...vault.records.filter(item => item !== editing)]);
  form.reset();
  $("search").value = "";
  renderRecords();
});

function renderRecords() {
  clearCommand();
  const list = $("records");
  list.replaceChildren();
  const query = normalize($("search").value);
  for (const item of vault.records.filter(record =>
    [record.code, record.schedule?.student, record.schedule?.studentId].some(value => value && normalize(value).includes(query)))) {
    const card = document.createElement("article");
    const title = document.createElement("strong");
    title.textContent = item.code;
    const row = document.createElement("div");
    row.className = "row";
    const link = document.createElement("a");
    link.className = "button";
    link.href = invitation(item);
    link.textContent = "Открыть урок";
    const edit = document.createElement("button");
    edit.className = "pale";
    edit.textContent = "Изменить";
    edit.onclick = () => {
      editing = item;
      $("editor-title").textContent = "Изменить урок";
      const fields = $("editor").elements;
      fields.code.value = item.code;
      fields.board.value = item.board ? excalidraw + item.board : "";
      fields.call.value = video + item.room;
      for (const key of ["student", "studentId", "date", "time"]) {
        fields[key].value = item.schedule?.[key] ?? "";
      }
      $("schedule").open = !!item.schedule;
      fields.code.focus();
    };
    const remove = document.createElement("button");
    remove.className = "delete";
    remove.textContent = "Удалить";
    remove.onclick = async () => {
      if (!confirm(`Удалить «${item.code}» из кабинета? Сама доска останется доступна.`)) return;
      try {
        await vault.save(vault.records.filter(record => record !== item));
        if (editing === item) $("editor").reset();
        renderRecords();
      } catch (error) { message(error.message); }
    };
    row.append(link, edit, remove);
    card.append(title, item.board ? "Доска и конференция" : "Только конференция");
    if (item.schedule) {
      const {student, studentId, date, time} = item.schedule;
      const description = document.createElement("p");
      description.textContent = `${student} · ID ${studentId} · ${date.split("-").reverse().join(".")} в ${time} МСК`;
      const copy = document.createElement("button");
      copy.className = "pale";
      copy.textContent = "Команда для ВК";
      copy.onclick = () => copyCommand(item);
      card.append(description);
      row.append(copy);
    }
    card.append(row);
    list.append(card);
  }
  if (!list.childElementCount) list.textContent = query ? "Ничего не найдено." : "Здесь появятся сохранённые уроки.";
}
$("search").addEventListener("input", renderRecords);
window.addEventListener("hashchange", route);
route();
