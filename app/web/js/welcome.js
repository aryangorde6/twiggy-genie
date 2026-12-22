import { api } from "./api.js";
import { ASHA, playDemo } from "./demo.js";
import { h } from "./dom.js";
import { showExample } from "./example.js";
import { onSubmit, profileFields, readProfile } from "./fields.js";

const SAMPLES = [
  { title: "Vegetarian, allergic to peanuts", detail: "Bengaluru, ₹500", diet: "veg", allergens: ["peanut"], city: "Bengaluru", budget: 500 },
  { title: "Jain", detail: "Mumbai, ₹400", diet: "jain", allergens: [], city: "Mumbai", budget: 400 },
  { title: "Eats everything except shellfish", detail: "Chennai, ₹800", diet: "nonveg", allergens: ["shellfish"], city: "Chennai", budget: 800 },
];

const signUp = (account) => api("/signup", { method: "POST", body: account });

function throwaway({ name = "Guest", diet, allergens, city, budget }) {
  // Nobody signs in to this account again, so its password is random and never shown.
  const secret = crypto.randomUUID() + crypto.randomUUID();
  return { email: `guest-${crypto.randomUUID()}@guest.invalid`, password: secret, name, diet, allergens, city, budget };
}

export function setUpWelcome(onSignedIn) {
  showExample(document.getElementById("example"));
  const login = document.getElementById("login");
  const signup = document.getElementById("signup");
  signup.querySelector("[data-profile-fields]").replaceWith(...profileFields());

  const watch = document.getElementById("watch");
  const problem = document.getElementById("watch-problem");
  watch.addEventListener("click", async () => {
    watch.disabled = true;
    problem.hidden = true;
    try {
      await onSignedIn(await signUp(throwaway(ASHA)));
      playDemo();
    } catch (error) {
      problem.textContent = error.message;
      problem.hidden = false;
    } finally {
      watch.disabled = false;
    }
  });
  watch.disabled = false;

  document.getElementById("samples").append(...SAMPLES.map((sample) => {
    const button = h("button", { type: "button", class: "sample" }, h("strong", {}, sample.title), h("span", {}, sample.detail));
    button.addEventListener("click", async () => {
      button.disabled = true;
      try {
        onSignedIn(await signUp(throwaway(sample)));
      } catch (error) {
        button.lastChild.textContent = error.message;
      } finally {
        button.disabled = false;
      }
    });
    return button;
  }));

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
