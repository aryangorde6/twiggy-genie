// One press plays a whole order in the real chat. Only the typing is scripted: every answer comes from
// the server, and it stops at the bill, because the yes has to come from the person watching.
import { send } from "./chat.js";

export const ASHA = { name: "Asha", diet: "veg", allergens: ["peanut"], city: "Bengaluru", budget: 500 };
// She asks for the one thing she can't have, then for something she can.
const LINES = ["Peanut chikki, please", "Oh, right. Something spicy under 300 then", "Add the first one"];
const KEY_MS = 28;
const READ_MS = 2200;

const box = document.getElementById("message");
const note = document.getElementById("demo");
const words = note.querySelector("span");
const stopButton = note.querySelector("button");
const calm = matchMedia("(prefers-reduced-motion: reduce)");
const pause = (ms) => new Promise((done) => { setTimeout(done, ms); });
let playing = null;

function tell(text) {
  words.textContent = text;
  note.hidden = !text;
}

export function stopDemo() {
  if (!playing) return;
  playing.stopped = true;
  playing = null;
  box.readOnly = false;
  box.value = "";
  tell("");
}

async function type(line, turn) {
  if (calm.matches) box.value = line;
  else for (const letter of line) {
    if (turn.stopped) return;
    box.value += letter;
    await pause(KEY_MS);
  }
  await pause(500);
}

export async function playDemo() {
  const turn = playing = { stopped: false };
  stopButton.hidden = false;
  box.readOnly = true;
  tell("Asha is vegetarian and allergic to peanuts. Her messages are typed for you. Genie’s answers are live.");
  for (const [number, line] of LINES.entries()) {
    if (number) await pause(READ_MS);
    if (!turn.stopped) await type(line, turn);
    if (turn.stopped) return;
    box.value = "";
    await send(line);
    if (turn.stopped) return;
  }
  stopDemo();
  const bill = document.querySelector("#messages .bill .actions");
  stopButton.hidden = true;
  tell(bill ? "Your turn. Nothing is ordered until you say yes." : "Over to you. The chat is yours now.");
}

stopButton.addEventListener("click", () => { stopDemo(); box.focus(); });
// While the demo types, Send does nothing. After it, the first message of your own ends the note, and so does your yes.
document.getElementById("composer").addEventListener("submit", (event) => {
  if (!playing) { tell(""); return; }
  event.preventDefault();
  event.stopImmediatePropagation();
}, true);
document.getElementById("messages").addEventListener("click", ({ target }) => { if (target.closest(".yes")) tell(""); });
