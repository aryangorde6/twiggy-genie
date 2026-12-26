// What a friend sees after opening the link: say who you are, pick your dishes, watch the order come.
// The link's secret stands after the #, so it is never part of a page address in a log.
import { api } from "/js/api.js";
import { allergenName, foodMark, h, icon, list, plural, rupees } from "/js/dom.js";
import { HEADLINES, road } from "/js/draw.js";
import { allergenPills, dietPills, onSubmit } from "/js/fields.js";
import { genie } from "/js/genie.js";
import { dishPicture } from "/js/plates.js";

const CHECK_MS = 4000;
const main = document.getElementById("main");
let at, seen, menu, rows, live;

const field = (mood, ...rest) => h("section", { class: "field door" }, genie(mood), ...rest);
const refresh = async () => { seen = await api(at); };
const dishCount = (count) => (count === 1 ? "1 dish" : `${count} dishes`);

function message(mood, title, text) {
  main.replaceChildren(field(mood, h("h1", { tabindex: -1 }, title), h("p", {}, text)));
}

// 1. Who are you?

function askWho() {
  const me = seen.me ?? { name: "", diet: "nonveg", allergens: [], unknown_allergens: [] };
  const form = h("form", { class: "wish" },
    h("label", {}, "Your name", h("input", { name: "name", autocomplete: "given-name", maxlength: 24, value: me.name, required: true })),
    h("fieldset", {}, h("legend", {}, "I eat"), h("div", { class: "pills" }, dietPills(me.diet))),
    h("fieldset", {}, h("legend", {}, "Never give me"), h("div", { class: "pills" }, allergenPills(me.allergens))),
    h("label", {}, "Another allergy ", h("span", { class: "optional" }, "optional"),
      h("input", { name: "other", maxlength: 200, value: me.unknown_allergens.join(", "), placeholder: "sesame, mustard" })),
    h("p", { class: "problem", role: "alert", hidden: true }),
    h("button", { class: "primary" }, seen.me ? "Save" : "See the menu"));
  onSubmit(form, async (data) => {
    const others = data.get("other").split(",").map((text) => text.trim()).filter(Boolean);
    seen = await api(`${at}/me`, { method: "POST", body: { name: data.get("name"), diet: data.get("diet"), allergens: [...data.getAll("allergens"), ...others] } });
    await pick();
  });
  main.replaceChildren(field("ask",
    h("h1", { tabindex: -1 }, seen.me ? "Change your name or rules" : `${seen.host} is ordering from ${seen.restaurant_name}`),
    h("p", {}, `${seen.me ? "" : "Pick what you want too, without signing up. "}${seen.host} sees your name and your dishes, but not your allergies.`),
    form));
}

// 2. Pick

function choice(dish) {
  const problem = h("p", { class: "problem", role: "alert", hidden: true });
  const count = h("output", { "aria-label": "Quantity" });
  const button = (label, sign, step) => h("button", { type: "button", "aria-label": `${label} ${dish.name}, ${rupees(dish.price)}`, onclick: () => change(step) }, sign);
  const less = button("One less", "−", -1);
  const more = button("One more", "+", 1);
  const add = button("Add", "Add", 1);
  const stepper = h("span", { class: "stepper" }, less, count, more);

  async function change(step) {
    const buttons = [less, more, add];
    buttons.forEach((each) => { each.disabled = true; });
    problem.hidden = true;
    try {
      seen = await api(`${at}/dishes/${dish.id}`, { method: "PUT", body: { quantity: Number(count.textContent) + step } });
    } catch (error) {
      problem.textContent = error.message;
      problem.hidden = false;
      if (error.code === "GROUP_CLOSED") await refresh().catch(() => {});
    }
    buttons.forEach((each) => { each.disabled = false; });
    paint();
    (!add.hidden ? add : step < 0 ? less : more).focus();
  }

  const facts = [dish.spice_level ? `Spice ${dish.spice_level} of 5` : "Not spicy", dish.allergens.length ? `contains ${list(dish.allergens.map(allergenName))}` : "no listed allergens"];
  const node = h("li", {}, h("span", { class: "served" }, dishPicture(dish.name)),
    h("div", {}, h("h3", {}, foodMark(dish.veg_type), dish.name), h("p", {}, facts.join(", ")), problem),
    h("span", { class: "price" }, rupees(dish.price)), h("span", { class: "amount" }, add, stepper));
  return { node, set(quantity, open) {
    count.textContent = String(quantity);
    add.hidden = !open || quantity > 0;
    less.hidden = more.hidden = !open;
    stepper.hidden = !quantity;
  } };
}

const why = (dish) => {
  const has = dish.allergens.filter((allergen) => seen.me.allergens.includes(allergen));
  if (has.length) return `has ${list(has.map(allergenName))}`;
  if (dish.unsafe_reasons.includes("ALLERGEN_CONFLICT")) return "matches one of your allergies";
  return seen.me.diet === "jain" ? "is not Jain" : dish.veg_type === "egg" ? "has egg" : "has meat or fish";
};

