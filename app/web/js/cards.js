// The three things Genie can put in front of you: dishes, a bill to approve, and an order on its way.
import { api } from "./api.js";
import { DIETS, allergenName, clock, h, icon, list, rupees } from "./dom.js";
import { bestFirst, billBody, dishRow } from "./draw.js";
import { state, update } from "./state.js";

const SHOWN = 3;
const SETTLE_MS = 600;

const addToCart = async (dish) => update({ cart: await api("/cart/items", { method: "POST", body: { dish_id: dish.id, quantity: 1 } }) });

function whySafe(profile) {
  const known = profile.allergens.filter((allergen) => !profile.unknown_allergens.includes(allergen));
  const checks = ["open now", profile.diet !== "nonveg" && DIETS[profile.diet].replace(/^[VE]/, (letter) => letter.toLowerCase()), ...known.map((allergen) => `no ${allergenName(allergen)}`)].filter(Boolean);
  return h("p", { class: "safe" }, icon("shield"), h("span", {}, `Checked in code: ${list(checks)}.`,
    profile.unknown_allergens.length ? ` The menus don’t list ${list(profile.unknown_allergens)}, so ask the restaurant.` : ""));
}

export function dishCards(found, shown) {
  // Genie's own list first, numbered so that "the first one" means the same to both sides. Without
  // one, the best dish of each place leads.
  const listed = new Set(shown.map((dish) => dish.id));
  const rest = found ? bestFirst(found).filter((dish) => !listed.has(dish.id)) : [];
  const ordered = [...shown, ...rest];
  if (!ordered.length) return null;
  const first = shown.length || SHOWN;
  const rows = h("ul", { class: "dishes" }, ordered.slice(0, first).map((dish, n) => dishRow(dish, shown.length > 1 && n + 1, addToCart)));
  const more = ordered.length > first && h("button", { type: "button", class: "link" }, `Show ${ordered.length - first} more`);
  if (more) more.addEventListener("click", () => { rows.append(...ordered.slice(first).map((dish) => dishRow(dish, 0, addToCart))); more.remove(); });
  return h("div", { class: "card" }, whySafe(state.profile), rows, more);
}

// The only yellow button on the site is the one that spends money.
export function previewCard(preview, { onYes, onChange, no = "Change something" }, profile = state.profile) {
  const second = preview.status === "needs_second_confirmation";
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

  const card = h("div", { class: "card bill" }, billBody(preview, profile), problem, actions, h("p", { class: "quiet" }, `Valid until ${clock(preview.expires_at)}.`));
  // A new message replaces the offer, so its button must not stay clickable.
  card.addEventListener("settle", () => { actions.remove(); card.lastChild.remove(); }, { once: true });
  return card;
}
