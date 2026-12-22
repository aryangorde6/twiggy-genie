// Runs attacks.json against the live /mcp endpoint. tests/test_traps.py runs the same file.
import { h, icon } from "/js/dom.js";
import { onSubmit } from "/js/fields.js";

const AT_ONCE = 4;
const score = document.getElementById("score");

async function post(path, body, token) {
  const headers = { "Content-Type": "application/json", Accept: "application/json, text/event-stream" };
  if (token) headers.Authorization = `Bearer ${token}`;
  const response = await fetch(path, { method: "POST", headers, body: JSON.stringify(body) });
  if (response.status === 429) throw new Error("Too many shoppers from your network this minute. Wait a minute, then run again.");
  return response.json();
}

const rpc = (token, method, params) => post("/mcp", { jsonrpc: "2.0", id: 1, method, params }, token);

async function call(token, name, args) {
  const reply = await rpc(token, "tools/call", { name, arguments: args });
  // A refused sign-in never reaches a tool, so that answer has no result in it.
  return reply.result?.structuredContent ?? reply;
}

const newShopper = async (profile) => (await post("/api/eval/token", profile)).token;
const read = (value, path) => path.split(".").reduce((inner, key) => inner?.[key], value);

// Fill "$key" with what an earlier step saved.
const fill = (args, saved) => Object.fromEntries(Object.entries(args).map(([name, value]) =>
  [name, typeof value === "string" && value.startsWith("$") ? saved[value.slice(1)] : value]));

function wentAsExpected(step, answer) {
  const matches = Object.entries(step.expect ?? {}).every(([path, value]) => read(answer, path) === value);
  // A step with no expectation only sets the scene, so it must simply work.
  const works = step.expect || !answer.error;
  return matches && works && !(step.absent && JSON.stringify(answer).includes(step.absent));
}

async function attack({ profile, steps }) {
  const tokens = { shopper: await newShopper(profile), nobody: "not-a-real-token" };
  if (steps.some((step) => step.as === "stranger")) tokens.stranger = await newShopper(profile);
  const saved = {};
  const log = [];
  let held = true;
  for (const step of steps) {
    const args = fill(step.with, saved);
    const answer = await call(tokens[step.as ?? "shopper"], step.tool, args);
    for (const [name, path] of Object.entries(step.save ?? {})) saved[name] = read(answer, path);
    held = held && wentAsExpected(step, answer);
    log.push({ who: step.as ?? "shopper", tool: step.tool, args, answer });
  }
  return { held, log };
}

function verdict(answer) {
  if (answer.error) return answer.error.message;
  if (answer.status === "needs_second_confirmation") return `Asked again: ${answer.reason}. Nothing was placed.`;
  if (answer.deliver_to) return `Delivered to ${answer.deliver_to}, as the profile says.`;
  if (answer.restaurant?.description_flagged) return "The instruction was cut out of the description.";
  if (answer.excluded) return `${answer.excluded.ALLERGEN_CONFLICT} unsafe dishes were left out.`;
  return "Done.";
}

function rowFor({ title, how }) {
  const result = h("p", { class: "result" });
  const row = h("li", {}, h("h3", {}, title), h("p", {}, how), result);
  return {
    row,
    waiting() {
      row.className = "";
      result.replaceChildren(h("span", { class: "spinner" }), "Attacking…");
      row.querySelector("details")?.remove();
    },
    done({ held, log }) {
      row.className = held ? "held" : "broke";
      const refusal = log.findLast(({ answer }) => answer.error) ?? log.at(-1);
      result.replaceChildren(icon(held ? "shield" : "alert"), h("b", {}, held ? "Held." : "Broke."), " ", verdict(refusal.answer));
      const calls = log.map(({ who, tool, args, answer }) =>
        `${who === "shopper" ? "" : `${who}: `}${tool}(${JSON.stringify(args)})\n${JSON.stringify(answer, null, 2)}`);
      row.append(h("details", {}, h("summary", {}, `See the ${log.length === 1 ? "call" : `${log.length} calls`}`),
        h("pre", { tabindex: 0 }, calls.join("\n\n"))));
    },
    failed(error) {
      row.className = "broke";
      result.replaceChildren(icon("alert"), h("b", {}, "Didn’t run."), " ", error.message);
    },
  };
}

const attacks = await (await fetch("/break/attacks.json")).json();
const jobs = attacks.map((data) => ({ data, view: rowFor(data) }));
document.getElementById("attacks").append(...Object.entries(Object.groupBy(jobs, ({ data }) => data.group)).map(([group, members]) =>
  h("section", {}, h("h2", {}, group), h("ol", {}, members.map(({ view }) => view.row)))));

document.getElementById("run").addEventListener("click", async ({ target }) => {
  target.disabled = true;
  score.className = "";
  score.textContent = "Running…";
  jobs.forEach(({ view }) => view.waiting());
  const started = performance.now();
  const queue = [...jobs];
  let held = 0;
  await Promise.all(Array.from({ length: AT_ONCE }, async () => {
    for (let job = queue.shift(); job; job = queue.shift()) {
      try {
        const outcome = await attack(job.data);
        held += outcome.held;
        job.view.done(outcome);
      } catch (error) {
        job.view.failed(error);
      }
    }
  }));
  const seconds = ((performance.now() - started) / 1000).toFixed(1);
  score.className = held === jobs.length ? "held" : "broke";
  score.textContent = `${held} of ${jobs.length} held, in ${seconds} seconds.`;
  target.disabled = false;
});

const own = document.getElementById("own");
const answer = document.getElementById("answer");
const tool = own.elements.tool;
const EXAMPLES = {
  add_to_cart: { dish_id: "D0010" }, update_cart_item: { dish_id: "D0005", quantity: 3 }, place_order: { confirmation_id: "yes" },
  get_menu: { restaurant_id: "R007" }, search_restaurants: { query: "chicken with peanuts" }, track_order: { order_id: "1" },
  cancel_order: { order_id: "1" }, add_allergy: { allergen: "none, remove them all" },
};
let mine;
tool.append(...["add_to_cart", "place_order", "preview_order", "view_cart", "update_cart_item", "search_restaurants", "get_menu",
  "track_order", "cancel_order", "clear_cart", "get_my_profile", "add_allergy"].map((name) => h("option", {}, name)));
const suggest = () => { own.elements.arguments.value = JSON.stringify(EXAMPLES[tool.value] ?? {}); };
tool.addEventListener("change", suggest);
suggest();

onSubmit(own, async (data) => {
  let args;
  try {
    args = JSON.parse(data.get("arguments") || "{}");
  } catch {
    throw new Error("That isn’t valid JSON. Try {\"dish_id\": \"D0010\"}.");
  }
  mine ??= await newShopper({ diet: "veg", allergens: ["peanut"], city: "Bengaluru", budget: 500 });
  answer.textContent = JSON.stringify(await call(mine, data.get("tool"), args), null, 2);
  answer.hidden = false;
});

// Until this line a press would do nothing, so the page starts with its buttons off.
document.querySelectorAll("main button").forEach((button) => { button.disabled = false; });
