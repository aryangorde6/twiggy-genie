// The shopper's own yes, for assistants whose app can't show Twiggy's question. The link carries the
// bill's id after the #, so it never reaches a server log, and it only works for the shopper it belongs to.
import { accountForms } from "/js/account.js";
import { api } from "/js/api.js";
import { previewCard } from "/js/cards.js";
import { h } from "/js/dom.js";
import { genie } from "/js/genie.js";

const page = document.getElementById("ask");

function show(mood, title, ...rest) {
  const heading = h("h1", { tabindex: -1 }, title);
  page.replaceChildren(genie(mood), heading, ...rest);
  heading.focus();
}

function refused() {
  show("idle", "Nothing was ordered", h("p", {}, "Tell your assistant what to change, and it will send a new bill. You can close this page."));
}

function offer(preview, id, profile) {
  const onYes = async () => {
    const result = await api("/orders", { method: "POST", body: { confirmation_id: id } });
    if (result.status === "needs_second_confirmation") offer(result, result.second_confirmation_id, profile);
    else show("happy", "Ordered", h("p", {}, `${result.restaurant_name} has it, and it takes about ${result.eta_minutes} minutes. Tell your assistant that you said yes, or `, h("a", { href: "/#/orders" }, "follow the order here"), "."));
  };
  show("ask", "Do you want this?", h("p", {}, "Your assistant made this bill. It can’t order it. Only you can."),
    previewCard(preview, { onYes, onChange: refused, no: "No, don’t order" }, profile));
}

async function start() {
  const id = decodeURIComponent(location.hash.slice(1));
  if (!id) return show("no", "This link is broken", h("p", {}, "Ask your assistant for the bill again."));
  let profile;
  try {
    profile = await api("/profile");
  } catch (error) {
    if (error.status !== 401) return show("no", "That didn’t work", h("p", {}, error.message));
    return show("idle", "Your bill is ready", h("p", {}, "Log in to see it and say yes or no."), h("div", { class: "account" }, accountForms(start)));
  }
  try {
    offer(await api(`/orders/preview/${encodeURIComponent(id)}`), id, profile);
  } catch (error) {
    // The most likely reasons: five minutes have passed, the cart changed, or another account is logged in.
    show("no", error.code === "CONFIRMATION_USED" ? "This bill has been used" : "This bill can’t be ordered", h("p", {}, error.message), h("p", {}, `You are logged in${profile.name ? ` as ${profile.name}` : ""}. Ask your assistant for a new bill, or `, h("a", { href: "/#/orders" }, "look at your orders"), "."));
  }
}

window.addEventListener("hashchange", start);
start();
