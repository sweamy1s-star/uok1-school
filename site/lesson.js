// Replace this origin to use a self-hosted Jitsi Meet instance.
const videoOrigin = "https://meet.jit.si";
const boardOrigin = "https://excalidraw.com";
const roomPattern = /^uok1-school-[a-f0-9]{32}$/;
const boardPattern = /^[a-zA-Z0-9_-]+,[a-zA-Z0-9_-]+$/;

const setup = document.querySelector("#setup");
const form = document.querySelector("#lesson-form");
const boardInput = document.querySelector("#board-input");
const invite = document.querySelector("#invite");
const inviteLink = document.querySelector("#invite-link");
const status = document.querySelector("#copy-status");
const lesson = document.querySelector("#lesson");
const callLink = document.querySelector("#call-link");
const boardLink = document.querySelector("#board-link");

function showLesson(room, board) {
  callLink.href = new URL(room, videoOrigin).href;
  boardLink.hidden = !board;
  if (board) {
    boardLink.href = new URL(`/#room=${board}`, boardOrigin).href;
  } else {
    boardLink.removeAttribute("href");
  }
  lesson.hidden = false;
}

function getBoardRoom(value) {
  if (!value) return "";
  let url;
  try {
    url = new URL(value);
  } catch {
    return null;
  }
  if (url.origin !== boardOrigin || url.pathname !== "/" || !url.hash.startsWith("#room=")) {
    return null;
  }
  const room = url.hash.slice("#room=".length);
  return boardPattern.test(room) ? room : null;
}

const params = new URLSearchParams(location.hash.slice(1));
const invitedRoom = params.get("room") ?? "";
const invitedBoard = params.get("board") ?? "";

if (location.hash) {
  if (roomPattern.test(invitedRoom) && (!invitedBoard || boardPattern.test(invitedBoard))) {
    showLesson(invitedRoom, invitedBoard);
  } else {
    const error = document.querySelector("#error");
    error.textContent = "Ссылка на урок недействительна. Попросите преподавателя прислать её заново.";
    error.hidden = false;
  }
} else {
  setup.hidden = false;
}

let draftRoom;
boardInput.addEventListener("input", () => {
  boardInput.setCustomValidity("");
  invite.hidden = true;
  lesson.hidden = true;
});

form.addEventListener("submit", (event) => {
  event.preventDefault();
  const board = getBoardRoom(boardInput.value.trim());
  if (board === null) {
    boardInput.setCustomValidity("Вставьте ссылку на совместную сессию Excalidraw (начинается с https://excalidraw.com/#room=).");
    boardInput.reportValidity();
    return;
  }

  draftRoom ??= `uok1-school-${crypto.randomUUID().replaceAll("-", "")}`;
  const url = new URL(location.pathname, location.origin);
  const invitation = new URLSearchParams({ room: draftRoom });
  if (board) invitation.set("board", board);
  url.hash = invitation.toString();
  inviteLink.value = url.href;
  status.textContent = "";
  invite.hidden = false;
  showLesson(draftRoom, board);
});

document.querySelector("#copy-invite").addEventListener("click", async () => {
  try {
    await navigator.clipboard.writeText(inviteLink.value);
    status.textContent = "Ссылка скопирована.";
  } catch {
    inviteLink.select();
    status.textContent = "Скопируйте выделенную ссылку вручную.";
  }
});
