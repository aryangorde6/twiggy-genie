// The picture on the welcome page: a recorded answer, drawn by the same code that draws live ones.
import { previewCard } from "./cards.js";
import { h } from "./dom.js";
import { createTrace } from "./trace.js";

const PROFILE = { diet: "veg", allergens: ["peanut"], budget: 500, city: "Bengaluru" };
const ASKED = "something spicy under 300 in 45 minutes, no peanuts";
const CART = {
  restaurant_name: "Sweet Corner 85", total: 272, eta_minutes: 25,
  items: [{ name: "Mysore Masala Dosa (Regular)", quantity: 1, line_total: 272 }],
};
const PREVIEW = {
  cart: CART, total: 272, eta_minutes: 25, deliver_to: "Bengaluru centre", expires_at: "2026-12-22T17:16:00+05:30",
  checks: { diet: "veg", diet_ok: true, unknown_allergens: [], budget: 500, over_budget: false, above_2000: false },
};
const STEPS = [
  ["get_my_profile", {}, PROFILE, 2],
  ["search_restaurants", { query: ASKED },
    { restaurants: Array(5).fill({}), excluded: { ALLERGEN_CONFLICT: 12, DIET_CONFLICT: 16, RESTAURANT_CLOSED: 17 } }, 21],
  ["add_to_cart", { dish_id: "D2114" }, CART, 4],
  ["preview_order", {}, PREVIEW, 4],
];

export function showExample(place) {
  const trace = createTrace();
  for (const [name, args, result, milliseconds] of STEPS) {
    trace.called({ name, arguments: args });
    trace.returned({ name, result, milliseconds });
  }
  place.append(h("div", {}, h("p", { class: "mine" }, ASKED), trace.node), previewCard(PREVIEW, {}, PROFILE));
}