async function pick() {
  const { dishes } = await api(`${at}/menu`);
  const byName = [...dishes].sort((one, two) => one.name.localeCompare(two.name) || one.price - two.price);
  menu = byName.filter((dish) => dish.safe_for_you);
  const refused = byName.filter((dish) => !dish.safe_for_you);
  rows = new Map(menu.map((dish) => [dish.id, choice(dish)]));
  const shelf = h("div", { class: "shelf" },
    h("p", { class: "safe" }, icon("shield"), h("span", {}, menu.length === dishes.length
      ? `All ${dishCount(dishes.length)} fit your rules. ` : `${menu.length} of ${dishes.length} dishes fit your rules. `,
    h("button", { type: "button", class: "link", onclick: () => { askWho(); main.querySelector("input").focus(); } }, "Change them"))),
    seen.me.unknown_allergens.length ? h("p", { class: "warning" }, `The menu doesn’t list ${list(seen.me.unknown_allergens)}. Ask the restaurant before you eat.`) : null,
    h("ul", { class: "dishes" }, menu.map((dish) => rows.get(dish.id).node)),
    refused.length ? h("details", {}, h("summary", {}, `${dishCount(refused.length)} left out`),
      h("ul", { class: "refused" }, refused.map((dish) => h("li", {}, h("b", {}, dish.name), ` ${why(dish)}`)))) : null);
  live = { shelf, title: h("h1", { tabindex: -1 }), notice: h("div", {}), people: h("div", {}), strip: h("div", { class: "strip", role: "status" }) };
  main.replaceChildren(
    h("div", { class: "page" }, live.title, live.notice, shelf,
      live.people),
    live.strip);
  paint();
  main.querySelector("h1").focus();
}

// Everything that changes while the menu stays: my numbers, everyone's picks, and what the host is doing.
function paint() {
  const open = seen.status === "open";
  const mine = seen.people.find((person) => person.name === seen.me.name)?.dishes ?? [];
  for (const [id, row] of rows) row.set(mine.find((dish) => dish.dish_id === id)?.quantity ?? 0, open);
  // A dish picked before the rules changed is no longer on the list, but it has to be taken off.
  const wrong = mine.filter((dish) => !rows.has(dish.dish_id));
  live.title.textContent = open ? `Pick from ${seen.restaurant_name}` : `${seen.host} is looking at the bill`;
  live.shelf.hidden = !open;
  live.notice.replaceChildren(...[
    !open && h("p", {}, `Nothing can change now. If you forgot something, ask ${seen.host} to open the list again. This page follows by itself.`),
    ...wrong.map((dish) => h("p", { class: "notice" }, icon("alert"), h("span", {}, `${dish.name} no longer fits your rules. `,
      open && h("button", { type: "button", class: "link", onclick: async () => { seen = await api(`${at}/dishes/${dish.dish_id}`, { method: "PUT", body: { quantity: 0 } }); paint(); } }, "Take it off")))),
  ].filter(Boolean));
  live.people.replaceChildren(everyone());
  const count = mine.reduce((sum, dish) => sum + dish.quantity, 0);
  live.strip.replaceChildren(h("span", {}, count ? `${dishCount(count)} saved` : "Nothing picked yet"), h("span", { class: "price" }, `${rupees(seen.me.total)} of ${rupees(seen.limit_each)}`));
}

function everyone() {
  return h("section", {}, h("h2", {}, "On this order"), h("ul", { class: "people" }, seen.people.map((person) => h("li", {},
    h("h3", {}, person.name, person.name === seen.me?.name ? h("span", { class: "optional" }, " you") : null),
    person.dishes.length ? h("ul", {}, person.dishes.map((dish) => h("li", {}, `${dish.quantity} × ${dish.name}`,
      dish.not_for_you.length ? h("span", { class: "avoid" }, icon("alert"), `${list(dish.not_for_you.map(allergenName))}, not for you`) : null)))
      : h("p", { class: "quiet" }, "Nothing yet")))));
}

// 3. Ordered

function follow() {
  const { order, host } = seen;
  const times = Object.fromEntries(order.history.map((step) => [step.status, step.at]));
  const title = { ...HEADLINES, PLACED: `${host} has ordered`, OUT_FOR_DELIVERY: `On its way to ${host}` }[order.status];
  const text = { CANCELLED: `${host} cancelled it.`, DELIVERED: `It is with ${host}. Enjoy your meal.` }[order.status]
    ?? `It reaches ${host} in about ${plural(order.minutes_left, "minute")}.`;
  main.replaceChildren(
    field(order.status === "CANCELLED" ? "no" : "happy", h("h1", { tabindex: -1 }, title), h("p", {}, text)),
    h("div", { class: "page" }, order.status === "CANCELLED" ? null : h("div", { class: "card" }, road(order, times)), everyone()));
}

function show() {
  if (seen.status === "ended") message("no", "This order was called off", `${seen.host} emptied the cart. Ask for a new link if you are still hungry.`);
  else if (seen.order) follow();
  else if (seen.me) return pick();
  else if (seen.status === "billed") message("think", "You are just too late", `${seen.host} is looking at the bill. Ask ${seen.host} to open the list again, then come back to this page.`);
  else askWho();
  return undefined;
}

async function check() {
  if (!seen || document.hidden || seen.status === "ended" || ["DELIVERED", "CANCELLED"].includes(seen.order?.status)) return;
  const before = seen;
  const now = await api(at);
  // My own tap may have been answered in the meantime, and that answer is newer.
  if (seen !== before || JSON.stringify(now) === JSON.stringify(before)) return;
  seen = now;
  const writing = main.querySelector("form");
  if (writing && now.status === "open") return;
  if (!writing && live && now.me && before.me && !now.order && now.status !== "ended") paint();
  else await show();
}

async function start() {
  const link = location.hash.slice(1);
  at = `/groups/${encodeURIComponent(link)}`;
  seen = live = undefined;
  try {
    if (!link) throw new Error();
    await refresh();
    document.title = `${seen.host}’s order · Twiggy Genie`;
    await show();
  } catch (error) {
    const gone = !link || error.status === 404 || error.status === 422;
    message("no", gone ? "This link doesn’t work any more" : "That didn’t work",
      gone ? "Links last twelve hours. Ask your friend for a new one." : error.message);
  }
}

window.addEventListener("hashchange", start);
document.addEventListener("visibilitychange", () => check().catch(() => {}));
setInterval(() => check().catch(() => {}), CHECK_MS);
start();
