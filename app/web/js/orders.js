// Live orders. The server pushes each change, and every card showing that order updates in place.
import { api } from "./api.js";
import { h } from "./dom.js";
import { isFinal, orderBody } from "./draw.js";

const streams = new Map();

function contents(order) {
  const problem = h("p", { class: "problem", role: "alert", hidden: true });
  const cancel = order.can_cancel && h("button", { type: "button" }, "Cancel order");
  if (cancel) {
    cancel.addEventListener("click", async () => {
      cancel.disabled = true;
      problem.hidden = true;
      try {
        show(await api(`/orders/${order.order_id}/cancel`, { method: "POST" }));
      } catch (error) {
        problem.textContent = error.message;
        problem.hidden = false;
        cancel.disabled = false;
      }
    });
  }
  return [...orderBody(order), problem, cancel];
}

function show(order) {
  for (const card of document.querySelectorAll(`[data-order="${CSS.escape(order.order_id)}"]`)) {
    const focused = card.contains(document.activeElement);
    card.replaceChildren(...contents(order).filter(Boolean));
    if (focused) card.querySelector("button")?.focus();
  }
  if (isFinal(order)) stopFollowing(order.order_id);
}

function stopFollowing(id) {
  streams.get(id)?.close();
  streams.delete(id);
}

export function stopFollowingAll() {
  for (const id of [...streams.keys()]) stopFollowing(id);
}

export function orderCard(order) {
  if (!isFinal(order) && !streams.has(order.order_id)) {
    // EventSource reconnects by itself, and each connection starts with the current status.
    const stream = new EventSource(`/api/orders/${encodeURIComponent(order.order_id)}/events`);
    stream.addEventListener("order_status", (event) => show(JSON.parse(event.data)));
    streams.set(order.order_id, stream);
  }
  return h("div", { class: "card order", "data-order": order.order_id }, contents(order).filter(Boolean));
}

export async function renderOrders(page) {
  const heading = h("h1", {}, "Your orders");
  page.replaceChildren(heading, h("p", { class: "quiet" }, "Loading…"));
  const { orders } = await api("/orders");
  page.replaceChildren(heading, ...(orders.length ? orders.map(orderCard)
    : [h("p", {}, "No orders yet. ", h("a", { href: "#/" }, "Ask Genie for something to eat"), ".")]));
}
