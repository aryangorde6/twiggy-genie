import { accountForms, signUp } from "./account.js";
import { send } from "./chat.js";
import { ASHA, playDemo } from "./demo.js";
import { ALLERGENS, DIETS, h } from "./dom.js";
import { showExample } from "./example.js";
import { onSubmit } from "./fields.js";
import { setTable } from "./table.js";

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
  document.getElementById("account").append(...accountForms(onSignedIn).flat());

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
}
