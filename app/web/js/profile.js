import { api } from "./api.js";
import { h } from "./dom.js";
import { onSubmit, profileFields, readProfile } from "./fields.js";
import { state, update } from "./state.js";

function connection() {
  const place = h("div", {});
  const problem = h("p", { class: "problem", role: "alert", hidden: true });
  const attempt = (work) => async () => {
    problem.hidden = true;
    try {
      await work();
    } catch (error) {
      problem.textContent = error.message;
      problem.hidden = false;
    }
  };
  const create = attempt(async () => {
    const { token } = await api("/mcp/token", { method: "POST" });
    const copy = h("button", { type: "button", onclick: async () => { await navigator.clipboard.writeText(token); copy.textContent = "Copied"; } }, "Copy");
    place.replaceChildren(h("label", {}, "Your token. It is shown only once.", h("input", { readonly: true, value: token })), copy);
  });
  const revoke = attempt(async () => {
    await api("/mcp/token/revoke", { method: "POST" });
    place.replaceChildren(h("p", { role: "status" }, "All your tokens are revoked. Connected assistants can no longer order."));
  });
  return h("section", {},
    h("h2", {}, "Order from another assistant"),
    h("p", {}, "Any assistant that speaks MCP can use the same tools and the same checks. Add this address, with your token as the bearer token."),
    h("p", {}, "Before an order, Twiggy asks you for the yes in the assistant’s own app, where the AI can’t answer for you. An older app may not show that question. Then the AI passes your yes on, so read what it says it is ordering."),
    h("label", {}, "Address", h("input", { readonly: true, value: `${location.origin}/mcp` })),
    place, problem,
    h("div", { class: "actions" },
      h("button", { type: "button", onclick: create }, "Create a token"),
      h("button", { type: "button", onclick: revoke }, "Revoke all tokens")));
}

export function renderProfile(page, onSignedOut) {
  const saved = h("p", { role: "status", class: "safe", hidden: true }, "Saved. Genie uses this from your next message.");
  const form = h("form", {}, profileFields(state.profile), h("p", { class: "problem", role: "alert", hidden: true }), saved,
    h("button", { class: "primary" }, "Save changes"));
  onSubmit(form, async () => {
    saved.hidden = true;
    update({ profile: await api("/profile", { method: "PATCH", body: readProfile(form) }) });
    saved.hidden = false;
  });
  const signOut = h("button", { type: "button", onclick: async () => { await api("/logout", { method: "POST" }); onSignedOut(); } }, "Log out");
  page.replaceChildren(h("h1", {}, "Your profile"),
    h("p", {}, "These rules are applied to every search, cart and order. A chat can add an allergy. Only this page can remove one."),
    form, connection(), h("section", {}, h("h2", {}, state.profile.name ? `Signed in as ${state.profile.name}` : "Signed in"), signOut));
}
