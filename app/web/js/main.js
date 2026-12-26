import { api } from "./api.js";
import { loadCart } from "./cart.js";
import { openChat } from "./chat.js";
import { stopDemo } from "./demo.js";
import { renderOrders, stopFollowingAll } from "./orders.js";
import { renderProfile } from "./profile.js";
import { state, update } from "./state.js";
import { hush } from "./voice.js";
import { setUpWelcome } from "./welcome.js";

const byId = (id) => document.getElementById(id);
const TITLES = { chat: "Chat", cart: "Cart", orders: "Orders", profile: "Profile" };
const banner = byId("banner");

function report(error) {
  if (error.status === 401) return;
  banner.textContent = error.message;
  banner.hidden = false;
}

// #/orders and friends are places on this page. The cart is a place only on small screens.
function route() {
  if (!state.profile || (location.hash && !location.hash.startsWith("#/"))) return;
  const name = location.hash.slice(2);
  const view = name in TITLES ? name : "chat";
  document.body.dataset.view = view;
  document.title = `${TITLES[view]} · Twiggy Genie`;
  byId("chat").hidden = view !== "chat" && view !== "cart";
  byId("orders").hidden = view !== "orders";
  byId("profile").hidden = view !== "profile";
  for (const link of document.querySelectorAll("[data-nav]")) {
    if (link.dataset.nav === view) link.setAttribute("aria-current", "page");
    else link.removeAttribute("aria-current");
  }
  if (view === "orders" || view === "profile") stopDemo();
  if (view === "orders") renderOrders(byId("orders")).catch(report);
  // An assistant or another tab may have added an allergy since this page was opened, so ask again.
  if (view === "profile") api("/profile").then((profile) => { update({ profile }); renderProfile(byId("profile"), signedOut); }).catch(report);
}

function showLinks(signedIn) {
  document.querySelectorAll("[data-signed-in]").forEach((link) => { link.hidden = !signedIn; });
  document.querySelectorAll("[data-signed-out]").forEach((link) => { link.hidden = signedIn; });
}

function signedIn(profile) {
  update({ profile });
  banner.hidden = true;
  byId("welcome").hidden = true;
  byId("cart").hidden = false;
  showLinks(true);
  // "#account" led to the log-in form. It is no place for somebody who is signed in, and the page would stay empty.
  if (!location.hash.startsWith("#/")) history.replaceState(null, "", "/");
  route();
  return Promise.all([loadCart(), openChat()]).catch(report);
}

function signedOut() {
  byId("message").value = "";
  hush();
  stopDemo();
  stopFollowingAll();
  sessionStorage.clear();
  update({ profile: null, cart: null, group: null });
  delete document.body.dataset.view;
  history.replaceState(null, "", "/");
  document.title = "Twiggy Genie: order food by chatting";
  for (const id of ["chat", "orders", "profile", "cart"]) byId(id).hidden = true;
  showLinks(false);
  byId("welcome").hidden = false;
}

setUpWelcome(signedIn);
window.addEventListener("hashchange", route);
window.addEventListener("signed-out", () => {
  if (!state.profile) return;
  signedOut();
  banner.textContent = "You were signed out. Log in again to go on.";
  banner.hidden = false;
});
api("/profile").then(signedIn, (error) => { signedOut(); report(error); });
