// The page where a person lets an assistant's app order for them, or doesn't.
import { setUpAccount } from "/js/account.js";
import { api } from "/js/api.js";
import { h, icon } from "/js/dom.js";
import { genie } from "/js/genie.js";

const page = document.getElementById("ask");
const account = document.getElementById("account");
const query = Object.fromEntries(new URLSearchParams(location.search));

// The app picks its own name, so the place it sends people back to is what deserves a look.
const BACK = {
  website: (place) => ["You go back to ", h("strong", {}, place), ". The app chose its own name, so check that this is where you came from."],
  computer: () => ["You go back to ", h("strong", {}, "a program on this computer"), ". Allow it only if you just started connecting it yourself."],
  app: (place) => ["You go back to ", h("strong", {}, `the “${place}” app on this device`), ". Allow it only if you just started connecting it yourself."],
};

const point = (mark, text) => h("li", {}, icon(mark), h("span", {}, text));

function show(mood, title, ...rest) {
  const heading = h("h1", { tabindex: -1 }, title);
  page.replaceChildren(genie(mood), heading, ...rest);
  // A screen reader starts reading at the new question, not at the old place on the page.
  heading.focus();
}

function broken(message = "This link is broken. Go back to the app and connect again.") {
  account.hidden = true;
  show("no", "That didn’t work", h("p", {}, message), h("p", {}, h("a", { href: "/" }, "Order on Twiggy instead")));
}

function ask(app, profile) {
  account.hidden = true;
  const problem = h("p", { class: "problem", role: "alert", hidden: true });
  const answer = (allow) => async () => {
    buttons.forEach((button) => { button.disabled = true; });
    problem.hidden = true;
    try {
      const { go } = await api("/connect", { method: "POST", body: { ...query, allow } });
      show(allow ? "happy" : "idle", allow ? "Connected" : "Not connected",
        h("p", {}, "Taking you back. If nothing happens, open the app yourself. You can close this page."));
      location.assign(go);
    } catch (error) {
      problem.textContent = error.message;
      problem.hidden = false;
      buttons.forEach((button) => { button.disabled = false; });
    }
  };
  const buttons = [
    h("button", { type: "button", class: "yes", onclick: answer(true) }, "Allow"),
    h("button", { type: "button", onclick: answer(false) }, "Don’t allow"),
  ];
  const leave = async () => { await api("/logout", { method: "POST" }); start(); };
  show("ask", `Let ${app.app} order for you?`,
    h("ul", { class: "terms" },
      point("check", "It sees your diet, allergies, address and budget."),
      point("check", "It can search, fill your cart, and place or cancel orders."),
      point("stop", "It can’t switch off your diet or allergy rules.")),
    h("p", { class: "back" }, BACK[app.kind](app.returns_to)),
    problem,
    h("div", { class: "actions" }, buttons),
    h("p", { class: "quiet" }, profile.name ? `You are ${profile.name}. ` : "You are logged in. ",
      h("button", { type: "button", class: "link", onclick: leave }, "Use another account"),
      ". You can disconnect the app any time under Profile."));
}

async function start() {
  if (!query.client_id || !query.redirect_uri || !query.code_challenge) return broken();
  let app;
  try {
    app = await api(`/connect?${new URLSearchParams({ client_id: query.client_id, redirect_uri: query.redirect_uri })}`);
  } catch (error) {
    return broken(error.message);
  }
  document.title = `Connect ${app.app} · Twiggy Genie`;
  try {
    ask(app, await api("/profile"));
  } catch (error) {
    if (error.status !== 401) return broken(error.message);
    show("idle", `${app.app} wants to order for you`, h("p", {}, "Log in to Twiggy first. Then you decide."));
    account.hidden = false;
  }
}

setUpAccount(start);
start();
