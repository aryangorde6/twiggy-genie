// The card an assistant's app shows in its own chat for dishes, a bill or an order (the MCP Apps standard).
//
// It runs in a closed frame without network, cookies or storage. It knows only the answer the app hands
// it, and it can only ask the app: open a link, put a sentence in the chat, read the order again.
// It can't order. The server can't tell a click in here from a call by the AI, so the yes stays outside.
import { clock, h, icon, rupees } from "../js/dom.js";
import { bestFirst, billBody, dishRow, isFinal, leftOut, orderBody } from "../js/draw.js";

const SHOWN = 3;
const ANSWER_MS = 60_000;
const FOLLOW_MS = 30_000;

const page = document.getElementById("card");
const asked = new Map();
let number = 0;
let app = {};
let timer;

const post = (message) => window.parent.postMessage({ jsonrpc: "2.0", ...message }, "*");
const tell = (method, params = {}) => post({ method, params });

function ask(method, params) {
  const id = ++number;
  return new Promise((resolve, reject) => {
    asked.set(id, { resolve, reject });
    setTimeout(() => { if (asked.delete(id)) reject(new Error("No answer")); }, ANSWER_MS);
    post({ id, method, params });
  });
}

async function say(text, otherwise) {
  try {
    await ask("ui/message", { role: "user", content: [{ type: "text", text }] });
  } catch {
    throw new Error(otherwise);
  }
}

// Only the id goes into the chat. A name comes from a restaurant, and this sentence counts as yours.
const addDish = (dish) => say(`Add dish ${dish.id} to my cart.`, `Type “add ${dish.id}” in the chat.`);

function dishes(found) {
  const all = bestFirst(found);
  const rows = h("ul", { class: "dishes" }, all.slice(0, SHOWN).map((dish) => dishRow(dish, 0, addDish, "Asked")));
  const more = all.length > SHOWN && h("button", { type: "button", class: "link" }, `Show ${all.length - SHOWN} more`);
  if (more) more.addEventListener("click", () => { rows.append(...all.slice(SHOWN).map((dish) => dishRow(dish, 0, addDish, "Asked"))); more.remove(); });
  return [found.note && h("p", {}, found.note), all.length ? rows : !found.note && h("p", {}, "Nothing fits. Try another dish or a higher price."),
    more, h("p", { class: "quiet" }, icon("shield"), `Twiggy checks every dish against your profile. ${leftOut(found.excluded)}`)];
}

// The person opens our own page and says yes there. Afterwards the assistant can look up what they bought.
function sayYes(link) {
  const problem = h("p", { class: "problem", role: "alert", hidden: true });
  const button = (props, text, action) => {
    const node = h("button", { type: "button", ...props }, text);
    node.addEventListener("click", async () => {
      node.disabled = true;
      problem.hidden = true;
      await action().catch((error) => { problem.textContent = error.message; problem.hidden = false; });
      node.disabled = false;
    });
    return node;
  };
  const open = () => ask("ui/open-link", { url: link }).catch(() => { throw new Error("This app can’t open the page. Use the link in the message."); });
  return [h("p", {}, "Nothing is ordered yet. Only you can say yes, on Twiggy’s own page."), problem,
    h("div", { class: "actions" }, button({ class: "yes" }, "Open my bill", open),
      button({}, "I’ve said yes", () => say("I have answered on Twiggy’s page. Show me my order.", "Tell your assistant that you said yes.")))];
}

const until = (answer) => h("p", { class: "quiet" }, `Valid until ${clock(answer.expires_at)}.`);

function follow(order) {
  if (isFinal(order) || !app.hostCapabilities?.serverTools) return;
  timer = setTimeout(async () => {
    if (document.hidden) { follow(order); return; }
    // An app that says no once is not asked again.
    const latest = await ask("tools/call", { name: "track_order", arguments: { order_id: order.order_id } }).catch(() => null);
    if (latest) show(latest);
  }, FOLLOW_MS);
}

// A refusal has no structured content, only the text that the assistant reads.
function answerIn({ structuredContent, content }) {
  if (structuredContent) return structuredContent;
  try { return JSON.parse(content[0].text); } catch { return null; }
}

function show(result) {
  clearTimeout(timer);
  const answer = answerIn(result), meta = result._meta;
  const link = meta?.["twiggy/approve_at"] ?? answer?.approve_at;
  let parts;
  if (!answer) parts = [h("p", {}, "The answer is in the chat.")];
  else if (answer.error) parts = [h("p", { class: "refused" }, icon("stop"), answer.error.message)];
  else if (answer.restaurants) parts = dishes(answer);
  else if (answer.status === "waiting_for_yes") parts = [h("h3", {}, `${rupees(answer.total)}, waiting for your yes`), sayYes(link), until(answer)];
  else if (answer.order_id) parts = orderBody(answer);
  else {
    const again = answer.second_confirmation_id && `Say yes in the chat again to order for ${rupees(answer.total)}.`;
    parts = [billBody(answer), link ? sayYes(link) : h("p", {}, again || "Nothing is ordered yet. Say yes in the chat to go on."), until(answer)];
  }
  page.replaceChildren(...parts.flat(Infinity).filter(Boolean));
  if (answer?.order_id) follow(answer);
}

function dress({ theme, styles } = {}) {
  const root = document.documentElement.style;
  if (theme) root.colorScheme = theme;
  for (const [name, value] of Object.entries(styles?.variables ?? {})) if (value) root.setProperty(name, value);
}

const HEARD = {
  "ui/notifications/tool-result": show,
  "ui/notifications/tool-cancelled": () => page.replaceChildren(h("p", {}, "Stopped before Twiggy answered.")),
  "ui/notifications/host-context-changed": dress,
  "ui/resource-teardown": () => clearTimeout(timer),
  ping: () => {},
};

window.addEventListener("message", ({ source, data }) => {
  if (source !== window.parent || data?.jsonrpc !== "2.0") return;
  if (data.method) {
    HEARD[data.method]?.(data.params ?? {});
    if (data.id !== undefined) post({ id: data.id, ...(data.method in HEARD ? { result: {} } : { error: { code: -32601, message: "Method not found" } }) });
    return;
  }
  const { resolve, reject } = asked.get(data.id) ?? {};
  asked.delete(data.id);
  if (data.error || data.result?.isError) reject?.(new Error(data.error?.message ?? "Refused"));
  else resolve?.(data.result);
});

app = await ask("ui/initialize", { appInfo: { name: "Twiggy Genie", version: "1.0.0" }, appCapabilities: {}, protocolVersion: "2026-01-26" });
dress(app.hostContext);
tell("ui/notifications/initialized");
// The app gives the card as much room as it asks for.
new ResizeObserver(() => tell("ui/notifications/size-changed", {
  width: Math.ceil(window.innerWidth), height: Math.ceil(document.documentElement.getBoundingClientRect().height),
})).observe(document.documentElement);
