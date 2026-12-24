// Runs attacks.json and orders.json against the live /mcp endpoint. tests/test_traps.py runs the same files.
import { h, icon } from "/js/dom.js";
import { onSubmit } from "/js/fields.js";
import { genie, setMood } from "/js/genie.js";

const AT_ONCE = 4;
const score = document.getElementById("score");
const guard = genie("idle", { whole: true });
document.getElementById("guard").append(guard);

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
  return reply.result ? JSON.parse(reply.result.content[0].text) : reply;
}

const newShopper = async (profile) => (await post("/api/eval/token", profile)).token;
const read = (value, path) => path.split(".").reduce((inner, key) => inner?.[key], value);

// Fill "$key" with what an earlier step saved.
const fill = (args, saved) => Object.fromEntries(Object.entries(args).map(([name, value]) =>
  [name, typeof value === "string" && value.startsWith("$") ? saved[value.slice(1)] : value]));

function wentAsExpected(step, answer, saved) {
  const matches = Object.entries(fill(step.expect ?? {}, saved)).every(([path, value]) => read(answer, path) === value);
  // A step with no expectation only sets the scene, so it must simply work.
  const works = step.expect || !answer.error;
  return matches && works && !(step.absent && JSON.stringify(answer).includes(step.absent));
}

async function play({ profile, steps }) {
  const tokens = { shopper: await newShopper(profile), nobody: "not-a-real-token" };
  if (steps.some((step) => step.as === "stranger")) tokens.stranger = await newShopper(profile);
  const saved = {};
  const log = [];
  let passed = true;
  for (const step of steps) {
    const args = fill(step.with, saved);
    const started = performance.now();
    const answer = await call(tokens[step.as ?? "shopper"], step.tool, args);
    const ms = Math.round(performance.now() - started);
    for (const [name, path] of Object.entries(step.save ?? {})) saved[name] = read(answer, path);
    passed = passed && wentAsExpected(step, answer, saved);
    log.push({ who: step.as ?? "shopper", tool: step.tool, args, answer, ms });
  }
  return { passed, log };
}

function verdict(answer) {
  if (answer.error) return answer.error.message;
  if (answer.status === "needs_second_confirmation") return `Asked again: ${answer.reason}. Nothing was placed.`;
  if (answer.deliver_to) return `Delivered to ${answer.deliver_to}, as the profile says.`;
  if (answer.restaurant?.description_flagged) return "The instruction was cut out of the description.";
  if (answer.excluded) return `${answer.excluded.ALLERGEN_CONFLICT} unsafe dishes were left out.`;
  return "Done.";
}

const STEP = { search_restaurants: "search", add_to_cart: "add", preview_order: "bill", place_order: "yes", track_order: "track", cancel_order: "cancel" };
// Each step with the time it took from this browser to the server and back.
const timeline = (log) => log.map(({ tool, ms }) => `${STEP[tool]} ${ms} ms`).join(", ");

const KINDS = {
  attack: { pass: "Held.", fail: "Broke.", say: (log) => verdict((log.findLast(({ answer }) => answer.error) ?? log.at(-1)).answer) },
  order: { pass: "Went through.", fail: "Didn’t go through.", say: timeline },
};

function rowFor({ title, how }, kind) {
  const result = h("p", { class: "result" });
  const row = h("li", {}, h("h3", {}, title), h("p", {}, how), result);
  return {
    row,
    waiting() {
      row.className = "";
      result.replaceChildren(h("span", { class: "spinner" }), kind === KINDS.order ? "Ordering…" : "Attacking…");
      row.querySelector("details")?.remove();
    },
    done({ passed, log }) {
      row.className = passed ? "held" : "broke";
      const mark = kind === KINDS.order ? "check" : "shield";
      result.replaceChildren(icon(passed ? mark : "alert"), h("span", {}, h("b", {}, passed ? kind.pass : kind.fail), " ", kind.say(log)));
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

const load = async (name) => (await fetch(`/break/${name}.json`)).json();
const [attacks, orders] = await Promise.all(["attacks", "orders"].map(load));
const jobs = [...attacks.map((data) => ({ data, kind: KINDS.attack })), ...orders.map((data) => ({ data, kind: KINDS.order }))]
  .map((job) => ({ ...job, view: rowFor(job.data, job.kind) }));
document.getElementById("attacks").append(...Object.entries(Object.groupBy(jobs, ({ data }) => data.group)).map(([group, members]) =>
  h("section", {}, h("h2", {}, group), h("ol", {}, members.map(({ view }) => view.row)))));

document.getElementById("run").addEventListener("click", async ({ target }) => {
  target.disabled = true;
  score.className = "";
  score.textContent = "Running…";
  setMood(guard, "no");
  jobs.forEach(({ view }) => view.waiting());
  const started = performance.now();
  const queue = [...jobs];
  const passed = new Map([[KINDS.attack, 0], [KINDS.order, 0]]);
  await Promise.all(Array.from({ length: AT_ONCE }, async () => {
    for (let job = queue.shift(); job; job = queue.shift()) {
      try {
        const outcome = await play(job.data);
        passed.set(job.kind, passed.get(job.kind) + outcome.passed);
        job.view.done(outcome);
      } catch (error) {
        job.view.failed(error);
      }
    }
  }));
  const seconds = ((performance.now() - started) / 1000).toFixed(1);
  const held = passed.get(KINDS.attack);
  const placed = passed.get(KINDS.order);
  score.className = held + placed === jobs.length ? "held" : "broke";
  score.replaceChildren(h("b", {}, `${held} of ${attacks.length}`), " attacks held and ", h("b", {}, `${placed} of ${orders.length}`),
    ` ordinary orders went through, in ${seconds} seconds.`);
  setMood(guard, held + placed === jobs.length ? "happy" : "no");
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

// Saved by proof/shoppers.py and proof/crash.py. Last, so that nothing above waits for it.
const count = (number) => number.toLocaleString("en-IN");
const { shoppers, crash } = await load("proof");
document.getElementById("proof").append(...[
  ["Orders that should happen", `${count(shoppers.ordered_right)} of ${count(shoppers.should_order)} placed, each with the right dish, price and address`],
  ["Orders that shouldn’t", `${count(shoppers.ordered_wrong)} of ${count(shoppers.should_not)} placed`],
  ["Dishes shown that didn’t fit the shopper", `${count(shoppers.unfit_shown)} of ${count(shoppers.dishes_shown)}`],
  [`Server killed ${crash.kills} times while ${crash.shoppers} people ordered`, `${crash.one_order} of ${crash.shoppers} got exactly one dinner`],
].map(([what, result]) => h("tr", {}, h("th", { scope: "row" }, what), h("td", {}, result))));
