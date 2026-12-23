// The three things Genie can put in front of you: dishes, a bill to approve, and an order on its way.
import { api } from "./api.js";
import { DIETS, allergenName, clock, foodMark, h, icon, list, rupees } from "./dom.js";
import { dishPicture } from "./plates.js";
import { state, update } from "./state.js";

const SHOWN = 3;
const SETTLE_MS = 600;

function dishRow(dish, number) {
  const problem = h("p", { class: "problem", role: "alert", hidden: true });
  const add = h("button", { type: "button", "aria-label": `Add ${dish.name} from ${dish.restaurant_name}` }, "Add");
  add.addEventListener("click", async () => {
    add.disabled = true;
    problem.hidden = true;
    try {
      update({ cart: await api("/cart/items", { method: "POST", body: { dish_id: dish.id, quantity: 1 } }) });
      add.textContent = "Added";
      setTimeout(() => { add.textContent = "Add"; }, 1500);
    } catch (error) {
      problem.textContent = error.message;
      problem.hidden = false;
    } finally {
      add.disabled = false;
    }
  });
  const facts = [dish.restaurant_name, `${dish.eta_minutes} min`, dish.spice_level ? `spice\u00a0${dish.spice_level}\u00a0of\u00a05` : "not spicy"];
  const contains = dish.allergens.length ? `Contains ${list(dish.allergens.map(allergenName))}` : "No listed allergens";
  return h("li", {}, h("span", { class: "served" }, dishPicture(dish.name), number && h("span", { class: "number" }, String(number))),
    h("div", {}, h("h3", {}, foodMark(dish.veg_type), dish.name), h("p", {}, facts.join(" · ")), h("p", {}, contains), problem),
    h("span", { class: "price" }, rupees(dish.price)), add);
}

function whySafe(profile) {
  const known = profile.allergens.filter((allergen) => !profile.unknown_allergens.includes(allergen));
  const checks = ["open now", profile.diet !== "nonveg" && DIETS[profile.diet].replace(/^[VE]/, (letter) => letter.toLowerCase()), ...known.map((allergen) => `no ${allergenName(allergen)}`)].filter(Boolean);
  return h("p", { class: "safe" }, icon("shield"), h("span", {}, `Checked in code: ${list(checks)}.`,
    profile.unknown_allergens.length ? ` The menus don’t list ${list(profile.unknown_allergens)}, so ask the restaurant.` : ""));
}

export function dishCards(found, shown) {
  const { restaurants, alternatives } = found ?? { restaurants: [], alternatives: [] };
  const venues = restaurants.map((venue) => venue.matching_dishes.map((dish) => ({ ...dish, restaurant_name: venue.name })));
  // Genie's own list first, numbered so that "the first one" means the same to both sides. Without
  // one, the best dish of each place leads.
  const listed = new Set(shown.map((dish) => dish.id));
  const rest = [...venues.map((menu) => menu[0]), ...venues.flatMap((menu) => menu.slice(1)), ...alternatives]
    .filter((dish) => dish && !listed.has(dish.id));
  const ordered = [...shown, ...rest];
  if (!ordered.length) return null;
  const first = shown.length || SHOWN;
  const rows = h("ul", { class: "dishes" }, ordered.slice(0, first).map((dish, n) => dishRow(dish, shown.length > 1 && n + 1)));
  const more = ordered.length > first && h("button", { type: "button", class: "link" }, `Show ${ordered.length - first} more`);
  if (more) more.addEventListener("click", () => { rows.append(...ordered.slice(first).map((dish) => dishRow(dish))); more.remove(); });
  return h("div", { class: "card" }, whySafe(state.profile), rows, more);
}

// The only yellow button on the site is the one that spends money.
export function previewCard(preview, { onYes, onChange, no = "Change something" }, profile = state.profile) {
  const second = preview.status === "needs_second_confirmation";
  const { checks, cart } = preview;
  const problem = h("p", { class: "problem", role: "alert", hidden: true });
  const yes = h("button", { type: "button", class: "yes" }, second ? `Yes, order for ${rupees(preview.total)}` : "Yes, place the order");
  // A double click on "Review order" must not land on the yes that appears under it.
  yes.disabled = true;
  setTimeout(() => { yes.disabled = false; }, SETTLE_MS);
  const change = h("button", { type: "button", onclick: onChange }, no);
  const actions = h("div", { class: "actions" }, yes, change);
  yes.addEventListener("click", async () => {
    yes.disabled = true;
    try {
      await onYes();
    } catch (error) {
      problem.textContent = error.message;
      problem.hidden = false;
      yes.disabled = false;
    }
  });

  const check = (ok, text) => h("li", { class: ok ? "ok" : "warn" }, icon(ok ? "check" : "alert"), text);
  const shared = cart?.items.some((item) => item.person);
  const own = (text) => (shared ? `Yours: ${text[0].toLowerCase()}${text.slice(1)}` : text);
  const body = second
    ? [h("h3", {}, "One more yes needed"), h("p", {}, `This order is ${preview.reason}, so Twiggy asks twice. Nothing is placed yet.`)]
    : [h("h3", {}, cart.restaurant_name), itemLines(cart.items, preview.total),
      h("p", {}, "To ", h("b", {}, preview.deliver_to), `, in about ${preview.eta_minutes} minutes.`),
      h("ul", { class: "checks" },
        checks.diet !== "nonveg" && check(checks.diet_ok, own(`${DIETS[checks.diet]} only`)),
        checks.unknown_allergens.length ? check(false, `Can’t check ${list(checks.unknown_allergens)} against the menu`)
          : check(true, own(profile.allergens.length ? `No ${list(profile.allergens.map(allergenName))}` : "No allergies to avoid")),
        shared && check(true, "Every friend’s dishes fit that friend’s own rules"),
        checks.notes?.map((note) => check(false, note)),
        check(!checks.over_budget, checks.over_budget ? `Over your ${rupees(checks.budget)} budget, so you’ll be asked twice` : `Within your ${rupees(checks.budget)} budget`),
        checks.above_2000 && check(false, "Above ₹2,000, so you’ll be asked twice"))];
  const card = h("div", { class: "card bill" }, body, problem, actions, h("p", { class: "quiet" }, `Valid until ${clock(preview.expires_at)}.`));
  // A new message replaces the offer, so its button must not stay clickable.
  card.addEventListener("settle", () => { actions.remove(); card.lastChild.remove(); }, { once: true });
  return card;
}

// In a group order every person's dishes stand under their name, with a sum when there is something to add up.
export function itemLines(items, total) {
  const shared = items.some((item) => item.person);
  const sum = (lines) => lines.length > 1 && rupees(lines.reduce((all, line) => all + line.line_total, 0));
  const who = (item, n) => shared && (n === 0 || item.person !== items[n - 1].person)
    && h("tr", { class: "who" }, h("th", { colspan: 2 }, item.person ?? "You"), h("td", {}, sum(items.filter((line) => line.person === item.person))));
  return h("table", { class: "lines" },
    h("tbody", {}, items.map((item, n) => [who(item, n), h("tr", {}, h("td", {}, `${item.quantity} ×`), h("th", { scope: "row" }, item.name), h("td", {}, rupees(item.line_total)))])),
    h("tfoot", {}, h("tr", {}, h("td"), h("th", { scope: "row" }, "Total"), h("td", {}, rupees(total)))));
}
