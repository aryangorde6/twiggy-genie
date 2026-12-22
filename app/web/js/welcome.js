import { api } from "./api.js";
import { send } from "./chat.js";
import { ASHA, playDemo } from "./demo.js";
import { ALLERGENS, DIETS, h } from "./dom.js";
import { showExample } from "./example.js";
import { onSubmit, profileFields, readProfile } from "./fields.js";
import { setTable } from "./table.js";

const signUp = (account) => api("/signup", { method: "POST", body: account });

function throwaway({ name = "Guest", diet, allergens, city = "Bengaluru", budget = 500 }) {
  // Nobody signs in to this account again, so its password is random and never shown.
  const secret = crypto.randomUUID() + crypto.randomUUID();
  return { email: `guest-${crypto.randomUUID()}@guest.invalid`, password: secret, name, diet, allergens, city, budget };
}

// The first thing on the page is the thing people came for: say what you want and get an answer.
function setUpWish(onSignedIn) {
  const form = document.getElementById("wish");
  const craving = document.getElementById("craving");
  const pill = (type, name, value, label, checked) => h("label", {}, h("input", { type, name, value, checked }), label);
  // "Everything" first, because it is the only choice that hides nothing from someone who never looks here.
  document.getElementById("wish-diet").append(...Object.entries({ nonveg: "", ...DIETS })
    .map(([value, label]) => pill("radio", "diet", value, value === "nonveg" ? "Everything" : label, value === "nonveg")));
  document.getElementById("wish-allergens").append(...Object.entries(ALLERGENS)
    .map(([value, label]) => pill("checkbox", "allergens", value, label)));

  const rules = () => {
    const data = new FormData(form);
    return { diet: data.get("diet"), allergens: data.getAll("allergens") };
  };
  const show = setTable(document.getElementById("table"), (dish) => {
    craving.value = `${dish}, please`;
    craving.focus();
  });
  form.addEventListener("change", (event) => { if (event.target !== craving) show(rules()); });
  onSubmit(form, async (data) => {
    const wish = data.get("craving");
    await onSignedIn(await signUp(throwaway(rules())));
    craving.value = "";
    send(wish);
  });
  form.querySelector(".primary").disabled = false;
}

export function setUpWelcome(onSignedIn) {
  setUpWish(onSignedIn);
  showExample(document.getElementById("example"));
  document.getElementById("endpoint").textContent = `${location.origin}/mcp`;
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
