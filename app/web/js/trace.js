// One readable line per tool call, with the exact request and answer underneath.
import { DIETS, allergenName, h, icon, list, onPhone, plural, rupees } from "./dom.js";

const cartLine = (cart) => (cart.items.length
  ? `${plural(cart.items.reduce((sum, item) => sum + item.quantity, 0), "item")}, ${rupees(cart.total)}` : "Empty");
const profileLine = (profile) => [
  DIETS[profile.diet], profile.allergens.length ? `no ${list(profile.allergens.map(allergenName))}` : "no allergies",
  `${rupees(profile.budget)} budget`, profile.city,
].join(", ");

function searchLine(found) {
  const { ALLERGEN_CONFLICT: allergens, DIET_CONFLICT: diet, RESTAURANT_CLOSED: closed } = found.excluded;
  const left = [allergens && `${allergens} with your allergens`, diet && `${diet} outside your diet`,
    closed && `${closed} at closed restaurants`].filter(Boolean);
  const places = found.restaurants.length ? `${plural(found.restaurants.length, "place")} found.` : "Nothing fits.";
  return left.length ? `${places} Dishes left out: ${list(left)}.` : places;
}

// Tool name: [what Genie did, what came back].
const STEPS = {
  get_my_profile: ["Read your profile", profileLine],
  add_allergy: ["Saved an allergy", (result) => (result.city ? profileLine(result) : "For this chat only")],
  search_restaurants: ["Searched menus", searchLine],
  get_menu: ["Opened a menu", (menu) => `${menu.restaurant.name}: ${menu.dishes.filter((dish) => dish.safe_for_you).length} of ${menu.dishes.length} dishes are safe for you`],
  add_to_cart: ["Added to your cart", cartLine],
  update_cart_item: ["Changed your cart", cartLine],
  clear_cart: ["Emptied your cart", () => ""],
  view_cart: ["Checked your cart", cartLine],
  preview_order: ["Worked out the bill", (preview) => `${rupees(preview.total)}, about ${preview.eta_minutes} min. Waiting for your yes.`],
  place_order: ["Placed the order", (order) => `${order.restaurant_name}, ${rupees(order.total)}`],
  track_order: ["Checked your order", (order) => order.status.replaceAll("_", " ").toLowerCase()],
  cancel_order: ["Cancelled the order", (order) => order.restaurant_name],
};
const ASKED_AGAIN = ["Asked you again", (answer) => `This order is ${answer.reason}, so nothing is placed yet`];
const REFUSED = { add_to_cart: "Tried to add a dish", place_order: "Tried to place the order", cancel_order: "Tried to cancel" };

const json = (value) => JSON.stringify(value, null, 2);

export function createTrace() {
  const steps = h("ol", { class: "trace", "aria-label": "What Genie did" });
  const node = h("div", {}, steps);
  let open;

  const line = (kind, mark, title, detail) => h("li", { class: kind }, icon(mark), h("span", {}, h("b", {}, title), " ", detail));

  return {
    node,
    called({ name, arguments: args }) {
      open = { args, node: h("li", { class: "running" }, h("span", { class: "spinner" }), h("span", {}, h("b", {}, `${STEPS[name]?.[0] ?? name}…`))) };
      steps.append(open.node);
    },
    returned({ name, result, milliseconds }) {
      const [title, describe] = result.status === "needs_second_confirmation"
        ? ASKED_AGAIN : STEPS[name] ?? [name, () => ""];
      const refused = result.error;
      const query = open.args.query ? `“${open.args.query}”. ` : "";
      const node = h("li", { class: refused ? "refused" : "ok" },
        h("details", {},
          h("summary", {}, icon(refused ? "stop" : "check"),
            h("span", {}, h("b", {}, refused ? REFUSED[name] ?? title : title), " ",
              refused ? `Refused: ${refused.message}` : query + describe(result)),
            h("span", { class: "time" }, `${Math.max(1, Math.round(milliseconds))} ms`)),
          h("pre", { tabindex: 0 }, `${name}(${json(open.args)})\n\n${json(result)}`)));
      open.node.replaceWith(node);
    },
    blocked(message) {
      steps.append(line("refused", "shield", "Blocked in code.", message));
    },
    stop() {
      steps.querySelector(".running")?.remove();
      // On a phone the finished steps would push the answer off the screen. A refusal stays in sight.
      const done = [...steps.querySelectorAll(":scope > .ok")];
      if (!onPhone() || done.length < 2) return;
      node.prepend(h("details", { class: "fold" }, h("summary", {}, icon("check"), `${done.length} steps, see what Genie did`),
        h("ol", { class: "trace", "aria-label": "What Genie did" }, done)));
    },
  };
}
