// How dishes, bills and orders look, and nothing else: no requests, no page. The website draws with this,
// and so does the card that an assistant's app shows in its own chat (card/card.js).
import { DIETS, allergenName, clock, foodMark, h, icon, list, rupees, svg } from "./dom.js";
import { dishPicture } from "./plates.js";

export const HEADLINES = {
  PLACED: "Order placed", ACCEPTED: "The restaurant has your order", PREPARING: "Your food is being made",
  OUT_FOR_DELIVERY: "On its way to you", DELIVERED: "Delivered", CANCELLED: "Cancelled",
};
const STAGES = {
  PLACED: "Placed", ACCEPTED: "Accepted", PREPARING: "Preparing", OUT_FOR_DELIVERY: "Out for delivery", DELIVERED: "Delivered",
};
const NAMES = Object.keys(STAGES);

// `onAdd` puts the dish in the cart and throws if that is refused.
export function dishRow(dish, number, onAdd, done = "Added") {
  const problem = h("p", { class: "problem", role: "alert", hidden: true });
  const add = h("button", { type: "button", "aria-label": `Add ${dish.name} from ${dish.restaurant_name}` }, "Add");
  add.addEventListener("click", async () => {
    add.disabled = true;
    problem.hidden = true;
    try {
      await onAdd(dish);
      add.textContent = done;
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
  return h("li", {}, h("span", { class: "served" }, dishPicture(dish.name), number > 0 && h("span", { class: "number" }, String(number))),
    h("div", {}, h("h3", {}, foodMark(dish.veg_type), dish.name), h("p", {}, facts.join(" · ")), h("p", {}, contains), problem),
    h("span", { class: "price" }, rupees(dish.price)), add);
}

// The best dish of each place first, then the rest of each menu, then what comes close.
export function bestFirst({ restaurants, alternatives }) {
  const venues = restaurants.map((venue) => venue.matching_dishes.map((dish) => ({ ...dish, restaurant_name: venue.name })));
  return [...venues.map((menu) => menu[0]), ...venues.flatMap((menu) => menu.slice(1)), ...alternatives].filter(Boolean);
}

export function leftOut({ ALLERGEN_CONFLICT: allergens, DIET_CONFLICT: diet, RESTAURANT_CLOSED: closed }) {
  const left = [allergens && `${allergens} with your allergens`, diet && `${diet} outside your diet`,
    closed && `${closed} at closed restaurants`].filter(Boolean);
  return left.length ? `Dishes left out: ${list(left)}.` : "";
}

// Everything on a bill above its buttons. An assistant's app doesn't know the profile, so there the
// allergies are not named.
export function billBody(preview, profile) {
  if (preview.status === "needs_second_confirmation") {
    return [h("h3", {}, "One more yes needed"), h("p", {}, `This order is ${preview.reason}, so Twiggy asks twice. Nothing is placed yet.`)];
  }
  const { checks, cart } = preview;
  const check = (ok, text) => h("li", { class: ok ? "ok" : "warn" }, icon(ok ? "check" : "alert"), text);
  const shared = cart.items.some((item) => item.person);
  const own = (text) => (shared ? `Yours: ${text[0].toLowerCase()}${text.slice(1)}` : text);
  const unknown = checks.unknown_allergens;
  const known = profile?.allergens.filter((allergen) => !unknown.includes(allergen)) ?? [];
  const allergies = !profile ? "Checked against your allergies" : known.length ? `No ${list(known.map(allergenName))}` : "No allergies to avoid";
  return [h("h3", {}, cart.restaurant_name), itemLines(cart.items, preview.total),
    h("p", {}, "To ", h("b", {}, preview.deliver_to), `, in about ${preview.eta_minutes} minutes.`),
    h("ul", { class: "checks" },
      checks.diet !== "nonveg" && check(checks.diet_ok, own(`${DIETS[checks.diet]} only`)),
      (known.length || !unknown.length) && check(true, own(allergies)),
      unknown.length > 0 && check(false, `Can’t check ${list(unknown)} against the menu`),
      shared && check(true, "Every friend’s dishes fit that friend’s own rules"),
      checks.notes?.map((note) => check(false, note)),
      check(!checks.over_budget, checks.over_budget ? `Over your ${rupees(checks.budget)} budget, so you’ll be asked twice` : `Within your ${rupees(checks.budget)} budget`),
      checks.above_2000 && check(false, "Above ₹2,000, so you’ll be asked twice"))];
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

// Where the scooter was last drawn, so that a new status moves it instead of making it jump.
const reached = new Map();

export const isFinal = (order) => order.status === "DELIVERED" || order.status === "CANCELLED";

export function road(order, times) {
  const now = NAMES.indexOf(order.status);
  const rider = h("span", { class: "rider" });
  rider.append(svg("svg", { viewBox: "0 0 48 34", "aria-hidden": "true" },
    svg("path", { class: "box", d: "M3 4h13a2 2 0 0 1 2 2v11H3z" }), svg("path", { class: "frame", d: "M5 24h4a7 7 0 0 1 13 0h7l5-13h-5M34 11l6 13M20 18h10" }),
    svg("circle", { cx: 15, cy: 27, r: 5 }), svg("circle", { cx: 39, cy: 27, r: 5 })));
  const place = `${(now / (NAMES.length - 1)) * 100}%`;
  const before = reached.get(order.order_id) ?? place;
  reached.set(order.order_id, place);
  rider.style.left = place;
  if (before !== place && !matchMedia("(prefers-reduced-motion: reduce)").matches) {
    rider.animate({ left: [before, place] }, { duration: 900, easing: "cubic-bezier(.3, .7, .2, 1)" });
  }
  return h("div", { class: "road" }, h("div", { class: "lane", "aria-hidden": "true" }, rider),
    h("ol", { class: "stages" }, Object.entries(STAGES).map(([status, name]) =>
      h("li", { class: times[status] && "done", "aria-current": status === order.status && "step" },
        name, times[status] && h("time", { datetime: times[status] }, clock(times[status]))))));
}

export function orderBody(order) {
  const times = Object.fromEntries(order.history.map((step) => [step.status, step.at]));
  return [
    h("div", { class: "headline" }, h("h3", { role: "status" }, HEADLINES[order.status]),
      !isFinal(order) && h("p", { class: "left" }, h("b", {}, String(order.minutes_left)), ` ${order.minutes_left === 1 ? "minute" : "minutes"} left`)),
    h("p", {}, `${order.restaurant_name}, to ${order.deliver_to}`),
    order.status !== "CANCELLED" && road(order, times),
    order.demo_speed > 1 && !isFinal(order) && h("p", { class: "quiet" },
      `A demonstration: after two minutes the kitchen runs ${order.demo_speed} times faster than real time.`),
    itemLines(order.items, order.total),
  ];
}
