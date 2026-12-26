// The profile fields, used by both sign-up and the profile page.
import { ALLERGENS, DIETS, h } from "./dom.js";

const centre = (city) => `${city} centre`;
const CITIES = ["Bengaluru", "Chennai", "Delhi", "Hyderabad", "Mumbai", "Pune"];

export function profileFields(values = {}) {
  const saved = values.allergens ?? [];
  const others = saved.filter((allergen) => !(allergen in ALLERGENS));
  const address = h("input", { name: "address_text", maxlength: 500, autocomplete: "street-address",
    value: values.address_text === centre(values.city) ? "" : values.address_text });
  // A street in the old city is wrong in the new one.
  const moved = () => { address.value = ""; };
  return [
    h("fieldset", {},
      h("legend", {}, "What you eat"),
      h("div", { class: "choices" }, Object.entries(DIETS).map(([value, name]) =>
        h("label", {}, h("input", { type: "radio", name: "diet", value, required: true, checked: value === (values.diet ?? "veg") }), name)))),
    h("fieldset", {},
      h("legend", {}, "Allergies"),
      h("div", { class: "choices" }, Object.entries(ALLERGENS).map(([value, name]) =>
        h("label", {}, h("input", { type: "checkbox", name: "allergens", value, checked: saved.includes(value) }), name))),
      h("label", {}, "Anything else ", h("span", { class: "optional" }, "separate with commas"),
        h("input", { name: "other", maxlength: 200, value: others.join(", "), placeholder: "sesame, mustard" }))),
    h("div", { class: "pair" },
      h("label", {}, "City", h("select", { name: "city", onchange: moved }, CITIES.map((city) =>
        h("option", { selected: city === values.city }, city)))),
      h("label", {}, "Usual budget (₹)",
        h("input", { name: "budget", type: "number", min: 1, max: 100000, step: 1, value: values.budget ?? 500, required: true }))),
    h("label", {}, "Delivery address ", h("span", { class: "optional" }, "optional, or we use the city centre"), address),
  ];
}

export function readProfile(form) {
  const data = new FormData(form);
  const others = data.get("other").split(",").map((text) => text.trim()).filter(Boolean);
  return {
    diet: data.get("diet"), city: data.get("city"), budget: Number(data.get("budget")),
    allergens: [...data.getAll("allergens"), ...others],
    address_text: data.get("address_text").trim() || centre(data.get("city")),
  };
}

export const copyable = (label, value) => {
  const copy = h("button", { type: "button", onclick: async () => { await navigator.clipboard.writeText(value); copy.textContent = "Copied"; } }, "Copy");
  return h("div", { class: "copyable" }, h("label", {}, label, h("input", { readonly: true, value })), copy);
};

const pill = (type, name, value, label, checked) => h("label", {}, h("input", { type, name, value, checked }), label);
// "Everything" first, because it is the only choice that hides nothing from someone who never looks here.
export const dietPills = (chosen) => Object.entries({ nonveg: "", ...DIETS })
  .map(([value, label]) => pill("radio", "diet", value, value === "nonveg" ? "Everything" : label, value === chosen));
export const allergenPills = (chosen) => Object.entries(ALLERGENS)
  .map(([value, label]) => pill("checkbox", "allergens", value, label, chosen.includes(value)));

// Run a form's request once at a time and show the reason when it fails.
export function onSubmit(form, action) {
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    const button = form.querySelector("button.primary");
    const problem = form.querySelector(".problem");
    button.disabled = true;
    problem.hidden = true;
    try {
      await action(new FormData(form));
    } catch (error) {
      problem.textContent = error.message;
      problem.hidden = false;
    } finally {
      button.disabled = false;
    }
  });
}
