// The host's side of a group order, inside the cart: the link, who is in, and what they picked.
import { api } from "./api.js";
import { h, icon, plural, rupees } from "./dom.js";
import { onSubmit } from "./fields.js";
import { dishPicture } from "./plates.js";
import { state, update } from "./state.js";

export function friendLines(group, items, run) {
  return group.friends.map((friend) => {
    const picked = items.filter((item) => item.person === friend.name);
    const remove = () => run(async () => update(await api(`/group/friends/${friend.id}`, { method: "DELETE" })));
    return h("section", { class: "friend" },
      h("h3", {}, friend.name, h("button", { type: "button", class: "link", "aria-label": `Take ${friend.name} off this order`, onclick: remove }, "Remove")),
      picked.length
        ? h("ul", { class: "items" }, picked.map((item) => h("li", {}, dishPicture(item.name),
          h("span", {}, `${item.quantity} × ${item.name}`), h("span", { class: "price" }, rupees(item.line_total)))))
        : h("p", { class: "quiet" }, "Still choosing"));
  });
}

function sharing(group, run) {
  const address = `${location.origin}/group/#${group.link}`;
  const copy = h("button", { type: "button", onclick: async () => { await navigator.clipboard.writeText(address); copy.textContent = "Copied"; } }, "Copy link");
  const text = `Pick your food for our order: ${address}`;
  const share = navigator.share && h("button", { type: "button", class: "primary", onclick: () => navigator.share({ text }).catch(() => {}) }, "Send the link");
  const open = h("button", { type: "button", onclick: () => run(async () => update(await api("/group/open", { method: "POST" }))) }, "Let friends add more");
  return h("section", { class: "invite" },
    h("h3", {}, group.friends.length ? `${plural(group.friends.length, "friend")} on this order` : "Send this link to your friends"),
    group.open
      ? [h("input", { readonly: true, value: address, "aria-label": "Link for your friends", onfocus: (event) => event.target.select() }),
        h("div", { class: "actions" }, share, copy),
        h("p", { class: "quiet" }, `Each can pick for up to ${rupees(group.limit_each)}. The list closes when you review the order.`)]
      : [h("p", { class: "warning" }, "The list is closed, so nobody can change your bill."), open]);
}

function asking(cart) {
  const { name, budget } = state.profile;
  const known = name && name !== "Guest";
  const form = h("form", {},
    h("p", {}, `They open a link, say what they can’t eat and pick from ${cart.restaurant_name}. You get one bill for everyone.`),
    h("label", {}, "Your name, so they know whose order it is", h("input", { name: "name", autocomplete: "given-name", maxlength: 24, value: known ? name : "", required: true })),
    h("label", {}, "Limit for each friend (₹)", h("input", { name: "limit", type: "number", min: 1, max: 100000, step: 1, value: budget, required: true })),
    h("p", { class: "problem", role: "alert", hidden: true }),
    h("button", { class: "primary" }, "Make the link"));
  onSubmit(form, async (data) => update(await api("/group", { method: "POST", body: { name: data.get("name"), limit_each: Number(data.get("limit")) } })));
  return form;
}

export function invitation(group, cart, run) {
  if (group) return sharing(group, run);
  return h("details", { class: "invite" }, h("summary", {}, icon("friends"), "Order with friends"), asking(cart));
}
