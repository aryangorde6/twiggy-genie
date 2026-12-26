// The log-in and sign-up forms, wherever a person has to say who they are: the front page, the page that
// lets an app in, and the page where a bill waits for a yes.
import { api } from "./api.js";
import { h } from "./dom.js";
import { onSubmit, profileFields, readProfile } from "./fields.js";
import { codeField } from "./second.js";

export const signUp = (account) => api("/signup", { method: "POST", body: account });

const problem = () => h("p", { class: "problem", role: "alert", hidden: true });
const hint = (text) => h("span", { class: "optional" }, text);
const email = () => h("label", {}, "Email ", h("input", { name: "email", type: "email", autocomplete: "username", maxlength: 254, required: true }));

function loginForm(onSignedIn) {
  const second = h("div", {});
  const form = h("form", {}, email(),
    h("label", {}, "Password ", h("input", { name: "password", type: "password", autocomplete: "current-password", maxlength: 256, required: true })),
    second, problem(), h("button", { class: "primary" }, "Log in"));
  // The next person at this screen may have no second step.
  form.elements.email.addEventListener("input", () => second.replaceChildren());
  onSubmit(form, async (data) => {
    const body = { email: data.get("email"), password: data.get("password") };
    if (data.has("code")) body.code = data.get("code");
    let profile;
    try {
      profile = await api("/login", { method: "POST", body });
    } catch (error) {
      if (error.code !== "CODE_NEEDED") throw error;
      // The password was right, and this account has a second step.
      second.replaceChildren(codeField("The 6 digits your authenticator app shows"));
      second.querySelector("input").focus();
      return;
    }
    second.replaceChildren();
    form.reset();
    onSignedIn(profile);
  });
  return form;
}

function signupForm(onSignedIn) {
  const form = h("form", {},
    h("label", {}, "Name ", hint("optional"), h("input", { name: "name", autocomplete: "name", maxlength: 100 })), email(),
    h("label", {}, "Password ", hint("8 characters or more"), h("input", { name: "password", type: "password", autocomplete: "new-password", minlength: 8, maxlength: 256, required: true })),
    profileFields(), problem(), h("button", { class: "primary" }, "Create account"));
  onSubmit(form, async (data) => {
    const account = { ...readProfile(form), email: data.get("email"), password: data.get("password") };
    if (data.get("name").trim()) account.name = data.get("name").trim();
    onSignedIn(await signUp(account));
    form.reset();
  });
  return form;
}

export function accountForms(onSignedIn) {
  const forms = { login: ["Log in", loginForm(onSignedIn)], signup: ["Sign up", signupForm(onSignedIn)] };
  const tabs = Object.entries(forms).map(([id, [name, form]]) => {
    for (const [key, value] of Object.entries({ id, role: "tabpanel", "aria-labelledby": `tab-${id}` })) form.setAttribute(key, value);
    return h("button", { type: "button", role: "tab", id: `tab-${id}`, "aria-controls": id }, name);
  });
  const panels = Object.values(forms).map(([, form]) => form);
  const select = (chosen) => tabs.forEach((tab, index) => {
    tab.setAttribute("aria-selected", tab === chosen);
    tab.tabIndex = tab === chosen ? 0 : -1;
    panels[index].hidden = tab !== chosen;
  });
  tabs.forEach((tab, index) => {
    tab.addEventListener("click", () => select(tab));
    tab.addEventListener("keydown", (event) => {
      if (event.key !== "ArrowLeft" && event.key !== "ArrowRight") return;
      const next = tabs[(index + 1) % tabs.length];
      select(next);
      next.focus();
    });
  });
  select(tabs[0]);
  return [h("div", { class: "tabs", role: "tablist", "aria-label": "Account" }, tabs), panels];
}
