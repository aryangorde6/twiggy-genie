// The cart panel. It always shows the server's cart, whoever changed it: Genie, a button or another MCP client.
import { api } from "./api.js";
import { previewCard } from "./cards.js";
import { h, plural, rupees } from "./dom.js";
import { friendLines, invitation } from "./friends.js";
import { genie } from "./genie.js";
import { orderCard } from "./orders.js";
import { dishPicture } from "./plates.js";
import { state, update, watch } from "./state.js";

const panel = document.getElementById("cart");
const bar = document.getElementById("cartbar");
const count = (cart) => cart.items.reduce((sum, item) => sum + item.quantity, 0);

const CHECK_MS = 4000;

export const loadCart = async () => update(await api("/group"));

// While friends are choosing, their dishes arrive by themselves. A bill on the screen stays as it was read.
setInterval(async () => {
  const { cart, group } = state;
  if (!group || document.hidden || panel.querySelector(".bill")) return;
  const now = await api("/group").catch(() => null);
  if (now && state.cart === cart && state.group === group && !panel.querySelector(".bill")
    && JSON.stringify(now) !== JSON.stringify({ cart, group })) update(now);
}, CHECK_MS);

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
  const [less, more] = panel.querySelectorAll(`[data-dish="${item.dish_id}"] button`);
  (quantity < item.quantity ? less : more)?.focus();
});

function itemRow(item) {
  return h("li", { "data-dish": item.dish_id }, dishPicture(item.name),
    h("span", {}, item.name), h("span", { class: "price" }, rupees(item.line_total)),
    h("span", { class: "stepper" },
      h("button", { type: "button", "aria-label": `One less ${item.name}`, onclick: () => setQuantity(item, item.quantity - 1) }, "−"),
      h("output", { "aria-label": "Quantity" }, String(item.quantity)),
      h("button", { type: "button", "aria-label": `One more ${item.name}`, onclick: () => setQuantity(item, item.quantity + 1) }, "+")));
}

function renderCart({ cart, group: latest }) {
  if (!cart) return;
  // The server keeps the restaurant for as long as a group order is running.
  const group = cart.restaurant_id && latest;
  const focused = panel.contains(document.activeElement) && document.activeElement.getAttribute("aria-label");
  bar.hidden = !cart.items.length;
  bar.replaceChildren(`${plural(count(cart), "item")}, ${rupees(cart.total)}`, h("span", {}, "View cart"));
  const heading = h("h2", {}, "Your cart");
  if (!cart.items.length && !group) {
    panel.replaceChildren(heading, h("div", { class: "nothing" }, genie("idle"),
      h("p", {}, "Empty. Whatever you or Genie add shows up here, from one restaurant at a time.")));
    return;
  }
  const own = cart.items.filter((item) => !item.person);
  panel.replaceChildren(heading,
    h("p", { class: "venue" }, cart.restaurant_name), h("ul", { class: "items" }, own.map(itemRow)),
    ...(group ? friendLines(group, cart.items, run) : []),
    h("p", { class: "total" }, "Total", h("span", { class: "price" }, rupees(cart.total))),
    h("p", { class: "quiet" }, `About ${cart.eta_minutes} minutes. No fees or taxes added.`),
    ...cart.warnings.map((warning) => h("p", { class: "warning" }, warning[0].toUpperCase() + warning.slice(1))),
    h("p", { class: "problem", role: "alert", hidden: true }),
    h("div", { class: "actions" },
      h("button", { type: "button", class: "primary", disabled: !cart.items.length, onclick: () => run(review) }, "Review order"),
      h("button", { type: "button", onclick: () => run(async () => update({ cart: await api("/cart", { method: "DELETE" }), group: null })) }, group ? "Call it off" : "Empty cart")),
    invitation(group, cart, run));
  if (focused) panel.querySelector(`[aria-label="${CSS.escape(focused)}"]`)?.focus();
}

async function review() {
  // The bill says which allergies were checked, so it needs the ones the server knows now.
  const [bill, profile] = await Promise.all([api("/orders/preview", { method: "POST" }), api("/profile")]);
  update({ profile });
  showBill(bill, "confirmation_id");
}

// The same two steps every client goes through: a bill with a single-use id, then that id with your yes.
function showBill(preview, key) {
  // Reviewing closed the friends' list. Going back opens it again.
  const back = () => (state.group ? run(async () => update(await api("/group/open", { method: "POST" }))) : renderCart(state));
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
