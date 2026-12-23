// The log-in and sign-up forms, on the front page and on the page where a person lets an app in.
import { api } from "./api.js";
import { onSubmit, profileFields, readProfile } from "./fields.js";

export const signUp = (account) => api("/signup", { method: "POST", body: account });

export function setUpAccount(onSignedIn) {
  const login = document.getElementById("login");
  const signup = document.getElementById("signup");
  signup.querySelector("[data-profile-fields]").replaceWith(...profileFields());

  onSubmit(login, async (data) => {
    const body = { email: data.get("email"), password: data.get("password") };
    onSignedIn(await api("/login", { method: "POST", body }));
    login.reset();
  });
  onSubmit(signup, async (data) => {
    const account = { ...readProfile(signup), email: data.get("email"), password: data.get("password") };
    if (data.get("name").trim()) account.name = data.get("name").trim();
    onSignedIn(await signUp(account));
    signup.reset();
  });

  const tabs = [...document.querySelectorAll("[role=tab]")];
  const select = (chosen) => {
    for (const tab of tabs) {
      const on = tab === chosen;
      tab.setAttribute("aria-selected", on);
      tab.tabIndex = on ? 0 : -1;
      document.getElementById(tab.getAttribute("aria-controls")).hidden = !on;
    }
  };
  tabs.forEach((tab, index) => {
    tab.addEventListener("click", () => select(tab));
    tab.addEventListener("keydown", (event) => {
      if (event.key !== "ArrowLeft" && event.key !== "ArrowRight") return;
      const next = tabs[(index + 1) % tabs.length];
      select(next);
      next.focus();
    });
  });
}
