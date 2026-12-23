import { api } from "./api.js";
import { h } from "./dom.js";
import { onSubmit, profileFields, readProfile } from "./fields.js";
import { state, update } from "./state.js";

const copyable = (label, value) => {
  const copy = h("button", { type: "button", onclick: async () => { await navigator.clipboard.writeText(value); copy.textContent = "Copied"; } }, "Copy");
  return h("div", { class: "copyable" }, h("label", {}, label, h("input", { readonly: true, value })), copy);
};

// Everything on this page that talks to other apps. Each action reports its own failure in one place.
function connection() {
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

  const apps = h("div", { class: "apps" });
  const listApps = async () => {
    const { connections } = await api("/connections");
    const day = (iso) => new Date(iso).toLocaleDateString("en-IN", { day: "numeric", month: "short" });
    apps.replaceChildren(connections.length
      ? h("ul", {}, connections.map((mine) => h("li", {},
        h("span", {}, h("strong", {}, mine.app), h("span", { class: "quiet" }, ` ${mine.returns_to}, since ${day(mine.connected_at)}`)),
        h("button", { type: "button", "aria-label": `Disconnect ${mine.app}`, onclick: attempt(async () => {
          await api(`/connections/${mine.id}/disconnect`, { method: "POST" });
          await listApps();
        }) }, "Disconnect"))))
      : h("p", { class: "quiet" }, "No app is connected yet."));
  };
  attempt(listApps)();

  const token = h("div", {});
  const create = attempt(async () => {
    token.replaceChildren(copyable("Your token. It is shown only once.", (await api("/mcp/token", { method: "POST" })).token));
  });
  const revoke = attempt(async () => {
    await api("/mcp/token/revoke", { method: "POST" });
    token.replaceChildren(h("p", { role: "status" }, "All your tokens are revoked. An app that used one can no longer order."));
  });
  return h("section", {},
    h("h2", {}, "Order from another assistant"),
    h("p", {}, "Add this address where your assistant’s app lists its connectors or MCP servers. It brings you here to press Allow, and then orders with the same tools and the same checks."),
    copyable("Address", `${location.origin}/mcp`),
    h("h3", {}, "Connected apps"), apps,
    h("p", {}, "Before an order, Twiggy asks you for the yes in the assistant’s own app, where the AI can’t answer for you. An older app may not show that question. Then the AI passes your yes on, so read what it says it is ordering."),
    problem,
    h("details", {},
      h("summary", {}, "My app asks for a token instead"),
      h("p", {}, "Send it as the bearer token. It works for 60 days, for whoever has it."),
      token,
      h("div", { class: "actions" },
        h("button", { type: "button", onclick: create }, "Create a token"),
        h("button", { type: "button", onclick: revoke }, "Revoke all tokens"))));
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
