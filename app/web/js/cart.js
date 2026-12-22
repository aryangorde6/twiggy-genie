// The cart panel. It always shows the server's cart, whoever changed it: Genie, a button or another MCP client.
import { api } from "./api.js";
import { previewCard } from "./cards.js";
import { h, plural, rupees } from "./dom.js";
import { genie } from "./genie.js";
import { orderCard } from "./orders.js";
import { dishPicture } from "./plates.js";
import { state, update, watch } from "./state.js";

const panel = document.getElementById("cart");
const bar = document.getElementById("cartbar");
const count = (cart) => cart.items.reduce((sum, item) => sum + item.quantity, 0);

export const loadCart = async () => update({ cart: await api("/cart") });

// Every button here is one request. Show the reason if it is refused.
async function run(request) {
  const buttons = panel.querySelectorAll("button");
  buttons.forEach((button) => { button.disabled = true; });
  try {
    await request();
  } catch (error) {
    buttons.forEach((button) => { button.disabled = false; });
    const problem = panel.querySelector(".problem");
    problem.textContent = error.message;
    problem.hidden = false;
  }
}

const setQuantity = (item, quantity) => run(async () => {
  update({ cart: await api(`/cart/items/${item.dish_id}`, { method: "PATCH", body: { quantity } }) });
  panel.querySelector(`[data-dish="${item.dish_id}"] button:last-of-type`)?.focus();
});

function itemRow(item) {
  return h("li", { "data-dish": item.dish_id }, dishPicture(item.name),
    h("span", {}, item.name), h("span", { class: "price" }, rupees(item.line_total)),
    h("span", { class: "stepper" },
      h("button", { type: "button", "aria-label": `One less ${item.name}`, onclick: () => setQuantity(item, item.quantity - 1) }, "−"),
      h("output", { "aria-label": "Quantity" }, String(item.quantity)),
      h("button", { type: "button", "aria-label": `One more ${item.name}`, onclick: () => setQuantity(item, item.quantity + 1) }, "+")));
}

function renderCart({ cart }) {
  if (!cart) return;
  bar.hidden = !cart.items.length;
  bar.replaceChildren(`${plural(count(cart), "item")}, ${rupees(cart.total)}`, h("span", {}, "View cart"));
  const heading = h("h2", {}, "Your cart");
  if (!cart.items.length) {
    panel.replaceChildren(heading, h("div", { class: "nothing" }, genie("idle"),
      h("p", {}, "Empty. Whatever you or Genie add shows up here, from one restaurant at a time.")));
    return;
  }
  panel.replaceChildren(heading,
    h("p", { class: "venue" }, cart.restaurant_name), h("ul", { class: "items" }, cart.items.map(itemRow)),
    h("p", { class: "total" }, "Total", h("span", { class: "price" }, rupees(cart.total))),
    h("p", { class: "quiet" }, `About ${cart.eta_minutes} minutes. No fees or taxes added.`),
    ...cart.warnings.map((warning) => h("p", { class: "warning" }, warning[0].toUpperCase() + warning.slice(1))),
    h("p", { class: "problem", role: "alert", hidden: true }),
    h("div", { class: "actions" },
      h("button", { type: "button", class: "primary", onclick: () => run(review) }, "Review order"),
      h("button", { type: "button", onclick: () => run(async () => update({ cart: await api("/cart", { method: "DELETE" }) })) }, "Empty cart")));
}

async function review() {
  showBill(await api("/orders/preview", { method: "POST" }), "confirmation_id");
}

// The same two steps every client goes through: a bill with a single-use id, then that id with your yes.
function showBill(preview, key) {
  const back = () => renderCart(state);
  const onYes = async () => {
    const placed = await api("/orders", { method: "POST", body: { confirmation_id: preview[key] } });
    if (placed.status === "needs_second_confirmation") {
      showBill(placed, "second_confirmation_id");
      return;
    }
    await loadCart();
    panel.replaceChildren(h("h2", {}, "Your order"), orderCard(placed));
  };
  const heading = h("h2", { tabindex: -1 }, "Check your order");
  panel.replaceChildren(heading, previewCard(preview, { onYes, onChange: back }));
  // Focus the bill, never the yes: pressing Enter twice must not order.
  heading.focus();
}

watch(renderCart);
