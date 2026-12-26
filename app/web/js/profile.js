import { api } from "./api.js";
import { h } from "./dom.js";
import { copyable, onSubmit, profileFields, readProfile } from "./fields.js";
import { secondStep } from "./second.js";
import { state, update } from "./state.js";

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
    h("p", {}, "The assistant can fill your cart, but it can’t say yes for you. Twiggy shows you the bill itself, in the app or on a page that the assistant links to."),
    problem,
    h("details", {},
      h("summary", {}, "My app asks for a token instead"),
      h("p", {}, "Send it as the bearer token. It works for 60 days, for whoever has it."),
      token,
      h("div", { class: "actions" },
        h("button", { type: "button", onclick: create }, "Create a token"),
        h("button", { type: "button", onclick: revoke }, "Revoke all tokens"))));
}

// Only what was changed on this page counts. An allergy that was added elsewhere in the meantime stays.
async function withLatest(form, drawn) {
  const now = readProfile(form);
  const { allergens } = await api("/profile");
  const removed = drawn.filter((allergen) => !now.allergens.includes(allergen));
  return { ...now, allergens: [...new Set([...allergens.filter((allergen) => !removed.includes(allergen)), ...now.allergens.filter((allergen) => !drawn.includes(allergen))])] };
}

export function renderProfile(page, onSignedOut) {
  let drawn = state.profile.allergens;
  const saved = h("p", { role: "status", class: "safe", hidden: true }, "Saved. Genie uses this from your next message.");
  const form = h("form", {}, profileFields(state.profile), h("p", { class: "problem", role: "alert", hidden: true }), saved,
    h("button", { class: "primary" }, "Save changes"));
  onSubmit(form, async () => {
    saved.hidden = true;
    update({ profile: await api("/profile", { method: "PATCH", body: await withLatest(form, drawn) }) });
    drawn = state.profile.allergens;
    saved.hidden = false;
  });
  const signOut = h("button", { type: "button", onclick: async () => { await api("/logout", { method: "POST" }); onSignedOut(); } }, "Log out");
  const step = h("section", { hidden: true });
  secondStep(step).then(() => { step.hidden = !step.childElementCount; }, () => {});
  page.replaceChildren(h("h1", {}, "Your profile"),
    h("p", {}, "These rules are applied to every search, cart and order. A chat can add an allergy. Only this page can remove one."),
    form, connection(), step, h("section", {}, h("h2", {}, state.profile.name ? `Signed in as ${state.profile.name}` : "Signed in"), signOut));
}
