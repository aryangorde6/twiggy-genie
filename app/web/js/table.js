// The table on the front page: eight dishes from the menu, and which of them your rules leave.
// It only draws the rules. The ordering server applies them again to every search, cart and order.
import { allergenName, h } from "./dom.js";
import { genie, setMood } from "./genie.js";
import { dishPicture } from "./plates.js";

// name, kind, Jain-friendly, allergens. tests/test_web.py checks each line against the dataset.
export const TABLE = [
  ["Masala Dosa", "veg", false, []],
  ["Butter Chicken", "nonveg", false, ["dairy"]],
  ["Peanut Chikki", "veg", true, ["peanut"]],
  ["Prawn Curry", "nonveg", false, ["shellfish"]],
  ["Idli Sambar", "veg", true, []],
  ["Egg Biryani", "egg", false, ["egg"]],
  ["Gulab Jamun", "veg", false, ["dairy", "gluten"]],
  ["Veg Hakka Noodles", "veg", false, ["gluten", "soy"]]
];
const PLEASED_MS = 1400;

// Why this dish has to go, in two words, or nothing if it can stay.
export function conflict([, kind, jain, contains], { diet, allergens }) {
  const allergen = contains.find((name) => allergens.includes(name));
  if (allergen) return allergenName(allergen);
  if (diet !== "nonveg" && kind === "nonveg") return "meat or fish";
  if ((diet === "veg" || diet === "jain") && kind === "egg") return "egg";
  if (diet === "jain" && !jain) return "not Jain";
  return "";
}

export function setTable(place, onPick) {
  const host = genie("idle", { whole: true });
  const seats = TABLE.map((dish) => {
    const tag = h("span", { class: "tag" });
    const button = h("button", { type: "button", class: "seat", onclick: () => onPick(dish[0]) },
      dishPicture(dish[0]), h("span", { class: "name" }, dish[0]), tag);
    return { dish, tag, button };
  });
  const said = h("p", { class: "visually-hidden", role: "status" });
  place.append(host, ...seats.map(({ button }) => button), said);
  let calm;
  return (rules) => {
    let removed = false;
    for (const { dish, tag, button } of seats) {
      const reason = conflict(dish, rules);
      removed ||= Boolean(reason) && !button.classList.contains("out");
      button.classList.toggle("out", Boolean(reason));
      if (reason) tag.textContent = reason;
    }
    said.textContent = `${seats.filter(({ button }) => !button.classList.contains("out")).length} of ${seats.length} dishes fit your rules.`;
    // He raises his hands when a dish has to go, and is pleased with what is left.
    clearTimeout(calm);
    setMood(host, removed ? "no" : "happy");
    calm = setTimeout(() => setMood(host, "idle"), PLEASED_MS);
  };
}
