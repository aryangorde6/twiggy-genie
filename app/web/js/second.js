// The second step at log-in, on the profile page: a key that an authenticator app turns into six new digits
// every half minute.
import { api } from "./api.js";
import { h } from "./dom.js";
import { copyable, onSubmit } from "./fields.js";

export const codeField = (text) => h("label", {}, text,
  h("input", { name: "code", inputmode: "numeric", autocomplete: "one-time-code", pattern: "[0-9]{3} ?[0-9]{3}", maxlength: 7, required: true }));

export async function secondStep(place) {
  const show = (...parts) => place.replaceChildren(h("h2", {}, "A second step at log-in"), ...parts);

  function ask(field, button, action) {
    const form = h("form", {}, field, h("p", { class: "problem", role: "alert", hidden: true }), h("button", { class: "primary" }, button));
    onSubmit(form, action);
    return form;
  }

  function isOn(news) {
    show(h("p", { class: "safe", role: "status" }, news), h("details", {}, h("summary", {}, "Turn it off"),
      ask(codeField("The 6 digits your app shows now"), "Turn off", async (data) => {
        await api("/second-step/off", { method: "POST", body: { code: data.get("code") } });
        isOff();
      })));
  }

  function setUp({ key, link }) {
    show(h("p", {}, "Add this key to an authenticator app. On a phone you can ", h("a", { href: link }, "open the app with it"), "."),
      copyable("Key", key.match(/.{4}/g).join(" ")),
      h("p", {}, "Keep the key somewhere safe. If you lose the phone, it is the only way back in."),
      ask(codeField("The 6 digits your app shows now"), "Turn on", async (data) => {
        await api("/second-step/on", { method: "POST", body: { code: data.get("code") } });
        isOn("On. Every other browser was signed out.");
      }));
  }

  function isOff() {
    const password = h("label", {}, "Your password", h("input", { name: "password", type: "password", autocomplete: "current-password", maxlength: 256, required: true }));
    show(h("p", {}, "With it on, a stolen password is not enough to get in. Log-in also asks for 6 digits from an app on your phone."),
      h("details", {}, h("summary", {}, "Turn it on"), ask(password, "Show my key", async (data) => {
        setUp(await api("/second-step", { method: "POST", body: { password: data.get("password") } }));
      })));
  }

  const { on, available } = await api("/second-step");
  if (on) isOn("On. Log-in asks for a code from your app.");
  else if (available) isOff();
}
